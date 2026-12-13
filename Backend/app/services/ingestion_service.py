import logging
from collections import defaultdict
from typing import Optional
from uuid import UUID

from fastapi import HTTPException

from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services import image_store
from Backend.app.services.cluster_splitting import split_for_review
from Backend.app.services.ingestion_metrics import record_decision, record_rejection, retract_rejection
# Reuses clusterize.py's existing constant rather than a second "confirmed duplicate"
# threshold living in two places -- see
# docs/superpowers/specs/2026-07-25-duplicate-clustering-incremental-design.md.
from batch.clusterize import PROXIMITY_THRESHOLD as TIER_A_THRESHOLD
from config.settings import settings
from graph.uf import UnionFind
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from repository.popularity import PopularityRepository, guarded
from Storage.models import PopularityReason, PopularitySource

logger = logging.getLogger(__name__)

_TIER_SOURCE = {"tier_a": PopularitySource.INGEST_TIER_A, "tier_b": PopularitySource.INGEST_TIER_B}

TIER_BANDS = {
    "tier_a": (0.0, TIER_A_THRESHOLD),
    "tier_b": (TIER_A_THRESHOLD, None),  # upper bound resolved lazily -- settings.DUPLICATES.THRESHOLD
}


def _tier_band(tier: str) -> tuple[float, float]:
    low, high = TIER_BANDS[tier]
    return low, (high if high is not None else settings.DUPLICATES.THRESHOLD)


def _tier_for_stage(stage: Optional[str]) -> Optional[str]:
    """Mirrors IngestionReviewPage.tsx's tierForStage exactly -- keep both in sync if either
    changes. 'promoted' falls back to tier_b's (by-then-empty) queue for the same reason the
    frontend does: once a run completes it drops out of get_run_status entirely, so this is a
    safety net, not the normal path."""
    if stage == "tier_a_review":
        return "tier_a"
    if stage in ("tier_b_review", "promoted"):
        return "tier_b"
    return None


def _split_params(tier: str):
    """Threshold ladder + max size for `tier`, or None when splitting is disabled or the
    config block is absent (a stale/omitted overlay disables cleanly rather than raising)."""
    cfg = settings.get("CLUSTERING.INGESTION_REVIEW_SPLITTING")
    if not cfg or not cfg.get("enabled"):
        return None
    t = cfg.get(tier)
    if not t:
        # Block enabled but this tier's ladder omitted -- fail open, same as an absent block.
        return None
    return {
        # `start` is the tier's band top, derived -- not a duplicated literal. If
        # duplicates.threshold is raised, tier B's ladder widens with it.
        "start": _tier_band(tier)[1],
        "decrement": t["decrement"], "floor": t["floor"],
        "max_size": cfg["max_group_size"],
        # Optional last-resort bound: a group the threshold ladder could not shrink (near-identical
        # images below `floor`) is cut into pieces of at most this many. Absent = no bound.
        "hard_max": cfg.get("max_review_group_size"),
    }


# Deliberately a plain module constant, not a Dynaconf key: it's a browser-payload / reviewer-
# attention bound. Tier-A-only in practice: `list_clusters` is the only caller, and Tier B routes
# to `list_tier_b_review` instead (no cap there), since per-image tier B review shipped -- see
# docs/superpowers/specs/2026-09-10-ingestion-tier-b-per-image-review-design.md. Kept as Tier A's
# safety net for a rare oversized union-find component; not time-bound to a future removal.
CLUSTER_MEMBER_CAP = 60

# Lowered from 30 (2026-09-14): even the pre-sorted top-30 was still too many candidates to
# review one by one for a hot template. Paired with list_tier_b_review_page's in_batch-before-
# cross_corpus ordering, the 10 shown are the ones most worth a reviewer's attention -- genuinely
# new comparisons first, not just whatever happened to be tightest.
CANDIDATE_CAP = 10


def _members_by_tightest_edge(group, group_edges) -> list[str]:
    """The group's member ids (as strings) ordered by the tightest edge each sits on --
    used to keep the `CLUSTER_MEMBER_CAP` most-relevant members when a group is oversized.
    Members with no incident edge sort last, by id string."""
    ids = [str(m) for m in group]
    best: dict[str, float] = {i: float("inf") for i in ids}
    for e in group_edges:
        d = e["distance"]
        for side in (e["image_id1"], e["image_id2"]):
            if side in best and d < best[side]:
                best[side] = d
    return sorted(ids, key=lambda i: (best[i], i))


CURSOR_SEP = "|"


def _encode_cursor(min_distance: float, min_image_id: str) -> str:
    # repr() of a float round-trips exactly through float(); a fixed-precision format (e.g.
    # ":.6f") could collapse two distances that differ beyond the 6th decimal onto the same
    # cursor value, and the strict ">" page filter would then drop the later cluster from
    # every subsequent page -- an unreviewable candidate pair.
    return f"{min_distance!r}{CURSOR_SEP}{min_image_id}"


def _decode_cursor(cursor: str | None) -> tuple[float, str] | None:
    """(min_distance, min_image_id) or None for anything unparseable -- a stale bookmark just
    restarts the queue, never an error."""
    if not cursor or CURSOR_SEP not in cursor:
        return None
    head, _, tail = cursor.partition(CURSOR_SEP)
    tail = tail.strip()
    if not tail:
        return None
    try:
        return (float(head), tail)
    except ValueError:
        return None


def bulk_http_error(error: BulkResolutionError) -> HTTPException:
    """The HTTP form of a bulk resolution failure: unknown or no open bulk 404, several open bulks and no id
    409 `bulk_required`; a closed bulk (`not_open`), a bulk another job holds (`busy`) and a bulk not yet at the
    stage the action needs (`not_ready`, e.g. promote before Tier B) 409 with the reason as the detail."""
    if error.code in ("no_open_bulk", "unknown_bulk"):
        return HTTPException(status_code=404, detail=str(error))
    if error.code == "bulk_required":
        return HTTPException(status_code=409, detail="bulk_required")
    return HTTPException(status_code=409, detail=str(error))


# The /run response keeps its wire statuses: a bulk's `open` is the old run's `started`, a merged source is done.
_WIRE_STATUS = {"open": "started", "completed": "completed", "aborted": "aborted", "merged": "completed"}


class IngestionService:
    """Review queue logic. A `batch_id` argument is an ingestion bulk id (a bulk's id is the `ingestion_batch_id`
    of its images); omitted, it means the only open bulk."""

    def __init__(self, repo: IngestionRepository, bulks: Optional[IngestionBulkRepository] = None):
        self.repo = repo
        self.bulks = bulks if bulks is not None else IngestionBulkRepository(repo.session)

    async def _open_bulk(self, batch_id: Optional[UUID]):
        try:
            return await self.bulks.resolve(batch_id)
        except BulkResolutionError as e:
            raise bulk_http_error(e) from e

    async def _resolve_batch_id(self, batch_id: Optional[UUID]) -> UUID:
        return (await self._open_bulk(batch_id)).id

    async def _review_progress(self, bulk) -> tuple[Optional[int], Optional[int]]:
        """(tier_remaining, blocked_total) of the bulk's current stage; (None, None) when the stage has no tier."""
        current_tier = _tier_for_stage(bulk.stage)
        if current_tier is None:
            return None, None
        tier_a_low, tier_a_high = _tier_band("tier_a")
        tier_b_low, tier_b_high = _tier_band("tier_b")
        return await self.repo.get_review_progress(
            bulk.id, current_tier, tier_a_low, tier_a_high, tier_b_low, tier_b_high)

    async def _bulk_items(self, bulks: list) -> list[dict]:
        ids = [b.id for b in bulks]
        pending = await self.bulks.pending_counts(ids)
        running = await self.bulks.running_bulk_ids(ids)
        items = []
        for bulk in bulks:
            # Only an open bulk is under review; a closed one reports no live remainder.
            tier_remaining = (await self._review_progress(bulk))[0] if bulk.status == "open" else None
            items.append({
                "id": str(bulk.id),
                "name": bulk.name or str(bulk.id),  # the column is nullable; the wire name never is
                "status": bulk.status,
                "stage": bulk.stage,
                "created_at": bulk.created_at,
                "completed_at": bulk.completed_at,
                "merged_into": str(bulk.merged_into) if bulk.merged_into else None,
                "stats": bulk.stats,
                "pending_count": pending.get(bulk.id, 0),
                "tier_remaining": tier_remaining,
                "job_running": bulk.id in running,
            })
        return items

    async def list_bulks(self, include_closed: bool = False) -> list[dict]:
        return await self._bulk_items(await self.bulks.list_recent(include_closed=include_closed))

    async def get_bulk(self, bulk_id: UUID) -> dict:
        bulk = await self.bulks.get(bulk_id)
        if bulk is None:
            raise HTTPException(status_code=404, detail=f"no ingestion bulk {bulk_id}")
        return (await self._bulk_items([bulk]))[0]

    async def merge_bulks(self, source_id: UUID, target_id: UUID) -> dict:
        """Folds `source_id` into `target_id` and returns the target (see IngestionBulkRepository.merge)."""
        try:
            target = await self.bulks.merge(source_id, target_id)
        except BulkResolutionError as e:
            raise bulk_http_error(e) from e
        return (await self._bulk_items([target]))[0]

    async def get_run_status(self, batch_id: Optional[UUID] = None) -> dict:
        if batch_id is None:
            bulk = await self._open_bulk(None)
        else:
            # A named bulk is shown whatever its status, so a finished bulk still reports how it ended.
            bulk = await self.bulks.get(batch_id)
            if bulk is None:
                raise HTTPException(status_code=404, detail=f"no ingestion bulk {batch_id}")

        tier_remaining, blocked_total = await self._review_progress(bulk)

        return {
            "run_id": str(bulk.id),
            "bulk_name": bulk.name,
            "status": _WIRE_STATUS.get(bulk.status, bulk.status),
            "stage": bulk.stage,
            "stats": bulk.stats,
            "tier_remaining": tier_remaining,
            "blocked_total": blocked_total,
            "created_at": bulk.created_at,
            "completed_at": bulk.completed_at,
        }

    async def list_pending(self, batch_id: Optional[UUID] = None) -> list[dict]:
        resolved_id = await self._resolve_batch_id(batch_id)
        rows = await self.repo.list_pending_images(resolved_id)
        return [
            {"image_id": str(image_id), "filename": filename, "created_at": created_at}
            for image_id, filename, created_at in rows
        ]

    async def list_clusters(
        self, tier: str, batch_id: Optional[UUID] = None,
        cursor: Optional[str] = None, limit: int = 40,
    ) -> dict:
        resolved_id = await self._resolve_batch_id(batch_id)
        low, high = _tier_band(tier)
        rows = await self.repo.get_tier_candidate_rows(resolved_id, tier, low, high)

        split_cfg = _split_params(tier)  # None when splitting is disabled

        uf = UnionFind()
        member_info: dict[str, dict] = {}
        edges: list[dict] = []
        member_uuids: set = set()
        pairs_by_member: dict = defaultdict(list)

        for id1, filename1, status1, id2, filename2, status2, distance, match_source, distance_source in rows:
            uf.connect(id1, id2)
            member_info[id1] = {"image_id": str(id1), "filename": filename1, "status": status1}
            member_info[id2] = {"image_id": str(id2), "filename": filename2, "status": status2}
            member_uuids.update((id1, id2))
            if split_cfg is not None:
                pairs_by_member[id1].append((id2, distance))
                pairs_by_member[id2].append((id1, distance))
            edges.append({
                "image_id1": str(id1), "image_id2": str(id2),
                "distance": distance, "match_source": match_source, "distance_source": distance_source,
            })

        if split_cfg is not None:
            # get_tier_candidate_rows returns rows in unspecified order, so a loose member
            # with two exactly-equal-distance edges into different subgroups would otherwise
            # attach to whichever neighbour came first in row order -- non-deterministic
            # across identical requests. Sorting by (distance, str(id)) makes it stable.
            for adj in pairs_by_member.values():
                adj.sort(key=lambda p: (p[1], str(p[0])))

        # OCR text is the primary review signal for both tiers (same OCR-first priority the
        # review-duplicates skill already used) -- empirical validation (2026-07-25) found
        # Tier A's original "thumbnails alone are decisive" premise doesn't hold universally
        # (e.g. visually-similar-format-but-different-text meme cards), so the operational
        # order now runs OCR before Tier A review, not just before Tier B's. This method
        # doesn't need to know or care which tier it's serving -- it always fetches OCR text.
        ocr_texts = await self.repo.get_ocr_texts(
            member_uuids, settings.OCR.CONFIDENCE_MIN, settings.OCR.LANG_SCORE_MIN,
        )
        text_heavy_ids = await self.repo.get_text_heavy_ids(member_uuids)
        for uid, info in member_info.items():
            info["ocr_text"] = ocr_texts.get(uid)
            info["text_heavy"] = uid in text_heavy_ids

        clusters = []
        for root in uf.list_clusters():
            blob = uf.get_cluster(root)
            groups = (
                split_for_review(blob, pairs_by_member, **split_cfg)
                if split_cfg is not None
                else [blob]
            )
            # Bucket this blob's edges by group in one pass (O(E)) rather than re-scanning
            # the full edge list per group -- splitting multiplies the group count ~10-20x.
            group_of = {str(m): gi for gi, g in enumerate(groups) for m in g}
            buckets: list[list[dict]] = [[] for _ in groups]
            for e in edges:
                gi = group_of.get(e["image_id1"])
                if gi is not None and gi == group_of.get(e["image_id2"]):
                    buckets[gi].append(e)

            for gi, group in enumerate(groups):
                member_ids = {str(m) for m in group}
                group_edges = buckets[gi]
                min_distance = min((e["distance"] for e in group_edges), default=1.0)
                sort_key = (min_distance, min(member_ids))

                total_members = len(group)
                # Members in review order: pending images first (they need a decision), then
                # active context; within each, tightest-matched first. When the cap fires,
                # the kept set is still the tightest CLUSTER_MEMBER_CAP members.
                ranked = _members_by_tightest_edge(group, group_edges)
                info_by_str = {str(m): member_info[m] for m in group}
                if total_members > CLUSTER_MEMBER_CAP:
                    ranked = ranked[:CLUSTER_MEMBER_CAP]
                    keep = set(ranked)
                    group_edges = [e for e in group_edges
                                   if e["image_id1"] in keep and e["image_id2"] in keep]
                ranked.sort(key=lambda i: info_by_str[i]["status"] != "pending")  # stable
                members = [info_by_str[i] for i in ranked]

                clusters.append({
                    "members": members,
                    "edges": group_edges,
                    "total_members": total_members,
                    "_sort_key": sort_key,
                })

        clusters.sort(key=lambda c: c["_sort_key"])

        decoded = _decode_cursor(cursor)
        if decoded is not None:
            # A partial resolve between page fetches can reshape a cluster so its new
            # min_distance sorts *before* the current cursor -- it then won't reappear until
            # the next page-1 reload. Intentional and lossless: ingest_promote never promotes
            # an image that still has an unresolved candidate pair, so a briefly-skipped
            # cluster is picked back up on the reload the frontend does once the queue drains.
            clusters = [c for c in clusters if c["_sort_key"] > decoded]

        page = clusters[:limit]
        has_next = len(clusters) > limit
        next_cursor = _encode_cursor(*page[-1]["_sort_key"]) if (page and has_next) else None

        for c in page:
            c.pop("_sort_key", None)
        return {"items": page, "next_cursor": next_cursor, "has_next": has_next}

    async def list_tier_b_review(self, batch_id: Optional[UUID] = None,
                                 cursor: Optional[str] = None, limit: int = 40) -> dict:
        resolved_id = await self._resolve_batch_id(batch_id)
        low, high = _tier_band("tier_b")
        decoded = _decode_cursor(cursor)
        subjects, candidates = await self.repo.list_tier_b_review_page(
            resolved_id, low, high, decoded, limit, CANDIDATE_CAP)

        has_next = len(subjects) > limit
        page = subjects[:limit]

        # The repo returns each subject's candidates pre-sorted and pre-capped at CANDIDATE_CAP
        # (see docs/superpowers/specs/2026-09-11-ingestion-tier-b-candidate-query-bound.md) -- group
        # only, no re-sort/re-truncate here. CANDIDATE_CAP has exactly one enforcement point: the
        # repo call above.
        cands_by_subject: dict = {}
        shown_cand_ids: set = set()
        for c in candidates:
            cands_by_subject.setdefault(c.subject_id, []).append(c)
            shown_cand_ids.add(c.cand_id)

        subject_ids = {s.subject_id for s in page}
        member_ids = subject_ids | shown_cand_ids
        ocr = await self.repo.get_ocr_texts(
            member_ids, settings.OCR.CONFIDENCE_MIN, settings.OCR.LANG_SCORE_MIN)
        text_heavy_ids = await self.repo.get_text_heavy_ids(member_ids)

        def member(image_id, filename, status):
            return {"image_id": str(image_id), "filename": filename,
                    "status": status, "ocr_text": ocr.get(image_id),
                    "text_heavy": image_id in text_heavy_ids}

        items = [{
            "image": member(s.subject_id, s.filename, s.status),
            "candidates": [
                {"member": member(c.cand_id, c.cand_filename, c.cand_status),
                 "distance": c.distance, "match_source": c.match_source,
                 "distance_source": c.distance_source}
                for c in cands_by_subject.get(s.subject_id, [])
            ],
            "total_candidates": s.total_candidates,
        } for s in page]

        next_cursor = (_encode_cursor(page[-1].min_distance, str(page[-1].subject_id))
                       if (page and has_next) else None)
        return {"items": items, "next_cursor": next_cursor, "has_next": has_next}

    async def _record_reject(self, image_id, tier: str, exclude_ids=(), prefer_ids=()) -> None:
        """Credit the best remaining neighbour of a just-rejected image, never failing the reject."""
        async def call():
            winner = await self.repo.pick_duplicate_winner(
                image_id, tier, *_tier_band(tier), exclude_ids=exclude_ids, prefer_ids=prefer_ids)
            if winner is None:
                return None
            batch_run_id = await self.repo.get_batch_id(image_id)
            return await PopularityRepository(self.repo.session).absorb(
                image_id, winner, _TIER_SOURCE[tier], batch_run_id)

        await guarded(self.repo.session, "ingest reject", call)

    async def resolve(self, tier: str, decisions: list[dict], batch_id: Optional[UUID] = None) -> dict:
        """Apply per-image reject/keep decisions independently -- one decision's failure (DB or
        filesystem) does not affect any other decision in the same call. `decisions` is a list
        of {"image_id": UUID, "decision": "reject" | "keep"}. Partial resolution is expected --
        callers don't have to decide every member of a cluster in one call, and a partially
        successful batch is a normal outcome, not an error response.

        An image_id appearing in `move_failed` also appears in `rejected` -- the database write
        succeeded (the image IS durably rejected); only its physical file move failed. Callers
        must not treat `rejected` and `move_failed` as mutually exclusive.

        `batch_id` (the bulk the reviewer is working in) is only checked, never used to restrict the
        decisions: a cross-bulk pair shows an image of another bulk, and deciding it settles the pair
        row for both bulks.
        """
        if batch_id is not None:
            await self._open_bulk(batch_id)
        rejected, kept, failed, move_failed = [], [], [], []
        # Images rejected anywhere in this request must never be picked as a winner (they would
        # strand the credit on a rejected root); images kept in it are preferred.
        reject_ids = {e["image_id"] for e in decisions if e["decision"] == "reject"}
        keep_ids = {e["image_id"] for e in decisions if e["decision"] == "keep"}
        for entry in decisions:
            image_id = entry["image_id"]
            decision = entry["decision"]
            try:
                if decision == "reject":
                    filename = await self.repo.reject_image(image_id)
                    if filename is None:
                        continue
                    await self._record_reject(image_id, tier, reject_ids, keep_ids)
                    await record_rejection(self.repo.session, image_id)
                    await self.repo.commit()
                    try:
                        image_store.move_to_rejected(filename)
                    except Exception as move_error:
                        # Broad on purpose: shutil.move can raise shutil.Error (not an OSError
                        # subclass) as well as OSError. Anything from this call must land here,
                        # not fall through to the except below -- the DB commit already
                        # happened, so misclassifying this as `failed` would claim nothing was
                        # applied when the image is, in fact, durably rejected.
                        move_failed.append({"image_id": str(image_id), "error": str(move_error)})
                    rejected.append(str(image_id))
                elif decision == "keep":
                    await self.repo.mark_reviewed(image_id, tier)
                    await record_decision(self.repo.session, tier, "kept", image_id)
                    await self.repo.commit()
                    kept.append(str(image_id))
                else:
                    raise HTTPException(status_code=422, detail=f"Unknown decision: {decision!r}")
            except HTTPException:
                raise
            except Exception as e:
                await self.repo.rollback()
                failed.append({"image_id": str(image_id), "decision": decision, "error": str(e)})
        return {"rejected": rejected, "kept": kept, "failed": failed, "move_failed": move_failed}

    async def undo_reject(self, image_id: UUID) -> dict:
        filename = await self.repo.undo_reject(image_id)
        if filename is None:
            raise HTTPException(status_code=404, detail="Image not found or not currently rejected")
        # Committed by get_async_db after the request, as before; a popularity failure is swallowed.
        await guarded(self.repo.session, "ingest undo_reject", lambda: PopularityRepository(
            self.repo.session).reverse_open_edge(
                image_id, PopularityReason.UNDO_REJECT,
                {PopularitySource.INGEST_TIER_A, PopularitySource.INGEST_TIER_B}))
        await retract_rejection(self.repo.session, image_id)  # the undone decision no longer counts (M2a)
        try:
            image_store.move_from_rejected(filename)
        except image_store.UnsafeImagePath as refusal:
            # Like reject (move_failed): the database state is the decision and a file name that is not a plain file inside
            # the image directories cannot have been moved by us; the undo stands instead of a 500 that rolls it back.
            logger.warning("undo_reject: file name refused (%s), file not moved", type(refusal).__name__)
        return {"image_id": str(image_id), "status": "pending"}
