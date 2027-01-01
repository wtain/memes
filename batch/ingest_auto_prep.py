"""
Ingestion prep driver: automates the ingestion pipeline's fully-automatable prep stages --
hash dedup through Tier A duplicate-finding -- so an operator no longer has to run 8 commands
by hand just to get newly-dropped inbox files into the Tier A review queue. Tier B
duplicate-finding and promotion stay manual; both depend on a human having finished the prior
tier's review, so auto-running them risks promoting images (or advancing the review queue) out
from under a reviewer. See
docs/superpowers/specs/2026-08-14-batch-scheduling-rollout-design.md.

The driver works on one ingestion bulk (docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md):
without a bulk id it starts a NEW bulk from the inbox (optionally the N oldest files, with a name) and
prepares it; with a bulk id it resumes that bulk from format validation on, without hash dedup (a resume never
claims more inbox files; adding files to a bulk is an explicit `ingest_hash_dedup --bulk-id` run). Every chained step is called with the bulk id, so the
`--status pending` jobs see exactly that bulk. The driver's own run is attached to the bulk as soon as it
is known (BatchRunRepository.set_bulk), which is what the one-stage-job-per-bulk guard keys on: a second
prep, promote or Tier B run on the same bulk fails instead of racing.

Self-tracked under kind="ingestion_auto_prep" -- a driver run that only tracks "did a tick run and did
it fail"; the real stats (files moved, embeddings created, candidates found) land on the bulk row
(ingestion_bulks.stats) and in each chained step's own run.

Enrichment lane: after build_ocr_lemmas, every name in settings ingestion.enrichment_steps (default
build_tags_from_ocr) that the batch registry knows and whose script accepts a pending status runs on the bulk,
so the images carry their OCR tags by the time they are reviewed. An enrichment step that is missing, cannot
work on pending images, or fails never fails the prep and never blocks Tier A.
"""
import argparse
import asyncio
import importlib
import inspect
import uuid

from batch import (
    build_image_embeddings, build_ocr_lemmas, build_ocr_text_embeddings, classify_text_heavy,
    extract_text_from_memes, ingest_find_duplicates, ingest_hash_dedup, ingest_validate_formats,
)
from batch.registry import BatchRegistry
from batch.run_tracking import finish_existing_run, tracked_run
from batch.utils.cli_args import positive_int
from batch.utils.run_progress import report_step
from batch.utils.tagging_config import tagging_configured
from config.settings import load_env, settings
from repository.batch_runs import BatchAlreadyRunningError, BatchRunRepository
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from repository.image_procesing_status import ImageProcessingStatusRepository
from Storage.db import AsyncSessionLocal

DEFAULT_ENRICHMENT_STEPS = ["build_tags_from_ocr"]
# Enrichment steps that read the environment's tagging vocabulary (tags/concepts YAML); `it` has none, so they would
# fail there with FileNotFoundError and leave a failed run behind.
_NEEDS_TAGGING_VOCABULARY = {"build_tags_from_ocr", "build_tags_from_descriptions", "build_tags_from_notes"}
# Resolution errors that mean "this bulk has nothing left to prepare" (closed, or none open), as opposed to
# an operator naming a bulk that does not exist or leaving the choice ambiguous.
_NOTHING_TO_DO = ("no_open_bulk", "not_open")


async def _attach_run(run_id: uuid.UUID, bulk_id: uuid.UUID) -> None:
    """Attaches this driver's run to the bulk (idempotent when it already carries it). A conflict with another
    stage-level job on the bulk raises BatchAlreadyRunningError and fails the run."""
    async with AsyncSessionLocal() as session:
        await BatchRunRepository(session).set_bulk(run_id, bulk_id)
        await session.commit()


async def _bulk_stage(bulk_id: uuid.UUID) -> str:
    """The stage of an open bulk; BulkResolutionError when it is unknown or closed."""
    async with AsyncSessionLocal() as session:
        return (await IngestionBulkRepository(session).resolve(bulk_id)).stage


class OcrIncompleteError(RuntimeError):
    """Pending images of the bulk still have no OCR text after the OCR step."""


async def _require_ocr_complete(bulk_id: uuid.UUID) -> None:
    """Stop the prep before Tier A when an image of the bulk has no OCR text yet (typically one the OCR skipped for lack of
    memory): the lemma, text-heavy and OCR-text duplicate steps would silently leave it out and it could be promoted
    unreviewed. Resuming the prep (--bulk-id) runs the OCR step again, which picks those images up."""
    async with AsyncSessionLocal() as session:
        missing = await ImageProcessingStatusRepository(session, extract_text_from_memes.PIPELINE).count_unprocessed(
            "pending", bulk_id)
    if missing:
        raise OcrIncompleteError(
            f"{missing} pending image(s) of the bulk have no OCR text after the OCR step (see skipped_out_of_memory and "
            f"the errors in the log of extract_text_from_memes): free memory and resume the prep with --bulk-id {bulk_id}")


async def _ocr_step(bulk_id: uuid.UUID) -> None:
    await extract_text_from_memes.main(path=settings.BASE_PATH, target_status="pending", bulk_id=bulk_id)
    await _require_ocr_complete(bulk_id)


def _pending_kwargs(step_main) -> dict | None:
    """The keyword arguments that make a script's main() work on pending images, or None when it cannot take
    a bulk-scoped pending status."""
    params = inspect.signature(step_main).parameters
    if "bulk_id" not in params:
        return None
    for status_param in ("status", "target_status"):
        if status_param in params:
            return {status_param: "pending"}
    return None


def _enrichment_plan() -> list[tuple[str, object, dict]]:
    """[(name, main, kwargs)] of the configured enrichment steps that can run on a bulk's pending images."""
    names = settings.get("ingestion.enrichment_steps", DEFAULT_ENRICHMENT_STEPS) or []
    registry = BatchRegistry()
    plan = []
    for name in names:
        entry = registry.get(name)
        if entry is None:
            print(f"ingest_auto_prep: enrichment step {name} skipped (not in the batch registry)")
            continue
        if name in _NEEDS_TAGGING_VOCABULARY and not tagging_configured():
            print(f"ingest_auto_prep: enrichment step {name} skipped (this environment has no tagging vocabulary)")
            continue
        step_main = importlib.import_module(entry["module"]).main
        kwargs = _pending_kwargs(step_main)
        if kwargs is None:
            print(f"ingest_auto_prep: enrichment step {name} skipped (no pending support: needs a status and a bulk_id)")
            continue
        plan.append((name, step_main, kwargs))
    return plan


async def _start_or_resume(bulk_id: uuid.UUID | None, limit: int | None, name: str | None,
                           run_id: uuid.UUID | None, step_count: int) -> uuid.UUID:
    """Step 1: returns the bulk id. A new bulk comes from hash dedup; a named one is resumed WITHOUT hash dedup:
    a resume never claims more inbox files (a bulk started with a limit whose prep failed later would otherwise
    absorb the rest of the inbox). Adding files to a bulk stays an explicit `ingest_hash_dedup --bulk-id` run."""
    if bulk_id is None:
        report_step(1, step_count, "ingest_hash_dedup")
        bulk_id = await ingest_hash_dedup.main(env=None, limit=limit, name=name)
        # A start that registered no images (empty inbox, only duplicates) leaves its bulk aborted; resolving it
        # raises not_open, which ends the tick quietly.
        await _bulk_stage(bulk_id)
        if run_id is not None:
            await _attach_run(run_id, bulk_id)
        return bulk_id

    if run_id is not None:
        await _attach_run(run_id, bulk_id)  # before any work: a guard conflict fails the run here
    stage = await _bulk_stage(bulk_id)  # an unknown or closed bulk raises here
    if limit is not None or name is not None:
        print("ingest_auto_prep: limit and name only apply to a new bulk; ignored on a resume")
    print(f"ingest_auto_prep: resuming bulk {bulk_id} (stage {stage}) at format validation, no new inbox files")
    return bulk_id


async def _run_prep_chain(bulk_id: uuid.UUID | None = None, limit: int | None = None, name: str | None = None,
                          run_id: uuid.UUID | None = None) -> None:
    enrichment = _enrichment_plan()
    step_count = 8 + len(enrichment)
    try:
        # Step 1 is the hash dedup; its errors propagate, unchanged. The reported count is derived: the
        # hash dedup plus the steps list (and the enrichment steps).
        bulk_id = await _start_or_resume(bulk_id, limit, name, run_id, step_count)
    except BulkResolutionError as e:
        if e.code not in _NOTHING_TO_DO:
            raise
        print(f"ingest_auto_prep: nothing to do this tick ({e})")
        return

    steps = [
        ("ingest_validate_formats", lambda: ingest_validate_formats.main(env=None, bulk_id=bulk_id), False),
        ("build_image_embeddings", lambda: build_image_embeddings.main(
            incremental=True, target_status="pending", bulk_id=bulk_id), False),
        ("extract_text_from_memes", lambda: _ocr_step(bulk_id), False),
        ("build_ocr_lemmas", lambda: build_ocr_lemmas.main(status="pending", bulk_id=bulk_id), False),
    ]
    steps += [(name, (lambda m=step_main, kw=kwargs: m(**kw, bulk_id=bulk_id)), True)
              for name, step_main, kwargs in enrichment]
    steps += [
        ("classify_text_heavy", lambda: classify_text_heavy.main(status="pending", bulk_id=bulk_id), False),
        ("build_ocr_text_embeddings", lambda: build_ocr_text_embeddings.main(status="pending", bulk_id=bulk_id), False),
        ("ingest_find_duplicates", lambda: ingest_find_duplicates.main(
            env=None, tier="tier_a", k=None, bulk_id=bulk_id), False),
    ]

    for index, (name, step, optional) in enumerate(steps, 2):
        report_step(index, step_count, name)
        # The steps share this one log file: a banner per step says which one a traceback or a silence belongs to.
        print(f"ingest_auto_prep: step {index}/{step_count} {name}", flush=True)
        try:
            await step()
        except BatchAlreadyRunningError as e:
            if optional:
                print(f"ingest_auto_prep: enrichment step {name} is already running, skipped ({e})")
                continue
            # A tracked child (build_ocr_lemmas, classify_text_heavy, build_ocr_text_embeddings) is
            # already running, e.g. admin-triggered by hand. Carrying on would run Tier A on pending
            # images that still lack lemma/OCR-text coverage, so end the tick; the next trigger resumes.
            print(f"ingest_auto_prep: {name} is already running elsewhere, stopping this tick ({e})")
            return
        except BulkResolutionError as e:
            if e.code not in _NOTHING_TO_DO:
                raise
            print(f"ingest_auto_prep: nothing to do this tick, stopping at {name} ({e})")
            return
        except Exception as e:
            if not optional:
                print(f"ingest_auto_prep: step {name} failed ({type(e).__name__}: {e})", flush=True)
                raise
            # Never fail the prep or block Tier A over an enrichment step; the step's own run carries the detail.
            print(f"ingest_auto_prep: enrichment step {name} failed, continuing ({type(e).__name__}: {e})")


async def main(
    trigger: str = "manual", run_id: uuid.UUID | None = None, bulk_id: uuid.UUID | None = None,
    limit: int | None = None, name: str | None = None,
) -> None:
    if run_id is not None:
        async with finish_existing_run(run_id):
            await _run_prep_chain(bulk_id=bulk_id, limit=limit, name=name, run_id=run_id)
    else:
        async with tracked_run(kind="ingestion_auto_prep", trigger=trigger) as own_run_id:
            await _run_prep_chain(bulk_id=bulk_id, limit=limit, name=name, run_id=own_run_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--bulk-id", type=uuid.UUID, default=None,
                        help="resume this bulk (default: start a new bulk from the inbox)")
    parser.add_argument("--limit", type=positive_int, default=None,
                        help="a new bulk claims only the N oldest inbox files")
    parser.add_argument("--name", default=None, help="name of a new bulk")
    args = parser.parse_args()
    load_env(args.env)
    asyncio.run(main(bulk_id=args.bulk_id, limit=args.limit, name=args.name))  # trigger defaults to "manual"
