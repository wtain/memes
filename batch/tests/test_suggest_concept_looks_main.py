import time
import uuid
from contextlib import asynccontextmanager

import numpy as np
import pytest

import batch.suggest_concept_looks as module
from batch.registry import BatchRegistry


def test_registered_in_batch_registry_for_general_only(monkeypatch):
    monkeypatch.setenv("APP_ENV", "general")
    assert BatchRegistry().get("suggest_concept_looks") == {
        "module": "batch.suggest_concept_looks", "kind": "suggest_concept_looks"}
    for env in ("metal", "it"):  # the feature is off there, so the job is not offered
        monkeypatch.setenv("APP_ENV", env)
        assert BatchRegistry().get("suggest_concept_looks") is None


@pytest.mark.asyncio
async def test_progress_is_reported_while_neighbours_are_searched_and_while_grouping(monkeypatch):
    seen = []

    def slow_suggestions(x, on_step, on_neighbours, **params):
        for _ in range(2):
            on_neighbours(2)
            time.sleep(0.05)
        for _ in range(4):
            on_step()
        time.sleep(0.05)
        return []

    monkeypatch.setattr(module, "build_suggestions", slow_suggestions)
    monkeypatch.setattr(module, "report_progress", lambda label, unit, done, total: seen.append((label, done, total)))
    monkeypatch.setattr(module, "_PROGRESS_SECONDS", 0.01)
    assert await module._cluster(np.zeros((4, 2))) == []
    assert ("comparing images", 2, 4) in seen
    assert seen[-1] == ("grouping images", 4, 4)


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
