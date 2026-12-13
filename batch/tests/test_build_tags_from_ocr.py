"""
Unit tests for batch/build_tags_from_ocr.py's main() self-tracking contract
(tracked_run/finish_existing_run wrapping), matching batch/tests/test_move_flagged.py's
TestMain style. No real DB -- run tracking and _process are both mocked.
"""
from unittest.mock import AsyncMock, patch

import pytest

from batch.build_tags_from_ocr import main


def _ctx(value):
    class _Ctx:
        async def __aenter__(self_inner):
            return value

        async def __aexit__(self_inner, *exc_info):
            return False

    return _Ctx()


class TestMain:
    @pytest.mark.asyncio
    async def test_tracked_run_path_forces_incremental_true_by_default(self):
        process_mock = AsyncMock()
        import batch.build_tags_from_ocr as module

        with patch.object(module, "tracked_run", return_value=_ctx("run-1")) as tracked_run_mock, \
             patch.object(module, "_process", process_mock):
            await main(trigger="scheduled")

        tracked_run_mock.assert_called_once_with(kind="build_tags_from_ocr", trigger="scheduled")
        process_mock.assert_awaited_once_with(incremental=True, refresh_stale=False, status="active", bulk_id=None)

    @pytest.mark.asyncio
    async def test_finish_existing_run_path_forces_incremental_true_by_default(self):
        process_mock = AsyncMock()
        import batch.build_tags_from_ocr as module

        with patch.object(module, "finish_existing_run", return_value=_ctx(None)) as finish_mock, \
             patch.object(module, "_process", process_mock):
            await main(trigger="manual", run_id="existing-run-1")

        finish_mock.assert_called_once_with("existing-run-1")
        process_mock.assert_awaited_once_with(incremental=True, refresh_stale=False, status="active", bulk_id=None)

    @pytest.mark.asyncio
    async def test_explicit_incremental_false_is_respected(self):
        """Direct CLI use (python -m batch.build_tags_from_ocr, no --incremental) must still
        be able to force a full rebuild -- only the scheduler/admin default is True."""
        process_mock = AsyncMock()
        import batch.build_tags_from_ocr as module

        with patch.object(module, "tracked_run", return_value=_ctx("run-1")), \
             patch.object(module, "_process", process_mock):
            await main(trigger="manual", incremental=False)

        process_mock.assert_awaited_once_with(incremental=False, refresh_stale=False, status="active", bulk_id=None)

    @pytest.mark.asyncio
    async def test_pending_status_and_bulk_id_reach_process(self):
        import uuid

        import batch.build_tags_from_ocr as module

        bulk = uuid.uuid4()
        process_mock = AsyncMock()
        with patch.object(module, "tracked_run", return_value=_ctx("run-1")),              patch.object(module, "_process", process_mock):
            await main(trigger="manual", status="pending", bulk_id=bulk)

        process_mock.assert_awaited_once_with(incremental=True, refresh_stale=False, status="pending", bulk_id=bulk)

    @pytest.mark.asyncio
    async def test_pending_status_refuses_a_full_run(self):
        """A full run deletes every OCR tag first, which would wipe the active corpus's tags."""
        import batch.build_tags_from_ocr as module

        process_mock = AsyncMock()
        with patch.object(module, "tracked_run", return_value=_ctx("run-1")),              patch.object(module, "_process", process_mock):
            with pytest.raises(ValueError, match="requires incremental"):
                await main(trigger="manual", status="pending", incremental=False)

        process_mock.assert_not_awaited()
