"""
Ingestion stage 1: hash-based dedup of a new image batch, before any embeddings exist.

See docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md and
docs/superpowers/specs/2026-08-08-ingestion-hash-dedup-incremental-design.md. This is
Stage 0 (intake) + Stage 1 (hash dedup) only -- Tier A/B near-duplicate review
(embeddings, OCR, human review) are later phases, not implemented here.

Flow, for the files this invocation claims in PATH_INGESTION_SOURCE (the N oldest regular
files directly in it when --limit N is given, all of them otherwise; subfolders are ignored):
  1. In-batch: files with identical content hashes are deduped, keeping one (lexicographic
     order -- they're byte-identical, so it doesn't matter which); the rest move to
     PATH_INGESTION_SOURCE/duplicates/.
  2. Cross-corpus: survivors whose hash matches an existing *active* image's content_hash, or a
     *pending* image's in an OPEN bulk (any open bulk; a pending image of a closed bulk is out of
     every review path and is not a keeper), also move to duplicates/ -- same tier as in-batch
     matches, both are exact-hash decisions, just compared against a different set. The copy is
     credited to that keeper as a popularity absorption, whether the keeper is active or pending.
  3. Remaining survivors are registered as `pending` Image rows of the bulk (content_hash stored
     at registration time, so this check never needs to re-hash the existing corpus on a future
     run) and their files move into BASE_PATH, same filename, ready for Tier A.

Without --bulk-id every invocation starts a NEW ingestion bulk (see
docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md); several bulks can be in flight
at once, each with its own stage and stats on the ingestion_bulks row. With --bulk-id the
invocation adds newly-dropped files to an existing open bulk, but only while that bulk is still at
the hash_dedup or format_validation stage -- once duplicate discovery has started, start a new bulk
instead (BulkResolutionError "not_open"). Newly-added pending images need the rest of the pipeline
re-run to get review coverage: build_image_embeddings.py --status pending --incremental, then
extract_text_from_memes.py --status pending, then ingest_find_duplicates.py for whichever tier(s)
are relevant -- all already safe to re-run (see CLAUDE.md's ingestion pipeline section). Skipping
the embeddings step is not just incomplete: ingest_find_duplicates.py's probe is an inner join
against embeddings, so an image with none is silently excluded from review entirely and could
reach ingest_promote.py unreviewed. A Postgres advisory lock (acquire_run_lock) serializes
concurrent invocations of *this* script against each other and against ingest_abort (so two starts,
or a start and an abort, don't race on PATH_INGESTION_SOURCE's filesystem state), and the bulk's own
lock (acquire_bulk_lock) keeps other per-bulk jobs off the bulk meanwhile. A join is refused while a
tracked job (an Admin prep, Tier B, text filter, promote) is attached to the bulk: images added after
the prep's embeddings step would be skipped by Tier A's inner join and could be promoted unreviewed.

Known limitation: matches trends_batch.py's crash-safety posture, not a stricter one --
the bulk row and whatever registrations/moves happened before a failure are
committed regardless (via a `finally: await session.commit()`). A failure while creating a
brand-new bulk marks it `aborted` only when it registered no image; once it has registered some
(their files are already in BASE_PATH) it stays `open`, so ingest_abort can move them back or the
operator can resume it. A failure while joining an existing bulk leaves it `open` too -- see
resolve_batch's `is_new` return value. Either way,
already-registered pending images survive as-is rather than being rolled back. Not
addressed further here -- not worth over-engineering before this pipeline has run against
real data at volume.
"""
import argparse
import asyncio
import os
import shutil
import uuid
from collections.abc import Collection

from sqlalchemy import and_, or_, select, text

from batch.utils.bulk_lock import acquire_bulk_lock
from batch.utils.file_hash import sha256_file
from batch.utils.run_progress import report_progress
from batch.utils.safe_move import move_without_overwrite
from config.settings import load_env, settings
from repository.images import ImagesRepository
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from repository.popularity import DroppedCopy, PopularityRepository, guarded
from Storage.db import AsyncSessionLocal
from Storage.models import Image, IngestionBulk, PopularitySource


def _keeper_status_clause():
    """An image a new file can be a hash duplicate of: active, or pending in an OPEN bulk. A pending image of a
    closed (aborted, merged, completed) bulk is out of every review and promote path, so treating it as the keeper
    would drop every later copy of that file into duplicates/ for good."""
    return or_(
        Image.status == "active",
        and_(Image.status == "pending",
             Image.ingestion_batch_id.in_(select(IngestionBulk.id).where(IngestionBulk.status == "open"))),
    )


def select_inbox_files(source_path: str, limit: int | None = None) -> list[str]:
    """The top-level non-directory entries of source_path, oldest first (mtime, then name); at
    most `limit` of them (None = all)."""
    entries = []
    for name in os.listdir(source_path):
        full = os.path.join(source_path, name)
        if not os.path.isdir(full):
            entries.append((os.path.getmtime(full), name))
    entries.sort()
    names = [name for _, name in entries]
    return names if limit is None else names[:limit]


def hash_incoming_files(source_path: str, files: list[str] | None = None) -> dict[str, list[str]]:
    """Hash the given files (default: every regular file directly in source_path, non-recursive).
    Returns content_hash -> [filenames]."""
    hash_to_files: dict[str, list[str]] = {}
    filenames = files if files is not None else select_inbox_files(source_path)
    for done, filename in enumerate(filenames, start=1):
        content_hash = sha256_file(os.path.join(source_path, filename))
        hash_to_files.setdefault(content_hash, []).append(filename)
        report_progress("ingest_hash_dedup", "files", done, len(filenames))
    return hash_to_files


def dedupe_in_batch(source_path: str, hash_to_files: dict[str, list[str]], duplicates_dir: str) -> dict[str, str]:
    """Keep one file per hash (lexicographically first filename), move the rest to
    duplicates_dir. Returns filename -> content_hash for survivors."""
    survivors: dict[str, str] = {}
    moved = 0
    for content_hash, filenames in hash_to_files.items():
        filenames_sorted = sorted(filenames)
        keeper = filenames_sorted[0]
        survivors[keeper] = content_hash
        for dup in filenames_sorted[1:]:
            os.makedirs(duplicates_dir, exist_ok=True)
            shutil.move(os.path.join(source_path, dup), os.path.join(duplicates_dir, dup))
            moved += 1
    if moved:
        print(f"  in-batch duplicates moved to duplicates/: {moved}")  # counts only, no file names in the log
    return survivors


async def dedupe_cross_corpus(
    session, source_path: str, survivors: dict[str, str], duplicates_dir: str
) -> dict[str, str]:
    """Drop any survivor whose hash already matches an active or pending image (of any
    ingestion bulk), moving it to duplicates_dir. Returns filename -> content_hash for the remainder."""
    if not survivors:
        return survivors

    result = await session.execute(
        select(Image.content_hash).where(
            _keeper_status_clause(),
            Image.content_hash.in_(set(survivors.values())),
        )
    )
    existing_hashes = {row[0] for row in result.all()}
    if not existing_hashes:
        return survivors

    remaining: dict[str, str] = {}
    moved = 0
    for filename, content_hash in survivors.items():
        if content_hash in existing_hashes:
            os.makedirs(duplicates_dir, exist_ok=True)
            shutil.move(os.path.join(source_path, filename), os.path.join(duplicates_dir, filename))
            moved += 1
        else:
            remaining[filename] = content_hash
    if moved:
        print(f"  already in the library or in an open bulk, moved to duplicates/: {moved}")
    return remaining


async def register_and_move_to_base_path(
    session, source_path: str, base_path: str, survivors: dict[str, str], batch_id
) -> list:
    """Move each survivor's file into base_path (renaming on a filename collision --
    the ingestion inbox and the active library can share a filename despite having
    different content, since identical-content files were already caught by hash-based
    dedup above) and register it as a pending Image row using whichever filename it
    actually ended up with there."""
    images_repo = ImagesRepository(session)
    registered_ids = []
    renamed = 0
    os.makedirs(base_path, exist_ok=True)
    for filename, content_hash in survivors.items():
        final_filename = move_without_overwrite(os.path.join(source_path, filename), base_path)
        if final_filename != filename:
            renamed += 1
        image = await images_repo.register_image(
            final_filename, status="pending", content_hash=content_hash, ingestion_batch_id=batch_id,
        )
        registered_ids.append(image.id)
    if renamed:
        print(f"  renamed to avoid overwriting a library file: {renamed}")
    return registered_ids


async def active_winners_by_hash(session, hashes: Collection[str]) -> dict[str, uuid.UUID]:
    """For each hash with at least one active or pending image, the most popular such image
    (ties to the earliest created_at)."""
    if not hashes:
        return {}
    result = await session.execute(
        select(Image.content_hash, Image.id)
        .where(_keeper_status_clause(), Image.content_hash.in_(set(hashes)))
        .order_by(Image.popularity.desc(), Image.created_at.asc(), Image.id.asc())
    )
    winners: dict[str, uuid.UUID] = {}
    for content_hash, image_id in result.all():
        winners.setdefault(content_hash, image_id)
    return winners


def plan_dropped_copies(
    hash_to_files: dict[str, list[str]], invocation_id: str
) -> dict[str, tuple[str, list[DroppedCopy]]]:
    """Per hash with more than one file: the keeper name (lexicographically first, as
    dedupe_in_batch) and a DroppedCopy for each extra file."""
    plan: dict[str, tuple[str, list[DroppedCopy]]] = {}
    for content_hash, filenames in hash_to_files.items():
        if len(filenames) < 2:
            continue
        ordered = sorted(filenames)
        plan[content_hash] = (
            ordered[0],
            [DroppedCopy(f, content_hash, f"{invocation_id}:{f}") for f in ordered[1:]],
        )
    return plan


async def record_popularity(
    session, batch_id, invocation_id: str, plan, survivors_before_corpus: dict[str, str],
    remaining: dict[str, str], registered_ids: list,
) -> dict:
    """Credit dropped copies to their winners. Never raises and never commits: a failure only
    increments popularity_skipped."""
    recorded = 0
    skipped = 0
    repo = PopularityRepository(session)

    cross_keepers = {f: h for f, h in survivors_before_corpus.items() if f not in remaining}
    total = sum(len(c) for _, c in plan.values()) + len(cross_keepers)
    if total == 0:
        return {"popularity_copies_recorded": 0, "popularity_skipped": 0}

    hashes = set(plan) | set(survivors_before_corpus.values())
    winners = await guarded(session, "hash winners", lambda: active_winners_by_hash(session, hashes))
    if winners is None:
        return {"popularity_copies_recorded": 0, "popularity_skipped": total}

    # register_and_move_to_base_path returns one id per survivor, in order; on a length mismatch
    # map nothing (extras are then counted as skipped) rather than credit the wrong image.
    registered_by_hash = (
        {remaining[f]: i for f, i in zip(remaining.keys(), registered_ids)}
        if len(registered_ids) == len(remaining) else {}
    )

    async def credit(winner_id, copies, source, label):
        nonlocal recorded, skipped
        if not copies:
            return
        got = await guarded(
            session, label,
            lambda: repo.record_dropped_copies(winner_id, copies, batch_id, source),
        )
        if got is None:
            skipped += len(copies)
        else:
            recorded += got

    for content_hash, (_keeper, extras) in plan.items():
        winner = winners.get(content_hash)
        if winner is not None:
            await credit(winner, extras, PopularitySource.HASH_IN_BATCH, f"hash copies {content_hash}")
        elif content_hash in registered_by_hash:
            await credit(registered_by_hash[content_hash], extras, PopularitySource.HASH_IN_BATCH,
                         f"hash copies {content_hash}")
        else:
            skipped += len(extras)

    for filename, content_hash in cross_keepers.items():
        winner = winners.get(content_hash)
        if winner is None:
            skipped += 1
            continue
        await credit(
            winner, [DroppedCopy(filename, content_hash, f"{invocation_id}:{filename}")],
            PopularitySource.HASH_CROSS_CORPUS, f"hash copies {content_hash}",
        )

    return {"popularity_copies_recorded": recorded, "popularity_skipped": skipped}


async def run(session, source_path: str, base_path: str, batch_id, files: list[str] | None = None) -> dict:
    """Stage 1 end to end over `files` (default: the whole inbox). Returns stats for the caller to
    record on the bulk."""
    duplicates_dir = os.path.join(source_path, "duplicates")

    hash_to_files = hash_incoming_files(source_path, files)
    intake_count = sum(len(v) for v in hash_to_files.values())

    invocation_id = uuid.uuid4().hex
    plan = plan_dropped_copies(hash_to_files, invocation_id)

    survivors = dedupe_in_batch(source_path, hash_to_files, duplicates_dir)
    hash_duplicates_in_batch = intake_count - len(survivors)

    survivors_before_corpus = survivors
    survivors = await dedupe_cross_corpus(session, source_path, survivors, duplicates_dir)
    hash_duplicates_cross_corpus = intake_count - hash_duplicates_in_batch - len(survivors)

    registered_ids = await register_and_move_to_base_path(session, source_path, base_path, survivors, batch_id)

    popularity_stats = await record_popularity(
        session, batch_id, invocation_id, plan, survivors_before_corpus, survivors, registered_ids,
    )

    return {
        "intake": intake_count,
        "hash_duplicates_in_batch": hash_duplicates_in_batch,
        "hash_duplicates_cross_corpus": hash_duplicates_cross_corpus,
        "registered": len(registered_ids),
        **popularity_stats,
    }


async def acquire_run_lock(session) -> bool:
    """Postgres advisory lock scoped to the current transaction, released automatically at
    commit/rollback. Serializes concurrent ingest_hash_dedup.py invocations against each
    other for this environment (each environment is a separate Postgres instance, so one
    fixed key needs no environment-scoping) -- without it, two operators re-joining the
    same active run at once could race on PATH_INGESTION_SOURCE's filesystem state."""
    return (await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext('ingest_hash_dedup')::bigint)")
    )).scalar_one()


def _check_joinable(bulk) -> None:
    if bulk.stage not in ("hash_dedup", "format_validation"):
        raise BulkResolutionError(
            "not_open",
            f"bulk {bulk.id} is at stage {bulk.stage}; files can only be added before duplicate "
            "discovery starts -- start a new bulk instead (run without --bulk-id)",
        )


async def resolve_batch(bulks_repo: IngestionBulkRepository, bulk_id: uuid.UUID | None, name: str | None = None):
    """Without bulk_id start a new bulk; with it, join that bulk if it is open and still at the
    hash_dedup or format_validation stage. Returns (bulk, is_new)."""
    if bulk_id is None:
        return await bulks_repo.create(name), True
    bulk = await bulks_repo.resolve(bulk_id)
    _check_joinable(bulk)
    print(f"Joining ingestion bulk {bulk.id} (stage={bulk.stage})")
    return bulk, False


def accumulate_stats(existing: dict, new: dict) -> dict:
    """Add this invocation's counts on top of whatever the batch has accumulated so far, so
    re-running Stage 1 against an already-active run reports running totals instead of
    silently overwriting earlier numbers -- BatchRunRepository.update_stats() itself merges
    by overwrite, not by sum, so this has to happen before calling it."""
    return {key: existing.get(key, 0) + value for key, value in new.items()}


async def start_bulk(
    session, source_path: str, base_path: str, *,
    bulk_id: uuid.UUID | None = None, limit: int | None = None, name: str | None = None,
) -> uuid.UUID:
    """Stage 1 on one session: serialise against other starts, create or join the bulk, claim the
    files, run, add the stats to the bulk. Commits (also on failure, for crash safety)."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be a positive number")
    if not await acquire_run_lock(session):
        raise RuntimeError(
            "Another ingest_hash_dedup.py run is already in progress for this "
            "environment -- try again shortly."
        )
    bulks = IngestionBulkRepository(session)
    bulk, is_new = await resolve_batch(bulks, bulk_id, name)
    try:
        if not await acquire_bulk_lock(session, bulk.id):
            raise RuntimeError(f"Ingestion bulk {bulk.id} is busy with another job -- try again shortly.")
        if not is_new:
            # The status and stage read before the lock may be stale: a job holding the lock (e.g.
            # ingest_find_duplicates) can have advanced the bulk meanwhile. Re-read under the lock.
            await session.refresh(bulk)
            await bulks.resolve(bulk.id)
            _check_joinable(bulk)
        files = select_inbox_files(source_path, limit)
        stats = await run(session, source_path, base_path, bulk.id, files)
        # The bulk stays open: Stage 1 is only the first of several stages spanning later
        # invocations and human review; ingest_promote closes it.
        await bulks.add_stats(bulk.id, stats)
        if is_new and not await _has_images(session, bulk.id):
            # Nothing registered (empty inbox, or every claimed file was a duplicate): do not leave an open empty
            # bulk behind -- several open bulks make every unqualified call fail with bulk_required.
            await bulks.abort(bulk.id)
            print(f"No new images; bulk {bulk.id} not kept.")
    except Exception:
        if is_new:
            if await _has_images(session, bulk.id):
                # Some images were registered (their files are in BASE_PATH): keep the bulk open so ingest_abort can
                # move them back to the inbox or the operator can resume it. An aborted bulk would strand them.
                print(f"Bulk {bulk.id} failed after registering images; it stays open -- "
                      "resume it or run ingest_abort --bulk-id on it.")
            else:
                await bulks.abort(bulk.id)
        raise
    finally:
        await session.commit()
    return bulk.id


async def _has_images(session, bulk_id: uuid.UUID) -> bool:
    return (await session.execute(
        select(Image.id).where(Image.ingestion_batch_id == bulk_id).limit(1)
    )).first() is not None


async def main(
    env: str | None, *, bulk_id: uuid.UUID | None = None, limit: int | None = None, name: str | None = None,
) -> uuid.UUID:
    load_env(env)
    source_path = settings.get("PATH_INGESTION_SOURCE")
    if not source_path:
        raise RuntimeError("PATH_INGESTION_SOURCE is required but not set")
    base_path = settings.BASE_PATH

    async with AsyncSessionLocal() as session:
        result = await start_bulk(session, source_path, base_path, bulk_id=bulk_id, limit=limit, name=name)
        bulk = await IngestionBulkRepository(session).get(result)
        print(f"Ingestion bulk {result}: {bulk.stats if bulk else None}")
    return result


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                        help="add files to this existing bulk (hash_dedup / format_validation stage only)")
    parser.add_argument("--limit", type=_positive_int, default=None,
                        help="claim only the N oldest files of the inbox")
    parser.add_argument("--name", default=None, help="name of a new bulk")
    args = parser.parse_args()
    asyncio.run(main(args.env, bulk_id=args.bulk_id, limit=args.limit, name=args.name))
