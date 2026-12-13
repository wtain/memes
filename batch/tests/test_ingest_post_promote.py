"""
Unit tests for batch/ingest_post_promote.py (the post-promotion driver) and for the auto trigger in
batch/ingest_promote.py. Children are mocked; no real batch job and no database run.
See docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md ("Post-promotion").
"""
import importlib
import logging
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import batch.ingest_post_promote as module
import batch.ingest_promote as promote_module
from batch.description_pipeline import FAILED, OK, SKIPPED_BUSY
from batch.registry import BatchRegistry
from repository.batch_runs import BatchAlreadyRunningError


def _ctx(value):
    class _Ctx:
        async def __aenter__(self_inner):
            return value

        async def __aexit__(self_inner, *exc_info):
            return False

    return _Ctx()


def _setup(monkeypatch, names, mains):
    """Configures the step names and maps each registry name to an async main (or None = not registered)."""
    monkeypatch.setattr(module.settings, "get", lambda key, default=None: names if key == "ingestion.post_promotion_steps" else default)

    class _Registry:
        def get(self, name):
            return {"module": f"fake.{name}", "kind": name} if name in mains else None

    monkeypatch.setattr(module, "BatchRegistry", _Registry)
    monkeypatch.setattr(module.importlib, "import_module", lambda path: MagicMock(main=mains[path.split(".", 1)[1]]))


class TestSteps:
    @pytest.mark.asyncio
    async def test_runs_configured_steps_in_order(self, monkeypatch):
        calls = []

        def make(name):
            async def main(trigger="manual", run_id=None):
                calls.append((name, trigger, run_id))
            return main

        _setup(monkeypatch, ["a", "b"], {"a": make("a"), "b": make("b")})

        results = await module.run_configured_steps("scheduled")

        assert calls == [("a", "scheduled", None), ("b", "scheduled", None)]
        assert results == {"a": {"status": OK}, "b": {"status": OK}}

    @pytest.mark.asyncio
    async def test_busy_child_is_skipped_not_failed(self, monkeypatch):
        busy = AsyncMock(side_effect=BatchAlreadyRunningError("a"))
        after = AsyncMock()
        _setup(monkeypatch, ["a", "b"], {"a": busy, "b": after})

        results = await module.run_configured_steps("manual")

        assert results["a"] == {"status": SKIPPED_BUSY}
        assert results["b"] == {"status": OK}
        after.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failed_step_fails_driver_after_running_the_rest(self, monkeypatch):
        bad = AsyncMock(side_effect=RuntimeError("boom"))
        after = AsyncMock()
        _setup(monkeypatch, ["a", "b"], {"a": bad, "b": after})
        record = AsyncMock()

        with patch.object(module, "tracked_run", return_value=_ctx("run-1")), \
             patch.object(module, "record_stats", record):
            with pytest.raises(RuntimeError, match="a"):
                await module.main(trigger="manual")

        after.assert_awaited_once()
        steps = record.await_args.args[1]["steps"]
        assert steps["a"] == {"status": FAILED, "error": "boom"}
        assert steps["b"] == {"status": OK}

    @pytest.mark.asyncio
    async def test_unknown_or_forbidden_step_is_a_failed_step_not_a_crash(self, monkeypatch):
        good = AsyncMock()
        forbidden = AsyncMock()
        _setup(monkeypatch, ["nope", "ingest_post_promote", "ingest_promote", "ingest_text_filter", "good"],
               {"good": good, "ingest_post_promote": forbidden, "ingest_promote": forbidden,
                "ingest_text_filter": forbidden})

        results = await module.run_configured_steps("manual")

        for name in ("nope", "ingest_post_promote", "ingest_promote", "ingest_text_filter"):
            assert results[name]["status"] == FAILED
            assert results[name]["error"]
        assert "not in the batch registry" in results["nope"]["error"]
        assert results["good"] == {"status": OK}
        good.assert_awaited_once()
        forbidden.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_main_without_trigger_or_run_id_parameters_still_works(self, monkeypatch):
        calls = []

        async def bare_main():
            calls.append("ran")

        _setup(monkeypatch, ["a"], {"a": bare_main})

        results = await module.run_configured_steps("manual")

        assert calls == ["ran"]
        assert results == {"a": {"status": OK}}


class TestMain:
    @pytest.mark.asyncio
    async def test_finish_existing_run_path(self, monkeypatch):
        _setup(monkeypatch, ["a"], {"a": AsyncMock()})
        record = AsyncMock()

        with patch.object(module, "finish_existing_run", return_value=_ctx(None)) as finish, \
             patch.object(module, "record_stats", record):
            await module.main(trigger="manual", run_id="run-9")

        finish.assert_called_once_with("run-9")
        record.assert_awaited_once_with("run-9", {"steps": {"a": {"status": OK}}})


class TestAutoTrigger:
    """_process of ingest_promote: the post-promotion driver starts once, after the commit, when a bulk completed."""

    def _arrange(self, monkeypatch, *, auto, remaining, start=None):
        order = []
        session = MagicMock()
        session.commit = AsyncMock(side_effect=lambda: order.append("commit"))
        monkeypatch.setattr(promote_module, "AsyncSessionLocal", lambda: _ctx(session))
        monkeypatch.setattr(promote_module, "_attach_run", AsyncMock(return_value=uuid.uuid4()))
        monkeypatch.setattr(promote_module, "promote_bulk", AsyncMock(return_value=([], remaining)))
        monkeypatch.setattr(promote_module.settings, "get",
                            lambda key, default=None: auto if key == "ingestion.post_promotion_auto" else default)
        start = start or AsyncMock(side_effect=lambda name: order.append(("start", name)))
        monkeypatch.setattr(promote_module, "start_batch", start)
        return start, order

    @pytest.mark.asyncio
    async def test_auto_flag_off_does_not_trigger(self, monkeypatch):
        start, _ = self._arrange(monkeypatch, auto=False, remaining=0)

        await promote_module._process(uuid.uuid4(), None)

        start.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_auto_flag_on_triggers_once_on_completion(self, monkeypatch):
        start, order = self._arrange(monkeypatch, auto=True, remaining=0)

        await promote_module._process(uuid.uuid4(), None)

        start.assert_awaited_once_with("ingest_post_promote")
        assert order == ["commit", ("start", "ingest_post_promote")]

    @pytest.mark.asyncio
    async def test_auto_flag_on_partial_promote_does_not_trigger(self, monkeypatch):
        start, _ = self._arrange(monkeypatch, auto=True, remaining=3)

        await promote_module._process(uuid.uuid4(), None)

        start.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_trigger_failure_does_not_fail_promote(self, monkeypatch, caplog):
        start = AsyncMock(side_effect=RuntimeError("secret detail"))
        self._arrange(monkeypatch, auto=True, remaining=0, start=start)

        with caplog.at_level(logging.INFO):
            await promote_module._process(uuid.uuid4(), None)  # must not raise

        start.assert_awaited_once()
        assert "secret detail" not in caplog.text
        assert "RuntimeError" in caplog.text


def test_registered_in_batch_registry():
    assert BatchRegistry().get("ingest_post_promote") == {
        "module": "batch.ingest_post_promote", "kind": "ingest_post_promote"}
    assert importlib.import_module("batch.ingest_post_promote").main
