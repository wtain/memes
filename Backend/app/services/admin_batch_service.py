import logging
import os
import sys
import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.types.generated import batchprogress
from Backend.app.batch_subprocess import build_log_path, fire_and_forget, spawn_and_track
from Storage.db import AsyncSessionLocal
from Backend.app.services.ingestion_service import bulk_http_error
from repository.batch_runs import BatchAlreadyRunningError, BatchRunRepository
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository, ensure_promotable
from batch.registry import BatchRegistry

_logger = logging.getLogger(__name__)

_PROGRESS_DEFAULTS = {"label": None, "unit": None, "done": None, "total": None,
                      "rate_per_min": None, "step": None}


def _normalise_progress(raw) -> dict | None:
    """Fills keys a reporter omitted (e.g. no `step`) and validates against the generated model.
    A malformed stored value becomes None so one bad row can never 500 the runs list; only the
    exception class is logged (no values)."""
    if raw is None:
        return None
    try:
        value = {**_PROGRESS_DEFAULTS, **raw}
        batchprogress.Schema.model_validate(value)
        return value
    except Exception as exc:
        _logger.warning("ignoring malformed batch progress: %s", type(exc).__name__)
        return None


# Drivers run their steps in their own process, each step self-tracked under its own kind. When the driver's process
# dies, those rows would stay `started` for good and make the next run of the step skip as busy, so they are failed
# with the driver. Keep in sync with the STEPS of batch/<driver>.py.
DRIVER_CHILD_KINDS = {
    "description_pipeline": [
        "build_tags_from_ocr", "build_description_note_lemmas", "build_description_note_embeddings",
        "build_tags_from_notes", "build_image_descriptions", "build_image_description_embeddings",
        "build_description_lemmas", "build_tags_from_descriptions", "build_meme_profiles",
        "build_meme_profile_embeddings",
    ],
    "comics_pipeline": [
        "extract_text_from_memes", "build_image_embeddings", "build_ocr_lemmas", "build_tags_from_ocr",
        "classify_text_heavy", "build_ocr_text_embeddings",
    ],
    "recut_pipeline": ["create_recut_cuts", "build_image_embeddings", "refresh_recut_cuts"],
}
# The post-promotion driver's steps come from settings (ingestion.post_promotion_steps); this is the default list's
# kinds: rebuild_duplicates (which chains clusterize), detect_recut_crops and description_pipeline, whose own
# children run in the same process and so die with it.
DRIVER_CHILD_KINDS["ingest_post_promote"] = [
    "rebuild_duplicates", "clusterize", "detect_recut_crops", "description_pipeline",
    *DRIVER_CHILD_KINDS["description_pipeline"],
]

# The only scripts that take trigger parameters (POST /api/admin/batches/{name}/run body), and which ones.
# batch/run_wrapper.py forwards them to the module's main() only where its signature has the keyword.
BULK_PARAMS: dict[str, set[str]] = {
    "ingest_auto_prep": {"bulk_id", "limit", "name"},
    "ingest_find_duplicates_tier_b": {"bulk_id"},
    "ingest_text_filter": {"bulk_id"},
    "ingest_promote": {"bulk_id"},
}

_STATUS_MAP = {"started": "running", "completed": "completed", "failed": "failed"}
_STORED_STATUS = {api: stored for stored, api in _STATUS_MAP.items()}


def _already_running_detail(batch_name: str, error: BatchAlreadyRunningError, bulk_id) -> str:
    """The 409 wording by the guard that refused: the per-bulk index (any stage-level ingestion job on this bulk) or
    the per-kind index (this job runs one at a time, possibly on another bulk)."""
    if error.reason == "bulk":
        return "another ingestion job is already running for this bulk"
    if bulk_id is not None and error.reason == "kind":
        return f"{batch_name} is already running (on another bulk; it runs one at a time)"
    return f"{batch_name} is already running"


async def fail_run_if_still_started(run_id: uuid.UUID, reason: str) -> None:
    """Marks the run failed when its child never did (spawn error, argparse/import error,
    hard kill). Transitions only from `started`, so a run the child already finished
    (completed/failed/aborted) is never overwritten. Own session: the request's is gone."""
    async with AsyncSessionLocal() as session:
        repo = BatchRunRepository(session)
        run = await repo.get_run(run_id, with_progress=False)  # works before the progress migration
        if run is None or run.status != "started":
            return
        await repo.fail(run_id, error=f"orphaned: {reason}")
        children = DRIVER_CHILD_KINDS.get(run.kind)
        if children:
            await repo.fail_started_of_kinds(children, since=run.created_at, error=f"orphaned: {reason} (driver {run.kind})")
        await session.commit()


class AdminBatchService:
    def __init__(
        self, repo: BatchRunRepository, session: AsyncSession, registry: BatchRegistry | None = None,
        bulks: IngestionBulkRepository | None = None,
    ):
        self.repo = repo
        # Accepted directly (not read off repo._session) so trigger_run's explicit
        # early commit -- see below -- doesn't reach into the repository's internals.
        # The router constructs both from the same Depends(get_async_db) session, so
        # this doesn't complicate the dependency-injection wiring at all.
        self.session = session
        self.registry = registry or BatchRegistry()
        self.bulks = bulks if bulks is not None else IngestionBulkRepository(session)

    async def _check_params(self, batch_name: str, params: dict) -> dict:
        """Validates and normalises the trigger parameters: only the scripts of BULK_PARAMS take them, `limit`
        is positive, `name` is trimmed (blank is none) and `bulk_id` names an open bulk. None values are dropped."""
        params = {k: v for k, v in params.items() if v is not None}
        extra = set(params) - BULK_PARAMS.get(batch_name, set())
        if extra:
            raise HTTPException(
                status_code=422, detail=f"{batch_name} does not take parameter(s): {', '.join(sorted(extra))}")
        if "limit" in params and params["limit"] < 1:
            raise HTTPException(status_code=422, detail="limit must be a positive integer")
        if "name" in params:
            params["name"] = params["name"].strip()
            if len(params["name"]) > 80:
                raise HTTPException(status_code=422, detail="name is at most 80 characters")
            if not params["name"]:
                del params["name"]
        if "bulk_id" in params:
            try:
                bulk = await self.bulks.resolve(params["bulk_id"])
                if batch_name == "ingest_promote":
                    # The job re-checks under the bulk's lock; this only answers a too-early click at once (409).
                    ensure_promotable(bulk)
            except BulkResolutionError as e:
                raise bulk_http_error(e) from e
        return params

    async def trigger_run(self, batch_name: str, params: dict | None = None) -> dict:
        entry = self.registry.get(batch_name)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Unknown batch: {batch_name}")
        params = await self._check_params(batch_name, params or {})
        bulk_id = params.get("bulk_id")

        try:
            if bulk_id is not None:
                # With the bulk on the row, the per-bulk index refuses a second stage-level job on it.
                run_id = await self.repo.create_run(kind=entry["kind"], trigger="manual", bulk_id=bulk_id)
            else:
                run_id = await self.repo.create_run(kind=entry["kind"], trigger="manual")
        except BatchAlreadyRunningError as e:
            raise HTTPException(status_code=409, detail=_already_running_detail(batch_name, e, bulk_id)) from e

        # Deliberate exception to the usual get_async_db convention: the spawned
        # subprocess is a separate OS process with its own DB connection and must
        # see this row the instant it starts, not whenever the request handler
        # eventually returns and get_async_db's post-handler commit fires.
        await self.session.commit()

        app_env = os.environ.get("APP_ENV", "general")
        log_path = build_log_path(app_env, batch_name)
        args = [sys.executable, "-m", "batch.run_wrapper",
                "--script", batch_name, "--env", app_env, "--trigger", "manual",
                "--run-id", str(run_id)]
        # One `--flag=value` argument each: a value starting with a dash (a name like "-x") would otherwise be read
        # as an option by run_wrapper's argparse, which then fails before the run is tracked.
        for flag, key in (("--bulk-id", "bulk_id"), ("--limit", "limit"), ("--name", "name")):
            if key in params:
                args.append(f"{flag}={params[key]}")

        async def _on_abnormal_exit(reason: str) -> None:
            await fail_run_if_still_started(run_id, reason)

        await fire_and_forget(
            spawn_and_track(args, log_path, label=batch_name, on_abnormal_exit=_on_abnormal_exit)
        )

        return {"run_id": str(run_id), "status": "running"}

    async def get_run(self, run_id: uuid.UUID) -> dict:
        run = await self.repo.get_run(run_id)
        if run is None or run.kind not in self._admin_kinds():
            raise HTTPException(status_code=404, detail="Run not found")
        return self._to_response(run)

    async def list_runs(self, limit: int, offset: int, status: str | None = None, name: str | None = None) -> dict:
        """`status` is the API value (running|completed|failed|aborted); `name` a case-insensitive part of the batch
        name. Filtering happens in the query so the page and `total` describe the filtered list."""
        kinds = self._admin_kinds(name)
        if name and not kinds:
            return {"items": [], "total": 0}
        stored = _STORED_STATUS.get(status, status)
        items, total = await self.repo.list_runs(kinds=kinds, limit=limit, offset=offset, status=stored)
        return {"items": [self._to_response(run) for run in items], "total": total}

    async def list_batch_names(self) -> dict:
        return {"names": self.registry.all_names()}

    def _admin_kinds(self, name_part: str | None = None) -> list[str]:
        """Every registered batch's kind, in one place -- the registry (fresh-read on
        every call, see BatchRegistry) is the single source of truth for which batches
        are admin-triggerable, so this needs no separate hardcoded list to stay in sync."""
        needle = name_part.strip().lower() if name_part else ""
        return [self.registry.get(name)["kind"] for name in self.registry.all_names() if needle in name.lower()]

    def _to_response(self, run) -> dict:
        return {
            "run_id": str(run.run_id),
            "batch_name": self.registry.name_for_kind(run.kind),
            "trigger": run.trigger,
            "status": _STATUS_MAP.get(run.status, run.status),
            "created_at": run.created_at,
            "completed_at": run.completed_at,
            "error": run.error,
            "progress": _normalise_progress(run.progress),
            "stats": run.stats or None,
        }
