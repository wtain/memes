"""gpu_consumer of extract_text_from_memes: an out-of-memory error on one image skips that image (logged with its file name,
nothing half saved, retried by the next run) instead of ending the run; a run in which it keeps happening stops."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import batch.extract_text_from_memes as module
from metrics.listener import SimpleMetricsListener


class FakeReader:
    """readtext raises MemoryError for the image whose marker is in `bad`; otherwise returns one text."""

    def __init__(self, bad):
        self.bad = bad

    def readtext(self, img):
        if img in self.bad:
            raise MemoryError("Unable to allocate 12.4 MiB")
        return [(None, f"text-{img}", 0.9)]


async def _run(images, bad, committer=None, tracker=None):
    queue = asyncio.Queue()
    for name in images:
        await queue.put((name, name, 0.0, 0.0, f"image-{name}"))
    await queue.put(None)
    committer = committer or MagicMock(add_language_result=AsyncMock(), on_image_done=AsyncMock(), close=AsyncMock())
    tracker = tracker or MagicMock()
    metrics = SimpleMetricsListener()
    with patch.object(module.easyocr, "Reader", side_effect=lambda *a, **k: FakeReader(bad)), \
         patch.object(module, "tesseract_available", return_value=False), \
         patch.object(module, "TrOCRFallback", side_effect=RuntimeError("no gpu")), \
         patch.object(module, "generate_variants", side_effect=lambda img: [("orig", img)]), \
         patch.object(module, "merge_results", side_effect=lambda results: results[0]):
        try:
            await module.gpu_consumer(queue, "p", metrics, committer, tracker)
        finally:
            result = (committer, tracker, metrics)
    return result


@pytest.mark.asyncio
async def test_an_image_that_runs_out_of_memory_is_skipped_and_the_others_are_saved(capsys):
    committer, tracker, metrics = await _run(["a.jpg", "boom.jpg", "c.jpg"], bad={"boom.jpg"})

    saved_images = {c.args[0] for c in committer.add_language_result.await_args_list}
    assert saved_images == {"image-a.jpg", "image-c.jpg"}            # nothing of the failed image is stored, in any language
    assert committer.on_image_done.await_count == 2
    assert tracker.skip.call_count == 1
    assert metrics.counters_dict()["skipped.out_of_memory"] == 1
    out = capsys.readouterr().out
    assert "Out of memory while reading boom.jpg" in out and "retries it" in out


@pytest.mark.asyncio
async def test_a_failure_in_a_later_language_does_not_leave_the_earlier_languages_saved():
    class LateFail(FakeReader):
        calls = 0

        def readtext(self, img):
            LateFail.calls += 1
            if LateFail.calls == 2:  # the second reader (en) of the only image
                raise MemoryError("late")
            return super().readtext(img)

    queue = asyncio.Queue()
    await queue.put(("a.jpg", "a.jpg", 0.0, 0.0, "image-a"))
    await queue.put(None)
    committer = MagicMock(add_language_result=AsyncMock(), on_image_done=AsyncMock(), close=AsyncMock())
    with patch.object(module.easyocr, "Reader", side_effect=lambda *a, **k: LateFail(set())), \
         patch.object(module, "tesseract_available", return_value=False), \
         patch.object(module, "TrOCRFallback", side_effect=RuntimeError("no gpu")), \
         patch.object(module, "generate_variants", side_effect=lambda img: [("orig", img)]), \
         patch.object(module, "merge_results", side_effect=lambda results: results[0]):
        await module.gpu_consumer(queue, "p", SimpleMetricsListener(), committer, MagicMock())

    committer.add_language_result.assert_not_awaited()
    committer.on_image_done.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeated_out_of_memory_stops_the_run_after_committing_what_was_done():
    names = [f"bad{i}.jpg" for i in range(module.MAX_CONSECUTIVE_OUT_OF_MEMORY)]
    committer = MagicMock(add_language_result=AsyncMock(), on_image_done=AsyncMock(), close=AsyncMock())

    with pytest.raises(RuntimeError, match="ran out of memory"):
        await _run(["ok.jpg", *names, "never.jpg"], bad=set(names), committer=committer)

    committer.close.assert_awaited_once()
    assert committer.on_image_done.await_count == 1                    # ok.jpg only


@pytest.mark.asyncio
async def test_the_count_in_a_row_is_reset_by_a_success():
    names = [f"bad{i}.jpg" for i in range(module.MAX_CONSECUTIVE_OUT_OF_MEMORY - 1)]
    order = [*names, "ok.jpg", *names]

    committer, tracker, metrics = await _run(order, bad=set(names))   # never MAX in a row: no RuntimeError

    assert metrics.counters_dict()["skipped.out_of_memory"] == 2 * len(names)
    assert committer.on_image_done.await_count == 1


@pytest.mark.asyncio
async def test_run_returns_the_skipped_count_so_that_it_reaches_the_run_stats(tmp_path):
    session = MagicMock(rollback=AsyncMock())
    status_repo = MagicMock(count_unprocessed=AsyncMock(return_value=3))

    class _Ctx:
        async def __aenter__(self_inner):
            return session

        async def __aexit__(self_inner, *exc_info):
            return False

    async def fake_producer(*args, **kwargs):
        return None

    async def fake_cpu_worker(*args, **kwargs):
        return None

    async def fake_gpu_consumer(queue, pipeline, metrics, committer, tracker, refresh=False):
        metrics.increment("skipped.out_of_memory")
        metrics.increment("skipped.out_of_memory")

    with patch.object(module, "AsyncSessionLocal", MagicMock(return_value=_Ctx())), \
         patch.object(module, "ImageProcessingStatusRepository", MagicMock(return_value=status_repo)), \
         patch.object(module, "BatchCommitter", MagicMock(return_value=MagicMock(close=AsyncMock()))), \
         patch.object(module, "io_producer", fake_producer), \
         patch.object(module, "cpu_worker", fake_cpu_worker), \
         patch.object(module, "gpu_consumer", fake_gpu_consumer):
        stats = await module.run(str(tmp_path), target_status="pending")

    assert stats == {"skipped_out_of_memory": 2}
