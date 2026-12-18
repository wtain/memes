"""Attaching a tracked run to its ingestion bulk, for the jobs that work on one bulk."""
import uuid

from repository.batch_runs import BatchRunRepository
from repository.ingestion_bulks import IngestionBulkRepository
from Storage.db import AsyncSessionLocal


async def attach_run(run_id: uuid.UUID, bulk_id: uuid.UUID | None) -> uuid.UUID:
    """Resolves the bulk and attaches this run to it in its own committed transaction, so the one-stage-job-per-bulk
    guard is visible to other jobs at once (a conflict raises BatchAlreadyRunningError and fails the run).
    Returns the resolved bulk id."""
    async with AsyncSessionLocal() as session:
        bulk = await IngestionBulkRepository(session).resolve(bulk_id)
        await BatchRunRepository(session).set_bulk(run_id, bulk.id)
        await session.commit()
        return bulk.id
