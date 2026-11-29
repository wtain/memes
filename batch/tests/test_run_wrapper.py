"""
Unit tests for batch/run_wrapper.py's argument resolution and dispatch. Mocks
importlib.import_module and BatchRegistry -- no real batch script or DB involved.
"""
import logging
import sys
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import batch.run_wrapper as run_wrapper

# Captured at import time, before the autouse fixture below replaces the module attribute.
_REAL_REFRESH = run_wrapper._refresh_statistics_best_effort


@pytest.fixture(autouse=True)
def refresh_hook_mock():
    """Every test in this file runs the real main(); without this, the post-batch hook would
    try to reach a real database after each fake script."""
    with patch("batch.run_wrapper._refresh_statistics_best_effort", new=AsyncMock()) as mock:
        yield mock


class TestRunWrapperMain:
    @pytest.mark.asyncio
    async def test_resolves_registry_entry_and_calls_module_main_no_run_id(self):
        fake_module = MagicMock()
        fake_module.main = AsyncMock()
        fake_registry = MagicMock()
        fake_registry.all_names.return_value = ["trends_batch"]
        fake_registry.get.return_value = {"module": "batch.trends_batch", "kind": "trends"}

        argv = ["--script", "trends_batch", "--env", "metal", "--trigger", "scheduled"]
        with patch("batch.run_wrapper.BatchRegistry", return_value=fake_registry), \
             patch("batch.run_wrapper.load_env") as mock_load_env, \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module) as mock_import, \
             patch.object(sys, "argv", ["run_wrapper.py"] + argv):
            await run_wrapper.main()

        mock_load_env.assert_called_once_with("metal")
        mock_import.assert_called_once_with("batch.trends_batch")
        fake_module.main.assert_awaited_once_with(trigger="scheduled", run_id=None)

    @pytest.mark.asyncio
    async def test_passes_through_run_id_when_given(self):
        fake_module = MagicMock()
        fake_module.main = AsyncMock()
        fake_registry = MagicMock()
        fake_registry.all_names.return_value = ["move_flagged"]
        fake_registry.get.return_value = {"module": "batch.move_flagged", "kind": "move_flagged"}
        run_id = uuid.uuid4()

        argv = ["--script", "move_flagged", "--env", "general", "--trigger", "manual",
                "--run-id", str(run_id)]
        with patch("batch.run_wrapper.BatchRegistry", return_value=fake_registry), \
             patch("batch.run_wrapper.load_env"), \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module), \
             patch.object(sys, "argv", ["run_wrapper.py"] + argv):
            await run_wrapper.main()

        fake_module.main.assert_awaited_once_with(trigger="manual", run_id=run_id)

    @pytest.mark.asyncio
    async def test_unknown_script_name_is_rejected_by_argparse(self):
        fake_registry = MagicMock()
        fake_registry.all_names.return_value = ["trends_batch"]

        argv = ["--script", "not_a_real_script", "--env", "metal", "--trigger", "scheduled"]
        with patch("batch.run_wrapper.BatchRegistry", return_value=fake_registry), \
             patch.object(sys, "argv", ["run_wrapper.py"] + argv):
            with pytest.raises(SystemExit):
                await run_wrapper.main()


def _run_argv(script: str) -> list[str]:
    return ["run_wrapper.py", "--script", script, "--env", "metal", "--trigger", "scheduled"]


def _registry_for(script: str) -> MagicMock:
    registry = MagicMock()
    registry.all_names.return_value = [script]
    registry.get.return_value = {"module": f"batch.{script}", "kind": script}
    return registry


class TestPostBatchStatisticsRefresh:
    @pytest.mark.asyncio
    async def test_refreshes_after_a_successful_script(self, refresh_hook_mock):
        fake_module = MagicMock()
        fake_module.main = AsyncMock()

        with patch("batch.run_wrapper.BatchRegistry", return_value=_registry_for("trends_batch")), \
             patch("batch.run_wrapper.load_env"), \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module), \
             patch.object(sys, "argv", _run_argv("trends_batch")):
            await run_wrapper.main()

        refresh_hook_mock.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_does_not_refresh_when_the_script_fails(self, refresh_hook_mock):
        fake_module = MagicMock()
        fake_module.main = AsyncMock(side_effect=RuntimeError("boom"))

        with patch("batch.run_wrapper.BatchRegistry", return_value=_registry_for("trends_batch")), \
             patch("batch.run_wrapper.load_env"), \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module), \
             patch.object(sys, "argv", _run_argv("trends_batch")):
            with pytest.raises(RuntimeError, match="boom"):
                await run_wrapper.main()

        refresh_hook_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_does_not_refresh_after_build_statistics_itself(self, refresh_hook_mock):
        fake_module = MagicMock()
        fake_module.main = AsyncMock()

        with patch("batch.run_wrapper.BatchRegistry", return_value=_registry_for("build_statistics")), \
             patch("batch.run_wrapper.load_env"), \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module), \
             patch.object(sys, "argv", _run_argv("build_statistics")):
            await run_wrapper.main()

        refresh_hook_mock.assert_not_awaited()


class TestBulkParameters:
    @staticmethod
    async def _run(script_main, extra_argv):
        fake_module = MagicMock()
        fake_module.main = script_main
        argv = ["run_wrapper.py", "--script", "s", "--env", "metal", "--trigger", "manual"] + extra_argv
        with patch("batch.run_wrapper.BatchRegistry", return_value=_registry_for("s")), \
             patch("batch.run_wrapper.load_env"), \
             patch("batch.run_wrapper.importlib.import_module", return_value=fake_module), \
             patch.object(sys, "argv", argv):
            await run_wrapper.main()

    @pytest.mark.asyncio
    async def test_forwards_the_keywords_main_accepts(self):
        seen = {}

        async def main(trigger="manual", run_id=None, bulk_id=None, limit=None, name=None):
            seen.update(trigger=trigger, run_id=run_id, bulk_id=bulk_id, limit=limit, name=name)

        bulk = uuid.uuid4()
        await self._run(main, ["--bulk-id", str(bulk), "--limit", "5", "--name", "dump"])

        assert seen == {"trigger": "manual", "run_id": None, "bulk_id": bulk, "limit": 5, "name": "dump"}

    @pytest.mark.asyncio
    async def test_a_main_without_the_keywords_is_called_as_before(self):
        seen = {}

        async def main(trigger="manual", run_id=None):
            seen.update(trigger=trigger, run_id=run_id)

        await self._run(main, ["--bulk-id", str(uuid.uuid4()), "--limit", "5", "--name", "x"])

        assert seen == {"trigger": "manual", "run_id": None}

    @pytest.mark.asyncio
    async def test_only_the_keywords_main_has_are_forwarded(self):
        seen = {}

        async def main(trigger="manual", run_id=None, bulk_id=None):
            seen.update(bulk_id=bulk_id)

        bulk = uuid.uuid4()
        await self._run(main, ["--bulk-id", str(bulk), "--limit", "5"])

        assert seen == {"bulk_id": bulk}

    @pytest.mark.asyncio
    async def test_unset_options_are_not_passed(self):
        calls = []

        async def main(trigger="manual", run_id=None, bulk_id="default"):
            calls.append(bulk_id)

        await self._run(main, [])

        assert calls == ["default"]

    def test_limit_must_be_positive(self):
        parser = run_wrapper.build_parser(["s"])
        with pytest.raises(SystemExit):
            parser.parse_args(["--script", "s", "--env", "metal", "--trigger", "manual", "--limit", "0"])

    def test_bulk_flags_parse_in_both_forms_and_a_dash_name_with_equals(self):
        parser = run_wrapper.build_parser(["s"])
        base = ["--script", "s", "--env", "metal", "--trigger", "manual"]
        bulk = "0b0b0b0b-0000-4000-8000-000000000001"
        joined = parser.parse_args([*base, f"--bulk-id={bulk}", "--limit=5", "--name=-x"])
        split = parser.parse_args([*base, "--bulk-id", bulk, "--limit", "5", "--name", "dump"])
        assert (str(joined.bulk_id), joined.limit, joined.name) == (bulk, 5, "-x")
        assert (str(split.bulk_id), split.limit, split.name) == (bulk, 5, "dump")


class TestRefreshStatisticsBestEffort:
    @pytest.mark.asyncio
    async def test_calls_build_statistics_refresh_snapshot(self):
        with patch("batch.build_statistics.refresh_snapshot", new=AsyncMock()) as refresh_mock:
            await _REAL_REFRESH()

        refresh_mock.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_swallows_refresh_failures(self, caplog):
        with caplog.at_level(logging.WARNING, logger="batch.run_wrapper"), \
             patch("batch.build_statistics.refresh_snapshot",
                   new=AsyncMock(side_effect=RuntimeError("db down"))):
            await _REAL_REFRESH()  # must not raise

        warnings = [r for r in caplog.records
                    if r.name == "batch.run_wrapper" and r.levelno == logging.WARNING
                    and "post-batch statistics refresh failed" in r.getMessage()]
        assert len(warnings) == 1
