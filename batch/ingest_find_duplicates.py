"""
Ingestion Stage 2 (Tier A) / Stage 3 (Tier B): find near-duplicate candidate pairs for a
batch's pending images, against both the batch itself and the active corpus, via the same
incremental HNSW-assisted KNN primitive (find_duplicates) rebuild_duplicates.py uses for
the active library. See docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md and
docs/superpowers/specs/2026-07-25-duplicate-clustering-incremental-design.md.

Populates tmp_duplicates only -- listing clusters for review and resolving decisions is a
Backend API concern (Backend/app/repositories/ingestion_repository.py), not this script.

Tier A reuses clusterize.py's PROXIMITY_THRESHOLD (0.05) rather than a new constant, per
the design's "don't invent a second number for the same concept" reasoning. Tier B uses
settings.DUPLICATES.THRESHOLD (0.3) as its outer bound; the 0.05 lower bound that
distinguishes Tier B's *review queue* from Tier A's is enforced by the review query, not
here -- this script's job is just to populate candidates, generously, once per tier.

Run `extract_text_from_memes.py --status pending` *before* this script's `--tier tier_a`
call, not between Tier A and Tier B as earlier drafts of the design assumed -- empirical
validation (2026-07-25) found Tier A's "thumbnails alone are decisive" premise doesn't hold
for all content (e.g. visually-similar-format-but-different-text meme cards), so both tiers
need OCR text available for review, not just Tier B. This needs no code change here or in
the review API/UI -- both already fetch/display OCR text unconditionally per member; it's
purely an operational ordering fix. See Decision #10 in
docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md.
"""
import argparse
import asyncio
import uuid

from Backend.app.services.ingestion_metrics import record_tier_proposals
from batch.clusterize import PROXIMITY_THRESHOLD as TIER_A_THRESHOLD
from batch.rebuild_duplicates import (
    find_duplicates, _EXCLUDE_TEXT_HEAVY_PAIR, _TEXT_HEAVY_PAIR_ONLY, _OCR_LEMMA_OVERLAP_CHECK,
    CLIP_SAFETY_NET_THRESHOLD, TEXT_EMBEDDING_LOOSE_THRESHOLD, MIN_LEMMA_COUNT_FLOOR,
    MIN_LEMMA_OVERLAP_COEFFICIENT,
)
from batch.utils.bulk_lock import acquire_bulk_lock
from config.settings import load_env, settings
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.db import AsyncSessionLocal

TIER_STAGE = {"tier_a": "tier_a_review", "tier_b": "tier_b_review"}

_STAGE_ORDER = ["hash_dedup", "format_validation", "tier_a_review", "tier_b_review"]


def should_advance_stage(current_stage: str | None, target_stage: str) -> bool:
    """The stage must only ever advance, never rewind -- mirrors
    ingest_validate_formats.should_advance_stage's reasoning, generalized to two arbitrary
    stages instead of one fixed pair. A re-run of an earlier tier must not stomp a later
    stage back, which would make the frontend's tierForStage() drop the review queue until
    the later tier's find-duplicates call re-runs."""
    if current_stage not in _STAGE_ORDER:
        return False
    return _STAGE_ORDER.index(target_stage) > _STAGE_ORDER.index(current_stage)


# Probe = this batch's pending images. Corpus = the active library plus this image's own
# batch siblings -- a single filter covering both "cross-corpus" and "in-batch" matches in
# one KNN pass, tagged via match_source. See the duplicate-clustering prereq's scoping table.
_BATCH_PROBE_SQL = """
    SELECT i.id, e.embedding
    FROM images i
    JOIN embeddings e ON e.image_id = i.id
    WHERE i.status = 'pending' AND i.ingestion_batch_id = :batch_id
"""

_BATCH_PROBE_SQL_OCR_TEXT = """
    SELECT i.id, oe.embedding
    FROM images i
    JOIN ocr_text_embeddings oe ON oe.image_id = i.id
    WHERE i.status = 'pending' AND i.ingestion_batch_id = :batch_id
"""

# The corpus side is the active library plus the pending images of every OPEN bulk (this probe's own
# bulk included), so a pair split across two bulks is found by whichever bulk is discovered later
# (its sibling must already have an embedding, the inner joins drop images without one).
_OPEN_BULK_CORPUS = (
    "(i2.status = 'active' OR (i2.status = 'pending' AND i2.ingestion_batch_id IN "
    "(SELECT id FROM ingestion_bulks WHERE status = 'open')))"
)

_BATCH_CORPUS_FILTER_SQL_CLIP = f"""
    {_OPEN_BULK_CORPUS}
    AND ({_EXCLUDE_TEXT_HEAVY_PAIR})
"""

_BATCH_CORPUS_FILTER_SQL_CLIP_SAFETY_NET = f"""
    {_OPEN_BULK_CORPUS}
    AND ({_TEXT_HEAVY_PAIR_ONLY})
"""

_BATCH_CORPUS_FILTER_SQL_OCR_TEXT = f"""
    {_OPEN_BULK_CORPUS}
"""


async def find_batch_duplicates(session, batch_id, k: int, threshold: float) -> int:
    """Populate tmp_duplicates with candidate pairs for `batch_id`'s pending images, at the
    given threshold, across all three signals (general CLIP excluding text-heavy pairs, CLIP
    safety net for text-heavy pairs, OCR-text for text-heavy pairs). Safe to call once per tier
    (Tier A tight, Tier B loose) -- a pair already found by an earlier, tighter call, or by a
    different signal, is a no-op via ON CONFLICT DO NOTHING.

    The OCR-text probe always runs at TEXT_EMBEDDING_LOOSE_THRESHOLD regardless of `threshold` or
    which tier is calling -- deliberately, not by coincidence. This mirrors this file's own
    already-established convention for the CLIP probe itself: the tier_b CLIP call already
    inserts generously all the way down to distance 0, relying entirely on the review query's own
    band filtering (get_tier_candidate_rows/list_tier_b_review_page's `distance >= low AND
    distance < high`) to decide which UI tier a stored row surfaces in -- not on which probe call
    inserted it. See docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md's §4
    for why deriving a tighter value via e.g. min(threshold, TEXT_EMBEDDING_LOOSE_THRESHOLD) would
    be a real bug, not a simplification.

    The safety-net probe reuses _BATCH_PROBE_SQL unchanged (all pending images in the batch, not
    scoped to text_heavy on the probe side) -- unlike rebuild_duplicates.py's own safety-net
    probe, this file's probes have no incremental skip condition to begin with (this function
    probes every pending image in the batch every time, relying entirely on ON CONFLICT DO
    NOTHING), so there is no analogous incremental-staleness risk here to design around. The
    corpus filter alone (_BATCH_CORPUS_FILTER_SQL_CLIP_SAFETY_NET) correctly finds zero candidates
    for a non-text-heavy probe image regardless.

    Since 2026-09-19, the OCR-text probe additionally requires a lexical-overlap corroboration
    check (ocr_lemmas-based, see docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md)
    before a candidate is inserted -- identical mechanism to rebuild_duplicates.py's own OCR-text
    probe, imported from that module rather than redefined here."""
    inserted = await find_duplicates(
        session, _BATCH_PROBE_SQL, _BATCH_CORPUS_FILTER_SQL_CLIP, k, threshold,
        distance_source="clip", extra_params={"batch_id": batch_id},
    )
    inserted += await find_duplicates(
        session, _BATCH_PROBE_SQL, _BATCH_CORPUS_FILTER_SQL_CLIP_SAFETY_NET, k, CLIP_SAFETY_NET_THRESHOLD,
        distance_source="clip", extra_params={"batch_id": batch_id},
    )
    inserted += await find_duplicates(
        session, _BATCH_PROBE_SQL_OCR_TEXT, _BATCH_CORPUS_FILTER_SQL_OCR_TEXT, k,
        TEXT_EMBEDDING_LOOSE_THRESHOLD,
        distance_source="ocr_text", embedding_table="ocr_text_embeddings",
        extra_params={
            "batch_id": batch_id,
            "min_lemma_count": MIN_LEMMA_COUNT_FLOOR,
            "min_overlap_coefficient": MIN_LEMMA_OVERLAP_COEFFICIENT,
        },
        extra_where_sql=_OCR_LEMMA_OVERLAP_CHECK,
    )
    return inserted


async def record_proposals(session, batch_id, tier: str) -> None:
    """The pending images of the run that this tier's review will show are the denominators of its business metrics
    (screenshot recut epic, M2a). Idempotent: a re-run, a late-dropped file or the other tier's call adds only what is new."""
    from Backend.app.services.ingestion_service import _tier_band  # lazy: the service imports batch.clusterize
    low, high = _tier_band(tier)
    await record_tier_proposals(session, tier, batch_id, low, high)


async def resolve_bulk(session, bulk_id: uuid.UUID | None):
    """The bulk to discover for. The no-open-bulk case keeps its old RuntimeError wording
    (ingest_auto_prep matches on it); other resolution errors propagate as BulkResolutionError."""
    try:
        return await IngestionBulkRepository(session).resolve(bulk_id)
    except BulkResolutionError as e:
        if e.code == "no_open_bulk":
            raise RuntimeError("No ingestion run is currently in progress -- run ingest_hash_dedup.py first.") from e
        raise


async def run_tier(session, tier: str, k: int, threshold: float, bulk_id: uuid.UUID | None = None):
    """One tier's discovery for one bulk, under the bulk's lock. Returns (bulk, inserted)."""
    bulks = IngestionBulkRepository(session)
    bulk = await resolve_bulk(session, bulk_id)
    if not await acquire_bulk_lock(session, bulk.id):
        raise RuntimeError(f"Ingestion bulk {bulk.id} is busy with another job -- try again shortly.")
    # Status and stage read before the lock may be stale: a job holding the lock can have moved
    # the bulk on meanwhile. Re-read under the lock.
    await session.refresh(bulk)
    await bulks.resolve(bulk.id)

    inserted = await find_batch_duplicates(session, bulk.id, k=k, threshold=threshold)
    await record_proposals(session, bulk.id, tier)
    await bulks.set_stage(bulk.id, TIER_STAGE[tier])  # forward-only
    return bulk, inserted


async def main(env: str | None, tier: str, k: int | None, bulk_id: uuid.UUID | None = None) -> None:
    load_env(env)
    resolved_k = k if k is not None else settings.DUPLICATES.K
    threshold = TIER_A_THRESHOLD if tier == "tier_a" else settings.DUPLICATES.THRESHOLD

    async with AsyncSessionLocal() as session:
        bulk, inserted = await run_tier(session, tier, resolved_k, threshold, bulk_id)
        await session.commit()

    print(f"Ingestion bulk {bulk.id} [{tier}]: {inserted} candidate pair(s) "
          f"(k={resolved_k}, threshold={threshold}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--tier", choices=["tier_a", "tier_b"], default="tier_a")
    parser.add_argument("--k", type=int, default=None,
                         help="Neighbors considered per probe image (default: settings.DUPLICATES.K)")
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                         help="The bulk to discover for (default: the only open bulk)")
    args = parser.parse_args()
    asyncio.run(main(args.env, args.tier, args.k, args.bulk_id))
