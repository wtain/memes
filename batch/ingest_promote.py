"""
Ingestion Stage 4 (final): promote pending images that have cleared both Tier A and Tier B
review to `active`. See docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md.

A pure status flip -- no file move, since Stage 1 already moved the file into BASE_PATH.
"Clear" means no remaining tmp_duplicates row (in either tier's distance band) where the
image is one side, the other side isn't already rejected, and that tier's reviewed_at is
still null -- i.e. exactly the same "still actionable" definition the review queues use
(Backend/app/repositories/ingestion_repository.py's get_tier_candidate_rows), so an image
never gets promoted out from under an unresolved review item.

Works on one ingestion bulk (--bulk-id, default: the only open bulk; see
docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md), and only once Tier B discovery has run on it
(stage tier_b_review, or promoted after an earlier partial promote; otherwise BulkResolutionError not_ready,
which fails the run with that message). A pair split across two bulks blocks the
image on either side until it is decided, whichever bulk the other member is in. The bulk itself is only
completed (ingestion_bulks.status -> completed, stage `promoted`) once every pending image in it has been
resolved one way or another (promoted or rejected -- a bulk whose images were all rejected completes too) --
running this script again later, after more images clear review, is safe and expected; it's a no-op once
there's nothing left to promote. The job takes the bulk's lock, and its tracked run is attached to the bulk.

Once active, an image needs no further ingestion-specific handling: the rest of the
pipeline (build_tags_from_ocr, build_ocr_lemmas, build_image_descriptions, ...) already
defaults to status="active" everywhere (see
docs/superpowers/specs/2026-07-25-image-visibility-status-design.md), so a newly-promoted
image is picked up automatically the next time those scripts run. extract_text_from_memes
is the one exception worth calling out -- it's *not* re-run here, because Tier B's OCR
pre-pass already ran it with --status pending before this image ever reached this stage.
"""
import argparse
import asyncio
import logging
import uuid

from sqlalchemy import func, select

from batch.clusterize import PROXIMITY_THRESHOLD as TIER_A_THRESHOLD
from batch.run_tracking import finish_existing_run, tracked_run
from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services.batch_trigger import start_batch
from Backend.app.services.ingestion_metrics import record_implicit_keeps
from batch.utils.bulk_lock import acquire_bulk_lock
from config.settings import load_env, settings
from repository.batch_runs import BatchRunRepository
from repository.ingestion_bulks import IngestionBulkRepository, ensure_promotable
from Storage.db import AsyncSessionLocal
from Storage.models import Image

logger = logging.getLogger(__name__)

POST_PROMOTE_BATCH = "ingest_post_promote"


async def get_promotable_ids(repo: IngestionRepository, batch_id, tier_b_threshold: float) -> list:
    blocked = await repo.get_blocked_pending_ids(batch_id, TIER_A_THRESHOLD, tier_b_threshold)
    pending_rows = await repo.list_pending_images(batch_id)
    return [image_id for image_id, _, _ in pending_rows if image_id not in blocked]


async def promote(session, batch_id, tier_b_threshold: float) -> list:
    repo = IngestionRepository(session)
    candidates = await get_promotable_ids(repo, batch_id, tier_b_threshold)
    # Only rows still pending are flipped (a review may have rejected one since the snapshot), so
    # everything downstream works from the ids actually promoted.
    promotable = await repo.promote_images(candidates)
    # A promoted image that was flagged as a duplicate candidate and never decided was left in the library (M2a).
    await record_implicit_keeps(session, batch_id, promotable)
    return promotable


async def maybe_complete_bulk(session, bulks: IngestionBulkRepository, bulk_id) -> int:
    """If no pending images remain in this bulk (including a bulk whose images were all rejected), move its
    stage to `promoted` and complete it. Returns the remaining pending count either way, so a caller running
    this after a partial promotion (some images still blocked) can report it."""
    remaining = (await session.execute(
        select(func.count()).select_from(Image)
        .where(Image.ingestion_batch_id == bulk_id, Image.status == "pending")
    )).scalar_one()
    if remaining == 0:
        await bulks.set_stage(bulk_id, "promoted")
        await bulks.complete(bulk_id)
    return remaining


async def promote_bulk(session, bulk_id: uuid.UUID | None, tier_b_threshold: float) -> tuple[list, int]:
    """Promote one bulk's cleared images and complete the bulk when nothing is pending any more. Works under the
    bulk's lock (so never while another job -- hash dedup, duplicate discovery, abort -- is working on it) and
    re-checks the bulk under the lock. Refuses (BulkResolutionError not_ready) unless Tier B discovery has run on
    the bulk (stage tier_b_review, or promoted after a partial promote): before it only the Tier A band has pairs,
    and every image without a Tier A pair would become active with no Tier B review. Returns (promoted ids,
    remaining pending count). Does not commit."""
    bulks = IngestionBulkRepository(session)
    bulk = await bulks.resolve(bulk_id)
    if not await acquire_bulk_lock(session, bulk.id):
        raise RuntimeError(f"Ingestion bulk {bulk.id} is busy with another job -- try again shortly.")
    # Status and stage read before the lock may be stale: a job holding the lock can have changed the bulk meanwhile.
    await session.refresh(bulk)
    await bulks.resolve(bulk.id)
    ensure_promotable(bulk)

    promoted = await promote(session, bulk.id, tier_b_threshold)
    remaining = await maybe_complete_bulk(session, bulks, bulk.id)
    return promoted, remaining


async def _attach_run(run_id: uuid.UUID, bulk_id: uuid.UUID | None) -> uuid.UUID:
    """Resolves the bulk and attaches this run to it in its own committed transaction, so the one-stage-job-per-bulk
    guard is visible to other jobs at once (a conflict raises BatchAlreadyRunningError and fails the run).
    Returns the resolved bulk id."""
    async with AsyncSessionLocal() as session:
        bulk = await IngestionBulkRepository(session).resolve(bulk_id)
        await BatchRunRepository(session).set_bulk(run_id, bulk.id)
        await session.commit()
        return bulk.id


async def _process(run_id: uuid.UUID, bulk_id: uuid.UUID | None) -> None:
    tier_b_threshold = settings.DUPLICATES.THRESHOLD
    resolved_id = await _attach_run(run_id, bulk_id)

    async with AsyncSessionLocal() as session:
        promoted, remaining = await promote_bulk(session, resolved_id, tier_b_threshold)
        await session.commit()

    print(f"Bulk {resolved_id}: promoted {len(promoted)} image(s); {remaining} still pending review.")

    # After the commit, and only when this promotion completed the bulk (not on a partial one).
    if remaining == 0 and settings.get("ingestion.post_promotion_auto"):
        await _start_post_promotion()


async def _start_post_promotion() -> None:
    """Best effort: a busy driver is not an error and a failure to start never fails the promote (type only logged)."""
    try:
        await start_batch(POST_PROMOTE_BATCH)
    except Exception as exc:
        logger.warning("ingest_promote: could not start %s (%s)", POST_PROMOTE_BATCH, type(exc).__name__)


async def main(trigger: str = "manual", run_id: uuid.UUID | None = None, bulk_id: uuid.UUID | None = None) -> None:
    if run_id is not None:
        async with finish_existing_run(run_id):
            await _process(run_id, bulk_id)
    else:
        async with tracked_run(kind="ingest_promote", trigger=trigger) as own_run_id:
            await _process(own_run_id, bulk_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                        help="The bulk to promote (default: the only open bulk)")
    args = parser.parse_args()
    load_env(args.env)
    asyncio.run(main(bulk_id=args.bulk_id))  # trigger defaults to "manual" -- unchanged direct-CLI behavior
