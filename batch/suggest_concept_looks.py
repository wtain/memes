"""Suggests concept looks (docs/superpowers/specs/2026-12-23-concept-looks-design.md, stage 1): groups of active images
that look alike by CLIP vector, for the owner to name. Changes only look_suggestions and look_suggestion_images: it
replaces the pending rows and keeps used and dismissed ones. It never touches concepts, looks or decisions, and skips a
group that an existing look already covers or that was dismissed before. Safe to re-run."""
import argparse
import asyncio
import os
import re
import uuid

import numpy as np

from batch.run_tracking import finish_existing_run, tracked_run
from batch.utils.look_clustering import build_suggestions
from batch.utils.run_progress import report_progress
from config.settings import load_env, settings
from metrics.listener import SimpleMetricsListener
from repository.batch_runs import BatchRunRepository
from repository.look_concepts import LookConceptsRepository, NewSuggestion
from Storage.db import AsyncSessionLocal

KIND = "suggest_concept_looks"
_PROGRESS_SECONDS = 5


async def _cluster(x: np.ndarray, **params):
    """Clustering in a thread, so the event loop stays free to write the progress."""
    compared, grouped = [0], [0]

    def neighbours(rows):
        compared[0] += rows

    def step():
        grouped[0] += 1

    task = asyncio.create_task(
        asyncio.to_thread(build_suggestions, x, on_step=step, on_neighbours=neighbours, **params))
    while not task.done():
        await asyncio.wait([task], timeout=_PROGRESS_SECONDS)
        if grouped[0]:
            report_progress("grouping images", "images", grouped[0], len(x))
        else:
            report_progress("comparing images", "images", compared[0], len(x))
    return task.result()


def _prefill(centre: np.ndarray, pictures, max_distance: float) -> str | None:
    best = min(((1.0 - float(centre @ (v / np.linalg.norm(v))), name) for name, v in pictures), default=None)
    if best is None or best[0] > max_distance:
        return None
    return re.sub(r"[-_\s]+", " ", os.path.splitext(best[1])[0]).strip() or None


async def run(session, *, cluster_distance: float, duplicate_distance: float, min_distinct: int,
              dismissed_distance: float, prefill_distance: float) -> SimpleMetricsListener:
    repo = LookConceptsRepository(session)
    image_ids, x = await repo.active_embeddings()
    found = await _cluster(x, max_distance=cluster_distance, dup_distance=duplicate_distance,
                           min_distinct=min_distinct)

    metrics = SimpleMetricsListener()
    metrics.add("images_considered", len(image_ids))
    metrics.add("groups_found", len(found))
    for name in ("suggestions_stored", "skipped_covered", "skipped_dismissed"):
        metrics.add(name, 0)

    looks = await repo.look_circles()
    dismissed = await repo.dismissed_centres()
    pictures = await repo.reference_pictures()
    items = []
    for group in found:
        if any(1.0 - float(group.centre @ centre) <= radius for centre, radius in looks):
            metrics.increment("skipped_covered")
        elif any(1.0 - float(group.centre @ centre) <= dismissed_distance for centre in dismissed):
            metrics.increment("skipped_dismissed")
        else:
            distances = np.clip(1.0 - x[group.rows] @ group.centre, 0.0, 2.0)
            items.append(NewSuggestion(
                image_ids=[image_ids[row] for row in group.rows], distances=[float(d) for d in distances],
                centre=group.centre, size=group.distinct, share=group.share,
                suggested_name=_prefill(group.centre, pictures, prefill_distance)))
            metrics.increment("suggestions_stored")
    await repo.replace_pending_suggestions(items)
    return metrics


def looks_settings() -> dict:
    return dict(settings.get("CONCEPTS.LOOKS") or {})


def params_from_settings() -> dict:
    looks = looks_settings()
    if not looks.get("enabled"):
        raise RuntimeError("concepts.looks.enabled is false for this environment")
    return {key: looks[key] for key in ("cluster_distance", "duplicate_distance", "min_distinct", "dismissed_distance",
                                        "prefill_distance")}


async def _execute(run_id: uuid.UUID, params: dict) -> SimpleMetricsListener:
    async with AsyncSessionLocal() as session:
        metrics = await run(session, **params)
        await BatchRunRepository(session).update_stats(run_id, **metrics.counters_dict())
        await session.commit()
    return metrics


async def main(trigger: str = "manual", run_id: uuid.UUID | None = None) -> None:
    if run_id is not None:
        async with finish_existing_run(run_id):  # checked inside, so a refusal closes the run the caller created
            metrics = await _execute(run_id, params_from_settings())
    else:
        params = params_from_settings()
        async with tracked_run(kind=KIND, trigger=trigger) as new_run_id:
            metrics = await _execute(new_run_id, params)
    print("Concept look suggestion results:")
    metrics.print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    args = parser.parse_args()
    load_env(args.env)
    asyncio.run(main())
