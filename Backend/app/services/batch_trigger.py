"""Best-effort start of a registered batch from code (not from a click): the same path as an admin trigger from
/admin/batches (AdminBatchService.trigger_run: create the run row, commit it, spawn the wrapper), in its own session.
Used by ingest_promote to start ingest_post_promote after it completed a bulk (docs/superpowers/specs/
2026-11-29-ingestion-bulks-design.md, "Post-promotion"); comics_pipeline_trigger.py is the older, comics-specific twin.

The caller must have committed its own work first. A batch that is already running is not an error, and any other
failure is logged by exception type only; this never raises. It also yields to the event loop once, so the spawn
task has started the subprocess even when the caller is a batch process that exits right after."""
import asyncio
import logging

from fastapi import HTTPException

from Backend.app.services.admin_batch_service import AdminBatchService
from repository.batch_runs import BatchAlreadyRunningError, BatchRunRepository
from Storage.db import AsyncSessionLocal

logger = logging.getLogger(__name__)


async def start_batch(batch_name: str) -> str | None:
    """The new run id, or None when nothing was started."""
    try:
        async with AsyncSessionLocal() as session:
            result = await AdminBatchService(BatchRunRepository(session), session).trigger_run(batch_name)
        await asyncio.sleep(0)  # let the fire-and-forget spawn task run its Popen
        return result["run_id"]
    except HTTPException as error:
        if isinstance(error.__cause__, BatchAlreadyRunningError):
            logger.info("batch trigger: %s is already running", batch_name)
            return None
        logger.warning("batch trigger: could not start %s (HTTP %s)", batch_name, error.status_code)
        return None
    except Exception as exc:
        logger.warning("batch trigger: could not start %s (%s)", batch_name, type(exc).__name__)
        return None
