"""
Post-promotion driver: runs the jobs that follow a promotion (by default rebuild_duplicates, detect_recut_crops and
description_pipeline) on the active corpus, with one admin-triggerable job. Manual-trigger only unless
ingestion.post_promotion_auto is on, in which case ingest_promote starts it once after it completed a bulk. Not
scheduled. See docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md ("Post-promotion").

The steps are the registry names in settings ingestion.post_promotion_steps, read at run time. Each is called in
process with run_id=None, so it self-tracks under its own kind; a busy child is skipped_busy, a failed or unknown step
is recorded and never stops the rest, and the driver fails at the end when any step failed. A step may not name an
ingestion stage job (any ingest_* script: this driver, ingest_promote, ...). The driver has no bulk. Its run stats carry
the per-step summary.
"""
import argparse
import asyncio
import importlib
import uuid

from batch.description_pipeline import FAILED, Step, run_steps
from batch.registry import BatchRegistry
from batch.run_tracking import finish_existing_run, record_stats, tracked_run
from batch.run_wrapper import main_kwargs
from config.settings import load_env, settings

FORBIDDEN_PREFIX = "ingest_"


def _step(name: str) -> Step:
    async def run(trigger: str) -> None:
        if name.startswith(FORBIDDEN_PREFIX):
            raise RuntimeError(f"{name} is an ingestion stage job and cannot be a post-promotion step")
        entry = BatchRegistry().get(name)
        if entry is None:
            raise RuntimeError(f"{name} is not in the batch registry")
        step_main = importlib.import_module(entry["module"]).main
        await step_main(**main_kwargs(step_main, trigger=trigger))

    return Step(name, run)


async def run_configured_steps(trigger: str) -> dict[str, dict]:
    names = settings.get("ingestion.post_promotion_steps") or []
    return await run_steps([_step(name) for name in names], trigger)


async def _run(run_id: uuid.UUID, trigger: str) -> None:
    results = await run_configured_steps(trigger)
    await record_stats(run_id, {"steps": results})
    failed = [name for name, result in results.items() if result["status"] == FAILED]
    if failed:
        raise RuntimeError(f"ingest_post_promote: steps failed: {', '.join(failed)}")


async def main(trigger: str = "manual", run_id: uuid.UUID | None = None) -> None:
    if run_id is not None:
        async with finish_existing_run(run_id):
            await _run(run_id, trigger)
    else:
        async with tracked_run(kind="ingest_post_promote", trigger=trigger) as new_run_id:
            await _run(new_run_id, trigger)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    args = parser.parse_args()
    load_env(args.env)
    asyncio.run(main())
