"""
Ingestion abort: abandon one ingestion bulk (--bulk-id, default: the only open bulk).

Undoes every pending/rejected image the bulk registered -- moves each file back to
PATH_INGESTION_SOURCE and deletes its Image row (every images.id FK in Storage/models.py
is ondelete='CASCADE', so embeddings/ocr_texts/tmp_duplicates/tmp_clusters clean up
automatically). Marks the ingestion_bulks row 'aborted'. It works under the global inbox lock
(shared with ingest_hash_dedup, so a start never hashes files this moves back) and the bulk's lock,
refuses while a tracked job (an Admin prep, Tier B, text filter, promote) is attached to the bulk, and
never touches another bulk: images of other bulks that were compared against the aborted
one lose only their pair rows (the cascade). Already-active (promoted) images in the bulk are
never touched -- undoing a promotion is out of scope, see
docs/superpowers/specs/2026-08-07-ingestion-abort-design.md and
docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md.

Known limitation: file moves are real, immediate OS operations, but the DB delete is
staged inside main()'s single final commit. If the process dies after some files have
already moved back but before that commit, those images' rows still exist pointing at
files no longer in BASE_PATH -- this self-heals on the next unregister_deleted_images run
(which already deletes rows for images whose files don't exist), matching
ingest_hash_dedup.py's own accepted crash-safety posture. Similarly, if a file exists but
the move itself fails (permission error, disk full, etc.), the row is still deleted --
deliberately, so one bad file doesn't block the rest of the batch -- but the file itself is
then silently orphaned in BASE_PATH: not in the inbox (so it's never re-ingested), and no
longer referenced by any DB row (so it's invisible to the pipeline). Not addressed further
here.
"""
import argparse
import asyncio
import os
import uuid

from sqlalchemy import delete, select

from batch.utils.bulk_lock import acquire_bulk_lock, acquire_run_lock
from batch.utils.safe_move import move_without_overwrite
from Backend.app.repositories.ingestion_repository import IngestionRepository
from config.settings import load_env, settings
from metrics.listener import SimpleMetricsListener
from repository.ingestion_bulks import IngestionBulkRepository
from Storage.db import AsyncSessionLocal
from repository.popularity import PopularityRepository, guarded
from Storage.models import Image, PopularityAbsorption, PopularityKind, PopularityReason


async def _reverse_edges_into_survivors(session, aborted_ids: set, metrics) -> None:
    """Give surviving winners their popularity back: reverse every open absorb edge whose loser is being
    deleted and whose winner is not. Edges between two aborted images are left (both ends vanish); edges
    with no loser image (hash leaf edges) are never selected. A failure here is counted, never raised."""
    popularity = PopularityRepository(session)
    edge_ids = await guarded(session, "abort select", lambda: _open_edge_ids(session, aborted_ids))
    if edge_ids is None:
        metrics.increment("popularity_skipped")
        return
    for edge_id in edge_ids:
        reversed_row = await guarded(
            session, "abort", lambda edge_id=edge_id: popularity.reverse(edge_id, PopularityReason.ABORT))
        metrics.increment("popularity_reversed" if reversed_row is not None else "popularity_skipped")


async def _open_edge_ids(session, aborted_ids: set) -> list:
    result = await session.execute(
        select(PopularityAbsorption.id).where(
            PopularityAbsorption.kind == PopularityKind.ABSORB,
            PopularityAbsorption.reversed_by_id.is_(None),
            PopularityAbsorption.loser_image_id.in_(aborted_ids),
            PopularityAbsorption.winner_image_id.not_in(aborted_ids),
        )
    )
    return [row[0] for row in result.all()]


async def run(session, source_path: str, base_path: str, batch_id) -> SimpleMetricsListener:
    """Undo every pending/rejected image in this batch: move its file back to
    source_path, then delete its row. Returns metrics; does not commit or touch the
    batch_runs row -- the caller owns both, in one transaction. Does not use
    ImagesRepository.delete_images() -- that method commits internally, which would
    break atomicity with the caller's abort() call (see this module's docstring)."""
    metrics = SimpleMetricsListener()
    repo = IngestionRepository(session)
    rows = await repo.list_abortable_images(batch_id)

    for image_id, filename, status in rows:
        src_dir = os.path.join(base_path, "rejected") if status == "rejected" else base_path
        src_path = os.path.join(src_dir, filename)
        try:
            move_without_overwrite(src_path, source_path)
            metrics.increment("moved_back")
        except Exception as e:
            print(f"Can't move {src_path} back to inbox: {e}")
            metrics.increment("error.move_failed")

    if rows:
        await _reverse_edges_into_survivors(session, {row[0] for row in rows}, metrics)

    rowcount = 0
    if rows:
        result = await session.execute(
            delete(Image).where(
                Image.ingestion_batch_id == batch_id,
                Image.status.in_(["pending", "rejected"]),
            )
        )
        rowcount = result.rowcount
    metrics.add("unregistered", rowcount)
    return metrics


ABORT_NOTE = "Aborted by user via ingest_abort.py"


async def abort_bulk(session, source_path: str, base_path: str, bulk_id: uuid.UUID | None):
    """Abort one bulk on one session: resolve it, take the global inbox lock (acquire_run_lock, shared with
    ingest_hash_dedup) and the bulk's lock, re-check it under the locks, refuse while a tracked job is attached to it,
    undo its own pending/rejected images and mark it aborted. Never touches another bulk's images; pair rows of other
    bulks' images that pointed at the deleted images go with them (FK cascade). Does not commit.
    Returns (bulk, metrics)."""
    bulks = IngestionBulkRepository(session)
    bulk = await bulks.resolve(bulk_id)
    # The global inbox lock first: a hash dedup start hashing the inbox while this moves files back would see the
    # rows this abort is about to delete and drop those files into duplicates/ with no image row anywhere.
    if not await acquire_run_lock(session):
        raise RuntimeError("Ingestion is busy: an ingest_hash_dedup run or another abort is in progress -- try again shortly.")
    if not await acquire_bulk_lock(session, bulk.id):
        raise RuntimeError(f"Ingestion bulk {bulk.id} is busy with another job (promote, merge, discovery, a join or another abort) -- try again shortly.")
    # The status read before the lock may be stale: a job holding the lock (promote) can have closed the bulk.
    await session.refresh(bulk)
    await bulks.resolve(bulk.id)
    # A tracked job (an Admin prep's embeddings/OCR children take no bulk lock) may still be working on the bulk.
    if await bulks.running_bulk_ids([bulk.id]):
        raise RuntimeError(f"Ingestion bulk {bulk.id} is busy: a job is running on it -- wait for it to finish.")

    metrics = await run(session, source_path, base_path, bulk.id)
    await bulks.add_stats(bulk.id, {"abort_note": ABORT_NOTE})
    await bulks.abort(bulk.id)
    return bulk, metrics


async def main(env: str | None, bulk_id: uuid.UUID | None = None) -> None:
    load_env(env)
    source_path = settings.get("PATH_INGESTION_SOURCE")
    if not source_path:
        raise RuntimeError("PATH_INGESTION_SOURCE is required but not set")
    base_path = settings.BASE_PATH

    async with AsyncSessionLocal() as session:
        bulk, metrics = await abort_bulk(session, source_path, base_path, bulk_id)
        await session.commit()

    print(f"Aborted ingestion bulk {bulk.id}:")
    metrics.print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                        help="The bulk to abort (default: the only open bulk)")
    args = parser.parse_args()
    asyncio.run(main(args.env, args.bulk_id))
