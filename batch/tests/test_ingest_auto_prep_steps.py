"""Step reporting of batch/ingest_auto_prep.py: report_step(i, n, name) right before each of the eight steps
(plus one per configured enrichment step)."""
import uuid
from unittest.mock import AsyncMock

import pytest

import batch.ingest_auto_prep as module
from repository.batch_runs import BatchAlreadyRunningError

NAMES = ["ingest_hash_dedup", "ingest_validate_formats", "build_image_embeddings", "extract_text_from_memes",
         "build_ocr_lemmas", "classify_text_heavy", "build_ocr_text_embeddings", "ingest_find_duplicates"]
BULK = uuid.uuid4()


@pytest.fixture
def events(monkeypatch):
    events = []
    monkeypatch.setattr(module, "report_step", lambda i, n, label: events.append(("report", i, n, label)))
    monkeypatch.setattr(module, "_attach_run", AsyncMock())
    monkeypatch.setattr(module, "_bulk_stage", AsyncMock(return_value="hash_dedup"))
    monkeypatch.setattr(module, "_enrichment_plan", lambda: [])
    monkeypatch.setattr(module, "_require_ocr_complete", AsyncMock())
    for name in NAMES:
        mod = getattr(module, name)
        monkeypatch.setattr(mod, "main", AsyncMock(
            side_effect=lambda *a, _n=name, **kw: events.append(("run", _n)) or BULK))
    return events


@pytest.mark.asyncio
async def test_reports_each_step_before_running_it(events):
    await module._run_prep_chain()

    expected = []
    for i, name in enumerate(NAMES, 1):
        expected += [("report", i, 8, name), ("run", name)]
    assert events == expected


@pytest.mark.asyncio
async def test_step_numbers_cover_eight_steps_in_documented_order(events):
    await module._run_prep_chain()

    assert [e[1:] for e in events if e[0] == "report"] == [(i, 8, n) for i, n in enumerate(NAMES, 1)]


@pytest.mark.asyncio
async def test_stopping_early_reports_only_reached_steps(events, monkeypatch):
    monkeypatch.setattr(module.build_ocr_lemmas, "main", AsyncMock(side_effect=BatchAlreadyRunningError("busy")))
    await module._run_prep_chain()

    assert [e[3] for e in events if e[0] == "report"] == NAMES[:5]


@pytest.mark.asyncio
async def test_reported_count_equals_number_of_reported_steps(events):
    await module._run_prep_chain()

    reports = [e for e in events if e[0] == "report"]
    assert len(reports) == len(NAMES)
    assert {e[2] for e in reports} == {len(reports)}


@pytest.mark.asyncio
async def test_enrichment_steps_are_counted_and_reported_after_the_lemmas(events, monkeypatch):
    enrich = AsyncMock(side_effect=lambda **kw: events.append(("run", "build_tags_from_ocr")))
    monkeypatch.setattr(module, "_enrichment_plan", lambda: [("build_tags_from_ocr", enrich, {"status": "pending"})])

    await module._run_prep_chain()

    reports = [e for e in events if e[0] == "report"]
    assert [e[3] for e in reports] == NAMES[:5] + ["build_tags_from_ocr"] + NAMES[5:]
    assert [e[1] for e in reports] == list(range(1, 10))
    assert {e[2] for e in reports} == {9}


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["hash_dedup", "tier_a_review"])
async def test_resume_does_not_report_or_run_hash_dedup(events, monkeypatch, stage):
    monkeypatch.setattr(module, "_bulk_stage", AsyncMock(return_value=stage))
    await module._run_prep_chain(bulk_id=BULK)

    assert [e[3] for e in events if e[0] == "report"] == NAMES[1:]
    assert ("run", "ingest_hash_dedup") not in events


@pytest.mark.asyncio
async def test_log_names_each_step_and_the_step_that_failed(events, monkeypatch, capsys):
    monkeypatch.setattr(module.extract_text_from_memes, "main", AsyncMock(side_effect=ValueError("boom")))

    with pytest.raises(ValueError):
        await module._run_prep_chain()

    out = capsys.readouterr().out
    assert "ingest_auto_prep: step 4/8 extract_text_from_memes" in out
    assert "ingest_auto_prep: step extract_text_from_memes failed (ValueError: boom)" in out
