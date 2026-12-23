import uuid
from contextlib import asynccontextmanager

import pytest

import batch.suggest_concept_looks as module
from batch.registry import BatchRegistry


def test_registered_in_batch_registry():
    assert BatchRegistry().get("suggest_concept_looks") == {
        "module": "batch.suggest_concept_looks", "kind": "suggest_concept_looks"}


def test_the_job_refuses_an_environment_without_the_feature(monkeypatch):
    monkeypatch.setattr(module, "looks_settings", lambda: {"enabled": False})
    with pytest.raises(RuntimeError, match="concepts.looks.enabled"):
        module.params_from_settings()


@pytest.mark.asyncio
async def test_a_run_started_from_the_admin_page_is_closed_when_the_feature_is_off(monkeypatch):
    closed = []

    @asynccontextmanager
    async def finishing(run_id):
        try:
            yield
        except Exception as error:  # what finish_existing_run records as a failed run
            closed.append(str(error))
            raise

    monkeypatch.setattr(module, "looks_settings", lambda: {"enabled": False})
    monkeypatch.setattr(module, "finish_existing_run", finishing)
    with pytest.raises(RuntimeError):
        await module.main(run_id=uuid.uuid4())
    assert closed == ["concepts.looks.enabled is false for this environment"]


def test_general_has_the_feature_and_the_others_do_not():
    from config.settings import _build

    assert _build("general").get("CONCEPTS.LOOKS")["enabled"] is True
    assert _build("general").get("CONCEPTS.LOOKS")["cluster_distance"] == 0.12
    assert _build("general").get("CONCEPTS.LOOKS")["min_distinct"] == 5
    assert _build("metal").get("CONCEPTS.LOOKS")["enabled"] is False
    assert _build("it").get("CONCEPTS.LOOKS")["enabled"] is False
