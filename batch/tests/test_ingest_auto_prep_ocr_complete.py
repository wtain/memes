"""ingest_auto_prep stops before Tier A when an image of the bulk still has no OCR text after the OCR step (for example one the
OCR skipped for lack of memory): the later steps would leave it out silently and it could be promoted unreviewed."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import batch.ingest_auto_prep as module

BULK = uuid.uuid4()


def _session_ctx():
    class _Ctx:
        async def __aenter__(self_inner):
            return MagicMock()

        async def __aexit__(self_inner, *exc_info):
            return False

    return MagicMock(return_value=_Ctx())


def _repo(missing):
    repo = MagicMock()
    repo.count_unprocessed = AsyncMock(return_value=missing)
    return MagicMock(return_value=repo), repo


@pytest.mark.asyncio
async def test_passes_when_every_pending_image_of_the_bulk_has_ocr():
    repo_cls, repo = _repo(0)
    with patch.object(module, "AsyncSessionLocal", _session_ctx()), \
         patch.object(module, "ImageProcessingStatusRepository", repo_cls):
        await module._require_ocr_complete(BULK)

    repo.count_unprocessed.assert_awaited_once_with("pending", BULK)
    assert repo_cls.call_args.args[1] == module.extract_text_from_memes.PIPELINE


@pytest.mark.asyncio
async def test_stops_naming_the_count_and_how_to_resume():
    repo_cls, _ = _repo(3)
    with patch.object(module, "AsyncSessionLocal", _session_ctx()), \
         patch.object(module, "ImageProcessingStatusRepository", repo_cls):
        with pytest.raises(module.OcrIncompleteError) as exc:
            await module._require_ocr_complete(BULK)

    assert "3 pending image(s)" in str(exc.value) and f"--bulk-id {BULK}" in str(exc.value)


@pytest.mark.asyncio
async def test_the_ocr_step_checks_after_the_ocr_ran():
    calls = []
    with patch.object(module.extract_text_from_memes, "main", AsyncMock(side_effect=lambda **kw: calls.append("ocr"))), \
         patch.object(module, "_require_ocr_complete", AsyncMock(side_effect=lambda b: calls.append("check"))):
        await module._ocr_step(BULK)

    assert calls == ["ocr", "check"]


@pytest.mark.asyncio
async def test_an_incomplete_ocr_stops_the_chain_before_the_lemmas(monkeypatch, capsys):
    for name in ("_attach_run",):
        monkeypatch.setattr(module, name, AsyncMock())
    monkeypatch.setattr(module, "_bulk_stage", AsyncMock(return_value="hash_dedup"))
    monkeypatch.setattr(module, "_enrichment_plan", lambda: [])
    monkeypatch.setattr(module, "report_step", lambda *a: None)
    monkeypatch.setattr(module.ingest_hash_dedup, "main", AsyncMock(return_value=BULK))
    for name in ("ingest_validate_formats", "build_image_embeddings", "build_ocr_lemmas", "classify_text_heavy",
                 "build_ocr_text_embeddings", "ingest_find_duplicates"):
        monkeypatch.setattr(getattr(module, name), "main", AsyncMock())
    monkeypatch.setattr(module.extract_text_from_memes, "main", AsyncMock())
    monkeypatch.setattr(module, "_require_ocr_complete", AsyncMock(side_effect=module.OcrIncompleteError("2 left")))

    with pytest.raises(module.OcrIncompleteError):
        await module._run_prep_chain()

    module.build_ocr_lemmas.main.assert_not_awaited()
    module.ingest_find_duplicates.main.assert_not_awaited()
