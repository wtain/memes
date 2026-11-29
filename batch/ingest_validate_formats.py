"""
Ingestion Stage 1.5: validate/fix image format vs extension mismatches (and convert WebP
to JPEG) for a bulk's pending images, before embeddings/OCR run on them. See
docs/superpowers/specs/2026-08-11-ingestion-image-format-validation-design.md.

Runs after ingest_hash_dedup.py, before build_image_embeddings.py --status pending. Works on one
ingestion bulk (--bulk-id, default: the only open bulk) -- an additional stage of that bulk, not an
independent batch -- exactly like ingest_find_duplicates.py does for Tier A/B. It takes the bulk's
advisory lock, so it never runs while another job (hash dedup, duplicate discovery, abort) is
working on the same bulk.

Safe to re-run at any point: an already-fixed image is a no-op (its extension already
matches its real, non-webp format) on a later pass. Stats accumulate on the bulk across
invocations the same way Stage 1's do; the stage only ever moves forward (hash_dedup ->
format_validation), so a mid-review re-run does not rewind a later stage.
"""
import argparse
import asyncio
import uuid

from sqlalchemy import select

from batch.utils.bulk_lock import acquire_bulk_lock
from batch.utils.image_format_apply import apply_format_fix
from batch.utils.run_progress import report_progress
from config.settings import load_env, settings
from metrics.listener import SimpleMetricsListener
from repository.image_extras import ImageExtrasRepository
from repository.images import ImagesRepository
from repository.ingestion_bulks import IngestionBulkRepository
from Storage.db import AsyncSessionLocal
from Storage.models import Image

STAGE = "format_validation"


async def get_pending_batch_images(session, batch_id) -> list:
    """Returns [(image_id, filename), ...] for this bulk's still-pending images."""
    result = await session.execute(
        select(Image.id, Image.filename).where(
            Image.status == "pending", Image.ingestion_batch_id == batch_id,
        )
    )
    return result.all()


async def run(session, base_path: str, batch_id) -> SimpleMetricsListener:
    metrics = SimpleMetricsListener()
    images_repo = ImagesRepository(session)
    extras_repo = ImageExtrasRepository(session)

    pending = await get_pending_batch_images(session, batch_id)
    for done, (image_id, filename) in enumerate(pending, start=1):
        await apply_format_fix(images_repo, extras_repo, metrics, base_path, image_id, filename)
        report_progress("ingest_validate_formats", "files", done, len(pending))

    return metrics


async def validate_bulk(session, base_path: str, bulk_id: uuid.UUID | None) -> SimpleMetricsListener:
    """Stage 1.5 for one bulk on one session: resolve it, take its lock, fix the formats, add the stats to
    the bulk and move it to format_validation (forward only). Does not commit."""
    bulks = IngestionBulkRepository(session)
    bulk = await bulks.resolve(bulk_id)
    if not await acquire_bulk_lock(session, bulk.id):
        raise RuntimeError(f"Ingestion bulk {bulk.id} is busy with another job -- try again shortly.")
    # The status read before the lock may be stale: a job holding the lock (promote, abort) can have closed the
    # bulk meanwhile. Re-read under the lock.
    await session.refresh(bulk)
    await bulks.resolve(bulk.id)

    metrics = await run(session, base_path, bulk.id)
    await bulks.add_stats(bulk.id, metrics.counters_dict())
    await bulks.set_stage(bulk.id, STAGE)  # forward-only: a later stage stays
    return metrics


async def main(env: str | None, bulk_id: uuid.UUID | None = None) -> None:
    load_env(env)
    base_path = settings.BASE_PATH

    async with AsyncSessionLocal() as session:
        metrics = await validate_bulk(session, base_path, bulk_id)
        await session.commit()

    metrics.print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                        help="The bulk to validate (default: the only open bulk)")
    args = parser.parse_args()
    asyncio.run(main(args.env, args.bulk_id))
