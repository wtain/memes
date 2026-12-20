"""
Unit tests for batch/ingest_auto_prep.py -- the ingestion prep chain driver. No real DB; all
8 chained steps' main() functions are mocked, matching batch/tests/test_move_flagged.py's
chaining-test style.
"""
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from batch.ingest_auto_prep import main
from repository.batch_runs import BatchAlreadyRunningError
from repository.ingestion_bulks import BulkResolutionError

BULK = uuid.uuid4()
RUN = uuid.uuid4()
STEP_NAMES = ["ingest_hash_dedup", "ingest_validate_formats", "build_image_embeddings",
              "extract_text_from_memes", "build_ocr_lemmas", "classify_text_heavy",
              "build_ocr_text_embeddings", "ingest_find_duplicates"]


def _ctx(value):
    class _Ctx:
        async def __aenter__(self_inner):
            return value

        async def __aexit__(self_inner, *exc_info):
            return False

    return _Ctx()


@pytest.fixture(autouse=True)
def _restore_step_mains():
    """_patched_steps() assigns .main on the real step modules; restore them afterwards so the
    mocks don't leak into other test files that import the same modules."""
    import batch.ingest_auto_prep as module

    originals = {name: getattr(module, name).main for name in STEP_NAMES}
    yield
    for name, original in originals.items():
        getattr(module, name).main = original


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """The chain's own bulk bookkeeping (attach the run, read the stage) and the enrichment plan are patched
    per test; by default the bulk is past hash_dedup and no enrichment step is configured."""
    import batch.ingest_auto_prep as module

    monkeypatch.setattr(module, "_attach_run", AsyncMock())
    monkeypatch.setattr(module, "_bulk_stage", AsyncMock(return_value="hash_dedup"))
    monkeypatch.setattr(module, "_enrichment_plan", lambda: [])
    monkeypatch.setattr(module, "_require_ocr_complete", AsyncMock())


def _patched_steps(module, **overrides):
    """Returns a dict of the 8 step mocks, pre-wired as no-op AsyncMocks unless overridden."""
    steps = {name: AsyncMock() for name in STEP_NAMES}
    steps["ingest_hash_dedup"] = AsyncMock(return_value=BULK)
    steps.update(overrides)
    for name, mock in steps.items():
        getattr(module, name).main = mock
    return steps


class TestRunPrepChain:
    @pytest.mark.asyncio
    async def test_auto_prep_without_bulk_creates_one_and_passes_id_to_children(self):
        import batch.ingest_auto_prep as module

        call_order = []

        steps = _patched_steps(module)
        for name, mock in steps.items():
            returned = mock.return_value
            mock.side_effect = lambda *a, _n=name, returned=returned, **kw: (call_order.append(_n), returned)[1]

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain(limit=50, name="evening", run_id=RUN)

        assert call_order == STEP_NAMES
        steps["ingest_hash_dedup"].assert_awaited_once_with(env=None, limit=50, name="evening")
        module._attach_run.assert_awaited_once_with(RUN, BULK)
        steps["ingest_validate_formats"].assert_awaited_once_with(env=None, bulk_id=BULK)
        steps["build_image_embeddings"].assert_awaited_once_with(
            incremental=True, target_status="pending", bulk_id=BULK)
        steps["extract_text_from_memes"].assert_awaited_once_with(
            path="/fake/base", target_status="pending", bulk_id=BULK)
        steps["build_ocr_lemmas"].assert_awaited_once_with(status="pending", bulk_id=BULK)
        steps["classify_text_heavy"].assert_awaited_once_with(status="pending", bulk_id=BULK)
        steps["build_ocr_text_embeddings"].assert_awaited_once_with(status="pending", bulk_id=BULK)
        steps["ingest_find_duplicates"].assert_awaited_once_with(env=None, tier="tier_a", k=None, bulk_id=BULK)

    @pytest.mark.asyncio
    async def test_resume_of_a_bulk_at_hash_dedup_attaches_the_run_first_and_claims_no_inbox_files(self):
        """A resume never runs hash dedup: a bulk started with a limit whose prep failed later must not absorb the
        rest of the inbox (joining stays an explicit ingest_hash_dedup --bulk-id run)."""
        import batch.ingest_auto_prep as module

        events = []
        steps = _patched_steps(module)
        module._attach_run.side_effect = lambda *a: events.append("attach")
        steps["ingest_validate_formats"].side_effect = lambda **kw: events.append("validate")

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain(bulk_id=BULK, limit=10, run_id=RUN)

        assert events == ["attach", "validate"]
        module._attach_run.assert_awaited_once_with(RUN, BULK)
        steps["ingest_hash_dedup"].assert_not_awaited()
        steps["ingest_validate_formats"].assert_awaited_once_with(env=None, bulk_id=BULK)

    @pytest.mark.asyncio
    async def test_auto_prep_resume_skips_hash_dedup_after_stage_advanced(self):
        import batch.ingest_auto_prep as module

        module._bulk_stage.return_value = "format_validation"
        steps = _patched_steps(module)

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain(bulk_id=BULK, run_id=RUN)

        steps["ingest_hash_dedup"].assert_not_awaited()
        steps["ingest_validate_formats"].assert_awaited_once_with(env=None, bulk_id=BULK)
        steps["ingest_find_duplicates"].assert_awaited_once_with(env=None, tier="tier_a", k=None, bulk_id=BULK)

    @pytest.mark.asyncio
    async def test_no_run_to_attach_when_called_without_one(self):
        import batch.ingest_auto_prep as module

        _patched_steps(module)
        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain()

        module._attach_run.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_guard_conflict_when_attaching_the_run_fails_the_run_before_any_work(self):
        import batch.ingest_auto_prep as module

        module._attach_run.side_effect = BatchAlreadyRunningError("ingestion_auto_prep")
        steps = _patched_steps(module)

        with pytest.raises(BatchAlreadyRunningError):
            await module._run_prep_chain(bulk_id=BULK, run_id=RUN)

        steps["ingest_hash_dedup"].assert_not_awaited()
        steps["ingest_validate_formats"].assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", ["no_open_bulk", "not_open"])
    async def test_a_bulk_with_nothing_to_do_ends_the_tick_quietly(self, code):
        """The bulk was closed or is gone between ticks: nothing to prepare, the run does not fail."""
        import batch.ingest_auto_prep as module

        steps = _patched_steps(
            module,
            ingest_validate_formats=AsyncMock(side_effect=BulkResolutionError(code)),
        )

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain(bulk_id=BULK)  # must not raise

        steps["build_image_embeddings"].assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", ["unknown_bulk", "bulk_required"])
    async def test_an_unusable_bulk_choice_fails_the_run(self, code):
        import batch.ingest_auto_prep as module

        module._bulk_stage.side_effect = BulkResolutionError(code)
        steps = _patched_steps(module)

        with pytest.raises(BulkResolutionError):
            await module._run_prep_chain(bulk_id=BULK)

        steps["ingest_validate_formats"].assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unrelated_runtime_error_from_a_later_step_propagates(self):
        """A RuntimeError (e.g. a CUDA/torch failure from build_image_embeddings) must NOT be
        swallowed as a false 'nothing to do this tick' success -- it has to propagate and fail the run."""
        import batch.ingest_auto_prep as module

        steps = _patched_steps(
            module,
            build_image_embeddings=AsyncMock(side_effect=RuntimeError("CUDA out of memory")),
        )

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            with pytest.raises(RuntimeError, match="CUDA out of memory"):
                await module._run_prep_chain()

        steps["ingest_validate_formats"].assert_awaited_once()
        steps["extract_text_from_memes"].assert_not_awaited()

    @pytest.mark.asyncio
    async def test_busy_tracked_child_stops_the_tick_without_failing(self):
        """build_ocr_lemmas already running (e.g. admin-triggered): the tick must end quietly,
        not run Tier A on images without lemma coverage, and not fail the driver run."""
        import batch.ingest_auto_prep as module

        steps = _patched_steps(
            module,
            build_ocr_lemmas=AsyncMock(side_effect=BatchAlreadyRunningError("build_ocr_lemmas")),
        )

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain()  # must not raise

        steps["extract_text_from_memes"].assert_awaited_once()
        steps["classify_text_heavy"].assert_not_awaited()
        steps["ingest_find_duplicates"].assert_not_awaited()

    @pytest.mark.asyncio
    async def test_runtime_error_from_hash_dedup_propagates(self):
        """Step 1 failing (e.g. PATH_INGESTION_SOURCE misconfigured) must fail the whole tick."""
        import batch.ingest_auto_prep as module

        steps = _patched_steps(
            module,
            ingest_hash_dedup=AsyncMock(side_effect=RuntimeError("PATH_INGESTION_SOURCE is required but not set")),
        )

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            with pytest.raises(RuntimeError, match="PATH_INGESTION_SOURCE"):
                await module._run_prep_chain()

        steps["ingest_validate_formats"].assert_not_awaited()


class TestEnrichmentLane:
    @pytest.mark.asyncio
    async def test_enrichment_runs_after_lemmas_with_pending_status_and_bulk(self, monkeypatch):
        import batch.ingest_auto_prep as module

        order = []
        steps = _patched_steps(module)
        for name, mock in steps.items():
            returned = mock.return_value
            mock.side_effect = lambda *a, _n=name, returned=returned, **kw: (order.append(_n), returned)[1]
        enrich = AsyncMock(side_effect=lambda **kw: order.append("enrich"))
        monkeypatch.setattr(module, "_enrichment_plan", lambda: [("build_tags_from_ocr", enrich, {"status": "pending"})])

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain()

        enrich.assert_awaited_once_with(status="pending", bulk_id=BULK)
        assert order.index("enrich") == order.index("build_ocr_lemmas") + 1
        assert order[-1] == "ingest_find_duplicates"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [RuntimeError("tagging vocabulary missing"), BatchAlreadyRunningError("x")])
    async def test_enrichment_step_failure_does_not_fail_prep(self, monkeypatch, error):
        import batch.ingest_auto_prep as module

        steps = _patched_steps(module)
        enrich = AsyncMock(side_effect=error)
        monkeypatch.setattr(module, "_enrichment_plan", lambda: [("build_tags_from_ocr", enrich, {"status": "pending"})])

        with patch.object(module.settings, "BASE_PATH", "/fake/base"):
            await module._run_prep_chain()  # must not raise

        enrich.assert_awaited_once()
        steps["classify_text_heavy"].assert_awaited_once()
        steps["build_ocr_text_embeddings"].assert_awaited_once()
        steps["ingest_find_duplicates"].assert_awaited_once()


class TestMain:
    @pytest.mark.asyncio
    async def test_tracked_run_path(self):
        import batch.ingest_auto_prep as module

        with patch.object(module, "tracked_run", return_value=_ctx("run-1")) as tracked_run_mock, \
             patch.object(module, "_run_prep_chain", AsyncMock()) as chain_mock:
            await main(trigger="scheduled", limit=5, name="n")

        tracked_run_mock.assert_called_once_with(kind="ingestion_auto_prep", trigger="scheduled")
        chain_mock.assert_awaited_once_with(bulk_id=None, limit=5, name="n", run_id="run-1")

    @pytest.mark.asyncio
    async def test_finish_existing_run_path(self):
        import batch.ingest_auto_prep as module

        with patch.object(module, "finish_existing_run", return_value=_ctx(None)) as finish_mock, \
             patch.object(module, "_run_prep_chain", AsyncMock()) as chain_mock:
            await main(trigger="manual", run_id="existing-run-1", bulk_id=BULK)

        finish_mock.assert_called_once_with("existing-run-1")
        chain_mock.assert_awaited_once_with(bulk_id=BULK, limit=None, name=None, run_id="existing-run-1")


class TestEmptyStart:
    @pytest.mark.asyncio
    async def test_auto_prep_on_empty_inbox_ends_quietly_and_leaves_no_open_bulk(self):
        """Hash dedup aborts a new bulk that registered nothing; the tick ends quietly, no child runs."""
        import batch.ingest_auto_prep as module

        module._bulk_stage.side_effect = BulkResolutionError("not_open", "bulk is aborted, not open")
        steps = _patched_steps(module)

        await module._run_prep_chain(run_id=RUN)  # must not raise

        steps["ingest_hash_dedup"].assert_awaited_once()
        module._attach_run.assert_not_awaited()
        for name in STEP_NAMES[1:]:
            steps[name].assert_not_awaited()
