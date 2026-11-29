"""Advisory locks for ingestion jobs.

acquire_bulk_lock: per bulk, for jobs that must not run twice on one bulk (defined in repository/ingestion_bulks.py,
which the backend's merge uses too). acquire_run_lock: one global lock for the jobs that move files between the
inbox and BASE_PATH (ingest_hash_dedup, ingest_abort), so neither sees the other's half-done moves.
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from repository.ingestion_bulks import acquire_bulk_lock

__all__ = ["acquire_bulk_lock", "acquire_run_lock"]


async def acquire_run_lock(session: AsyncSession) -> bool:
    """Postgres advisory lock scoped to the current transaction, released automatically at commit/rollback.
    Serializes ingest_hash_dedup invocations against each other and against ingest_abort for this environment
    (each environment is a separate Postgres instance, so one fixed key needs no environment-scoping): without it
    two starts could race on PATH_INGESTION_SOURCE's filesystem state, and an abort moving files back into the
    inbox could have them hashed as duplicates of rows it is about to delete."""
    return (await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext('ingest_hash_dedup')::bigint)")
    )).scalar_one()
