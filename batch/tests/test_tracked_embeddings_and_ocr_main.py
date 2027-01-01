"""
main() contract and registry entries for build_image_embeddings and extract_text_from_memes, which
became run-tracked so the scheduler/admin wrapper can start them. No real DB, no models.
"""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import batch.build_image_embeddings as embeddings_module
import batch.extract_text_from_memes as ocr_module
from batch.registry import BatchRegistry


def _ctx(value=None):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=value)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


class TestBuildImageEmbeddingsMain:
    @pytest.mark.asyncio
    async def test_wrapper_call_is_incremental_and_active(self):
        run_id = uuid.uuid4()
        with patch.object(embeddings_module, "finish_existing_run", return_value=_ctx()) as finish, \
             patch.object(embeddings_module, "_process", AsyncMock()) as process:
            await embeddings_module.main(trigger="manual", run_id=run_id)

        finish.assert_called_once_with(run_id)
        process.assert_awaited_once_with(True, "active", None)

    @pytest.mark.asyncio
    async def test_self_tracked_under_its_own_kind(self):
        with patch.object(embeddings_module, "tracked_run", return_value=_ctx()) as tracked, \
             patch.object(embeddings_module, "_process", AsyncMock()) as process:
            await embeddings_module.main(trigger="scheduled", incremental=False, target_status="pending")

        tracked.assert_called_once_with(kind="build_image_embeddings", trigger="scheduled")
        process.assert_awaited_once_with(False, "pending", None)

    def test_registered_in_batch_registry(self):
        assert BatchRegistry().get("build_image_embeddings") == {
            "module": "batch.build_image_embeddings", "kind": "build_image_embeddings"}


class TestExtractTextFromMemesMain:
    @pytest.mark.asyncio
    async def test_wrapper_call_scans_base_path_with_active_status(self):
        run_id = uuid.uuid4()
        with patch.object(ocr_module, "finish_existing_run", return_value=_ctx()) as finish, \
             patch.object(ocr_module, "_process", AsyncMock(return_value={})) as process, \
             patch.object(ocr_module.settings, "BASE_PATH", "/fake/base"):
            await ocr_module.main(trigger="manual", run_id=run_id)

        finish.assert_called_once_with(run_id)
        process.assert_awaited_once_with("/fake/base", "active", False, None)

    @pytest.mark.asyncio
    async def test_self_tracked_under_its_own_kind(self):
        with patch.object(ocr_module, "tracked_run", return_value=_ctx()) as tracked, \
             patch.object(ocr_module, "_process", AsyncMock(return_value={})) as process:
            await ocr_module.main(trigger="manual", path="/some/dir", target_status="pending")

        tracked.assert_called_once_with(kind="extract_text_from_memes", trigger="manual")
        process.assert_awaited_once_with("/some/dir", "pending", False, None)

    def test_registered_in_batch_registry(self):
        assert BatchRegistry().get("extract_text_from_memes") == {
            "module": "batch.extract_text_from_memes", "kind": "extract_text_from_memes"}


class TestExtractTextRecordsSkippedImages:
    @pytest.mark.asyncio
    async def test_skipped_out_of_memory_is_recorded_in_the_run_stats(self):
        run_id = uuid.uuid4()
        record = AsyncMock()
        with patch.object(ocr_module, "finish_existing_run", return_value=_ctx()), \
             patch.object(ocr_module, "_process", AsyncMock(return_value={"skipped_out_of_memory": 2})), \
             patch.object(ocr_module, "record_stats", record), \
             patch.object(ocr_module.settings, "BASE_PATH", "/fake/base"):
            await ocr_module.main(trigger="manual", run_id=run_id)

        record.assert_awaited_once_with(run_id, {"skipped_out_of_memory": 2})

    @pytest.mark.asyncio
    async def test_nothing_is_recorded_when_nothing_was_skipped(self):
        record = AsyncMock()
        with patch.object(ocr_module, "finish_existing_run", return_value=_ctx()), \
             patch.object(ocr_module, "_process", AsyncMock(return_value={})), \
             patch.object(ocr_module, "record_stats", record), \
             patch.object(ocr_module.settings, "BASE_PATH", "/fake/base"):
            await ocr_module.main(trigger="manual", run_id=uuid.uuid4())

        record.assert_not_awaited()


class TestExtractTextShowsSkippedImagesOnTheBulk:
    BULK = uuid.uuid4()

    @pytest.mark.asyncio
    async def test_the_count_is_set_on_the_bulk_of_a_pending_run(self):
        session = MagicMock(commit=AsyncMock())
        repo = MagicMock(set_stats=AsyncMock())
        with patch.object(ocr_module, "AsyncSessionLocal", MagicMock(return_value=_ctx(session))), \
             patch.object(ocr_module, "IngestionBulkRepository", MagicMock(return_value=repo)):
            await ocr_module._record_bulk_stat(self.BULK, "pending", {"skipped_out_of_memory": 2})

        repo.set_stats.assert_awaited_once_with(self.BULK, {"ocr_skipped_out_of_memory": 2})
        session.commit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_clean_run_clears_the_figure(self):
        repo = MagicMock(set_stats=AsyncMock())
        with patch.object(ocr_module, "AsyncSessionLocal", MagicMock(return_value=_ctx(MagicMock(commit=AsyncMock())))), \
             patch.object(ocr_module, "IngestionBulkRepository", MagicMock(return_value=repo)):
            await ocr_module._record_bulk_stat(self.BULK, "pending", {})

        repo.set_stats.assert_awaited_once_with(self.BULK, {"ocr_skipped_out_of_memory": None})

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bulk_id,status", [(None, "pending"), (BULK, "active")])
    async def test_nothing_is_written_without_a_bulk_or_outside_a_pending_run(self, bulk_id, status):
        opened = MagicMock()
        with patch.object(ocr_module, "AsyncSessionLocal", opened):
            await ocr_module._record_bulk_stat(bulk_id, status, {"skipped_out_of_memory": 2})

        opened.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_failed_write_does_not_fail_the_run(self, capsys):
        with patch.object(ocr_module, "AsyncSessionLocal", MagicMock(side_effect=RuntimeError("db down"))):
            await ocr_module._record_bulk_stat(self.BULK, "pending", {"skipped_out_of_memory": 2})

        assert "Could not record ocr_skipped_out_of_memory" in capsys.readouterr().out
