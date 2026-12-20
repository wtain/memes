"""Which enrichment steps ingest_auto_prep runs after build_ocr_lemmas: the configured names the batch registry knows
and whose script can work on pending images of a bulk (no DB, real registry file)."""
from unittest.mock import patch

import batch.ingest_auto_prep as module


def _configured(names):
    def fake_get(key, default=None):
        return names if key == "ingestion.enrichment_steps" else default

    return patch.object(module.settings, "get", side_effect=fake_get)


def test_default_plan_is_the_ocr_tagging_step():
    with patch.object(module.settings, "get", side_effect=lambda key, default=None: default), \
            patch.object(module, "tagging_configured", return_value=True):
        plan = module._enrichment_plan()

    assert [(name, kwargs) for name, _main, kwargs in plan] == [("build_tags_from_ocr", {"status": "pending"})]


def test_shipped_settings_configure_the_ingestion_block():
    ingestion = module.settings.get("ingestion")
    assert list(ingestion["enrichment_steps"]) == ["build_tags_from_ocr"]
    assert ingestion["post_promotion_auto"] is False
    assert list(ingestion["post_promotion_steps"]) == ["rebuild_duplicates", "detect_recut_crops", "description_pipeline"]


def test_plan_skips_unknown_steps_and_steps_without_pending_support(capsys):
    with _configured(["build_tags_from_ocr", "no_such_script", "build_statistics"]), \
            patch.object(module, "tagging_configured", return_value=True):
        plan = module._enrichment_plan()

    assert [(name, kwargs) for name, _main, kwargs in plan] == [("build_tags_from_ocr", {"status": "pending"})]
    out = capsys.readouterr().out
    assert "no_such_script" in out and "not in the batch registry" in out
    assert "build_statistics" in out and "no pending support" in out


def test_plan_with_no_steps_is_empty():
    with _configured([]):
        assert module._enrichment_plan() == []


def test_tagging_steps_are_skipped_where_there_is_no_tagging_vocabulary(capsys):
    """`it` has no tags/concepts files: build_tags_from_ocr would fail there with FileNotFoundError on every prep."""
    with _configured(["build_tags_from_ocr"]), patch.object(module, "tagging_configured", return_value=False):
        plan = module._enrichment_plan()

    assert plan == []
    assert "build_tags_from_ocr skipped (this environment has no tagging vocabulary)" in capsys.readouterr().out
