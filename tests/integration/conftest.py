"""
Integration test fixtures — require a real PostgreSQL instance with pgvector.

Set DATABASE_URL to a test database before running:
    pytest tests/integration/ --co  # confirm collection
    pytest tests/integration/       # run (needs live DB)

The CI workflow (.github/workflows/integration-tests.yml) spins up
pgvector/pgvector:pg16 as a service and sets DATABASE_URL automatically.
"""
import os
import sys
from pathlib import Path

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

# Ensure repo root is on the path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

os.environ.setdefault("BASE_PATH", "/tmp/test_images")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test",
)

import Storage.db  # noqa: E402,F401 — env must be set first; import triggers Storage/config.py's DATABASE_URL validation
from Storage.models import Base  # noqa: E402


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db_engine():
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def db_session(db_engine):
    """Yields a session wrapped in an outer transaction that is always rolled
    back after each test, isolating tests from each other -- same guarantee
    as before. Bound via join_transaction_mode="create_savepoint" (SQLAlchemy
    2.0+) so that code under test which calls session.commit() (e.g.
    repository classes that manage their own commit timing, like
    OCRLemmasSaver/OCRLemmasRepository.delete_all()) only commits an inner
    SAVEPOINT -- invisible to the test, which keeps using this same session
    normally before and after -- rather than ending the outer transaction the
    way the previous plain session.begin() wrapping did."""
    async with db_engine.connect() as conn:
        await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await conn.rollback()


async def make_bulk(session, stage="hash_dedup", status="open", id=None):
    """Insert an ingestion_bulks row and return its id.

    images.ingestion_batch_id references ingestion_bulks.id, so a test that sets it needs a bulk. Pass the
    run id of a batch_runs row as `id` to give a run and its bulk the same uuid (the migration's backfill does).
    """
    import uuid as _uuid

    from Storage.models import IngestionBulk

    bulk_id = id or _uuid.uuid4()
    session.add(IngestionBulk(id=bulk_id, stage=stage, status=status))
    await session.flush()
    return bulk_id


async def make_run_bulk(session, **create_run_kwargs):
    """Create a batch run (BatchRunRepository.create_run) plus an ingestion bulk with the same id; return the id."""
    from repository.batch_runs import BatchRunRepository

    run_id = await BatchRunRepository(session).create_run(**create_run_kwargs)
    await make_bulk(session, stage=create_run_kwargs.get("stage") or "hash_dedup", id=run_id)
    return run_id
