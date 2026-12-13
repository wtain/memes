"""start_batch: best-effort start of a registered batch through AdminBatchService.trigger_run (used by ingest_promote
for ingest_post_promote). Session, repository and spawn are mocked."""
import logging
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from Backend.app.services import batch_trigger
from repository.batch_runs import BatchAlreadyRunningError

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def real_registry(monkeypatch):
    monkeypatch.chdir(REPO_ROOT)


@pytest.fixture
def repo(monkeypatch):
    session = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(batch_trigger, "AsyncSessionLocal", factory)
    repo = AsyncMock()
    monkeypatch.setattr(batch_trigger, "BatchRunRepository", MagicMock(return_value=repo))
    return repo


async def test_starts_the_named_batch(repo, monkeypatch):
    spawned = []

    async def fake_fire_and_forget(coro):
        spawned.append(coro.cr_frame.f_locals["args"])
        coro.close()
    monkeypatch.setattr("Backend.app.services.admin_batch_service.fire_and_forget", fake_fire_and_forget)
    run_id = uuid.uuid4()
    repo.create_run.return_value = run_id

    assert await batch_trigger.start_batch("ingest_post_promote") == str(run_id)

    repo.create_run.assert_awaited_once_with(kind="ingest_post_promote", trigger="manual")
    assert spawned[0][spawned[0].index("--script") + 1] == "ingest_post_promote"


async def test_busy_run_is_swallowed(repo, caplog):
    repo.create_run.side_effect = BatchAlreadyRunningError("ingest_post_promote")

    with caplog.at_level(logging.INFO, logger=batch_trigger.logger.name):
        assert await batch_trigger.start_batch("ingest_post_promote") is None

    assert [r.levelno for r in caplog.records if r.name == batch_trigger.logger.name] == [logging.INFO]


async def test_unexpected_failure_is_logged_by_type_only(monkeypatch, caplog):
    monkeypatch.setattr(batch_trigger, "AsyncSessionLocal", MagicMock(side_effect=RuntimeError("secret")))

    with caplog.at_level(logging.INFO, logger=batch_trigger.logger.name):
        assert await batch_trigger.start_batch("ingest_post_promote") is None

    assert "secret" not in caplog.text
    assert "RuntimeError" in caplog.text
