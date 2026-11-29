"""Per-bulk advisory lock for ingestion jobs that must not run twice on one bulk."""
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def acquire_bulk_lock(session: AsyncSession, bulk_id: uuid.UUID) -> bool:
    """Try to take the transaction-level advisory lock of one ingestion bulk.

    Returns False when another transaction holds it. The lock is released when the
    current transaction ends (commit or rollback).
    """
    result = await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext('ingestion_bulk:' || :id)::bigint)"),
        {"id": str(bulk_id)},
    )
    return bool(result.scalar_one())
