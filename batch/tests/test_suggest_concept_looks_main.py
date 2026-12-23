import pytest

import batch.suggest_concept_looks as module
from batch.registry import BatchRegistry


def test_registered_in_batch_registry():
    assert BatchRegistry().get("suggest_concept_looks") == {
        "module": "batch.suggest_concept_looks", "kind": "suggest_concept_looks"}


def test_the_job_refuses_an_environment_without_the_feature(monkeypatch):
    monkeypatch.setattr(module, "looks_settings", lambda: {"enabled": False})
    with pytest.raises(SystemExit, match="concepts.looks.enabled"):
        module.params_from_settings()


def test_general_has_the_feature_and_the_others_do_not():
    from config.settings import _build

    assert _build("general").get("CONCEPTS.LOOKS")["enabled"] is True
    assert _build("general").get("CONCEPTS.LOOKS")["cluster_distance"] == 0.12
    assert _build("general").get("CONCEPTS.LOOKS")["min_distinct"] == 5
    assert _build("metal").get("CONCEPTS.LOOKS")["enabled"] is False
    assert _build("it").get("CONCEPTS.LOOKS")["enabled"] is False
