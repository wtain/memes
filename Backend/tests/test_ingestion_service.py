"""
Unit tests for IngestionService.resolve(), mocking IngestionRepository directly.
"""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from config.settings import settings
from Backend.app.services.ingestion_service import IngestionService, CANDIDATE_CAP, _tier_band


@pytest.fixture
def mock_repo():
    repo = AsyncMock()
    repo.get_text_heavy_ids.return_value = set()
    return repo


@pytest.fixture
def mock_bulks():
    bulks = AsyncMock()
    bulks.resolve.return_value = SimpleNamespace(id=uuid.uuid4(), name="b", status="open", stage="tier_b_review")
    return bulks


@pytest.fixture
def service(mock_repo, mock_bulks):
    return IngestionService(mock_repo, bulks=mock_bulks)


def _subj(sid, mind, total):
    return SimpleNamespace(subject_id=sid, filename=f"{sid}.jpg", status="pending",
                           min_distance=mind, total_candidates=total)


def _cand(sid, cid, dist, status="pending", src="in_batch", distance_source="clip"):
    return SimpleNamespace(subject_id=sid, cand_id=cid, cand_filename=f"{cid}.jpg",
                           cand_status=status, distance=dist, match_source=src,
                           distance_source=distance_source)


class TestListTierBReview:
    async def test_item_shape_and_ocr(self, service, mock_repo):
        import uuid
        s1 = uuid.uuid4(); c1 = uuid.uuid4()
        mock_repo.list_tier_b_review_page.return_value = ([_subj(s1, 0.08, 1)], [_cand(s1, c1, 0.08)])
        mock_repo.get_ocr_texts.return_value = {s1: "subj text", c1: "cand text"}
        mock_repo.get_text_heavy_ids.return_value = {c1}

        page = await service.list_tier_b_review(limit=40)

        it = page["items"][0]
        assert it["image"] == {"image_id": str(s1), "filename": f"{s1}.jpg",
                               "status": "pending", "ocr_text": "subj text", "text_heavy": False}
        assert it["candidates"][0]["member"]["ocr_text"] == "cand text"
        assert it["candidates"][0]["member"]["text_heavy"] is True
        assert it["candidates"][0]["distance"] == 0.08
        assert it["total_candidates"] == 1
        assert page["has_next"] is False and page["next_cursor"] is None
        # OCR fetched for subject + candidate
        args = mock_repo.get_ocr_texts.call_args.args
        assert set(args[0]) == {s1, c1}
        assert args[1:] == (0.4, 0.3)
        # text_heavy_ids fetched for the same member set
        assert set(mock_repo.get_text_heavy_ids.call_args.args[0]) == {s1, c1}

    async def test_candidates_passthrough_from_repo_total_reports_uncapped(self, service, mock_repo):
        import uuid
        s1 = uuid.uuid4()
        # Simulates the repo's contract as of Task 1: candidates arrive already capped/sorted by the
        # repo. Deliberately scrambled + over-cap here so a reverted sort/truncate would visibly change
        # the output -- a passthrough test must be ABLE to fail on that regression, not just avoid crashing.
        # Use CANDIDATE_CAP + 2 items so a reintroduced `del lst[CANDIDATE_CAP:]` would visibly truncate.
        cands = [
            _cand(s1, uuid.uuid4(), 0.20),
            _cand(s1, uuid.uuid4(), 0.05),
            _cand(s1, uuid.uuid4(), 0.15),
        ] + [_cand(s1, uuid.uuid4(), 0.10 + i * 0.001) for i in range(CANDIDATE_CAP - 1)]
        mock_repo.list_tier_b_review_page.return_value = ([_subj(s1, 0.05, CANDIDATE_CAP + 10)], cands)
        mock_repo.get_ocr_texts.return_value = {}

        it = (await service.list_tier_b_review())["items"][0]
        expected_distances = [0.20, 0.05, 0.15] + [0.10 + i * 0.001 for i in range(CANDIDATE_CAP - 1)]
        assert len(it["candidates"]) == CANDIDATE_CAP + 2             # NOT trimmed to CANDIDATE_CAP
        assert [c["distance"] for c in it["candidates"]] == expected_distances  # NOT re-sorted
        assert it["total_candidates"] == CANDIDATE_CAP + 10           # uncapped count, from the subject row

    async def test_repo_called_with_candidate_cap(self, service, mock_repo):
        import uuid
        mock_repo.list_tier_b_review_page.return_value = ([], [])
        mock_repo.get_ocr_texts.return_value = {}

        await service.list_tier_b_review()

        # positional call: (resolved_id, low, high, decoded, limit, candidate_cap)
        assert mock_repo.list_tier_b_review_page.call_args.args[5] == CANDIDATE_CAP

    async def test_has_next_and_cursor_roundtrip(self, service, mock_repo):
        import uuid
        subs = [_subj(uuid.uuid4(), 0.05 + i * 0.01, 1) for i in range(3)]
        mock_repo.list_tier_b_review_page.return_value = (subs, [])  # 3 subjects, limit 2 -> has_next
        mock_repo.get_ocr_texts.return_value = {}

        page = await service.list_tier_b_review(limit=2)
        assert len(page["items"]) == 2 and page["has_next"] is True
        from Backend.app.services.ingestion_service import _decode_cursor
        assert _decode_cursor(page["next_cursor"]) == (subs[1].min_distance, str(subs[1].subject_id))

    async def test_blank_cursor_starts_from_beginning(self, service, mock_repo):
        import uuid
        mock_repo.list_tier_b_review_page.return_value = ([], [])
        mock_repo.get_ocr_texts.return_value = {}
        for bad in ("", "   ", "nope", "0.1|"):
            await service.list_tier_b_review(cursor=bad)  # must not raise
            assert mock_repo.list_tier_b_review_page.call_args.args[3] is None


class TestResolveRejectSkipsNonPending:
    async def test_reject_on_non_pending_image_does_not_move_file(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.reject_image.return_value = None  # not pending, per the repository's own guard

        with patch("Backend.app.services.ingestion_service.image_store") as mock_image_store:
            result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "reject"}])

        mock_image_store.move_to_rejected.assert_not_called()
        assert result["rejected"] == []


class TestResolveCommitOrdering:
    async def test_reject_commits_before_move(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.reject_image.return_value = "file.jpg"
        call_order = []
        mock_repo.commit.side_effect = lambda: call_order.append("commit")

        with patch("Backend.app.services.ingestion_service.image_store") as mock_image_store:
            mock_image_store.move_to_rejected.side_effect = lambda f: call_order.append("move")
            result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "reject"}])

        assert call_order == ["commit", "move"]
        assert result == {"rejected": [str(image_id)], "kept": [], "failed": [], "move_failed": []}

    async def test_keep_commits_after_mark_reviewed(self, service, mock_repo):
        image_id = uuid.uuid4()

        result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "keep"}])

        mock_repo.mark_reviewed.assert_awaited_once_with(image_id, "tier_a")
        mock_repo.commit.assert_awaited_once()
        assert result == {"rejected": [], "kept": [str(image_id)], "failed": [], "move_failed": []}


class TestResolveMoveFailure:
    async def test_move_failure_after_commit_lands_in_move_failed_not_failed(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.reject_image.return_value = "file.jpg"

        with patch("Backend.app.services.ingestion_service.image_store") as mock_image_store:
            mock_image_store.move_to_rejected.side_effect = OSError("file locked")
            result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "reject"}])

        mock_repo.rollback.assert_not_called()  # commit already happened -- nothing to roll back
        assert result["rejected"] == [str(image_id)]
        assert result["move_failed"] == [{"image_id": str(image_id), "error": "file locked"}]
        assert result["failed"] == []


class TestResolveDbFailure:
    async def test_reject_db_failure_rolls_back_and_records_failed(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.reject_image.side_effect = RuntimeError("db down")

        with patch("Backend.app.services.ingestion_service.image_store") as mock_image_store:
            result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "reject"}])

        mock_repo.rollback.assert_awaited_once()
        mock_image_store.move_to_rejected.assert_not_called()
        assert result["failed"] == [
            {"image_id": str(image_id), "decision": "reject", "error": "db down"}
        ]
        assert result["rejected"] == []

    async def test_keep_db_failure_rolls_back_and_records_failed(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.mark_reviewed.side_effect = RuntimeError("db down")

        result = await service.resolve("tier_a", [{"image_id": image_id, "decision": "keep"}])

        mock_repo.rollback.assert_awaited_once()
        assert result["failed"] == [
            {"image_id": str(image_id), "decision": "keep", "error": "db down"}
        ]
        assert result["kept"] == []


class TestResolvePartialBatch:
    async def test_one_failure_does_not_abort_remaining_decisions(self, service, mock_repo):
        id1, id2, id3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mock_repo.reject_image.side_effect = ["first.jpg", RuntimeError("boom"), "third.jpg"]
        decisions = [
            {"image_id": id1, "decision": "reject"},
            {"image_id": id2, "decision": "reject"},
            {"image_id": id3, "decision": "reject"},
        ]

        with patch("Backend.app.services.ingestion_service.image_store"):
            result = await service.resolve("tier_a", decisions)

        assert result["rejected"] == [str(id1), str(id3)]
        assert result["failed"] == [{"image_id": str(id2), "decision": "reject", "error": "boom"}]
        assert mock_repo.commit.await_count == 2
        assert mock_repo.rollback.await_count == 1

    async def test_unknown_decision_value_still_raises_and_aborts(self, service, mock_repo):
        # Unreachable through the real API (Pydantic validates decision values before the
        # service ever runs) -- this documents that the existing hard-abort behavior for this
        # branch is intentionally unchanged.
        from fastapi import HTTPException

        with pytest.raises(HTTPException):
            await service.resolve("tier_a", [{"image_id": uuid.uuid4(), "decision": "maybe"}])

    async def test_one_move_failure_does_not_abort_remaining_decisions(self, service, mock_repo):
        id1, id2, id3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mock_repo.reject_image.side_effect = ["first.jpg", "second.jpg", "third.jpg"]
        decisions = [
            {"image_id": id1, "decision": "reject"},
            {"image_id": id2, "decision": "reject"},
            {"image_id": id3, "decision": "reject"},
        ]

        def flaky_move(filename):
            if filename == "second.jpg":
                raise OSError("file locked")

        with patch("Backend.app.services.ingestion_service.image_store") as mock_image_store:
            mock_image_store.move_to_rejected.side_effect = flaky_move
            result = await service.resolve("tier_a", decisions)

        # All three are "rejected" -- the DB commit succeeded for every one of them, including
        # id2, whose only problem was its file move, not its database write.
        assert result["rejected"] == [str(id1), str(id2), str(id3)]
        assert result["move_failed"] == [{"image_id": str(id2), "error": "file locked"}]
        assert result["failed"] == []
        assert mock_repo.commit.await_count == 3
        assert mock_repo.rollback.await_count == 0


class TestListClustersPagination:
    """list_clusters builds the full union-find, sorts clusters by tightest edge, and returns
    one cursor-delimited page. mock_repo returns raw tmp_duplicates rows."""

    def _row(self, id1, id2, distance, status1="pending", status2="pending"):
        # matches get_tier_candidate_rows' tuple shape:
        # (image_id1, filename1, status1, image_id2, filename2, status2, distance, match_source,
        #  distance_source)
        return (id1, f"{id1}.jpg", status1, id2, f"{id2}.jpg", status2, distance, "clip", "clip")

    async def _setup(self, service, mock_repo, rows):
        mock_repo.get_tier_candidate_rows.return_value = rows
        mock_repo.get_ocr_texts.return_value = {}

    async def test_distance_source_threaded_through_to_edges(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        await self._setup(service, mock_repo, [
            (a1, f"{a1}.jpg", "pending", a2, f"{a2}.jpg", "pending", 0.03, "cross_corpus", "ocr_text"),
        ])
        page = await service.list_clusters("tier_a", limit=10)
        assert page["items"][0]["edges"][0]["distance_source"] == "ocr_text"

    async def test_pending_members_listed_before_active(self, service, mock_repo):
        a1, a2, a3 = (f"00000000-0000-0000-0000-0000000000a{i}" for i in (1, 2, 3))
        # a1 (active) has the tightest edge, but pending members must still come first.
        await self._setup(service, mock_repo, [
            self._row(a1, a2, 0.001, status1="active", status2="pending"),
            self._row(a2, a3, 0.02, status1="pending", status2="pending"),
        ])
        page = await service.list_clusters("tier_a", limit=10)
        statuses = [m["status"] for m in page["items"][0]["members"]]
        assert statuses == ["pending", "pending", "active"]

    async def test_orders_clusters_by_tightest_edge_and_paginates(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        b1, b2 = "00000000-0000-0000-0000-0000000000b1", "00000000-0000-0000-0000-0000000000b2"
        c1, c2 = "00000000-0000-0000-0000-0000000000c1", "00000000-0000-0000-0000-0000000000c2"
        rows = [
            self._row(b1, b2, 0.20),
            self._row(a1, a2, 0.05),   # tightest -> first
            self._row(c1, c2, 0.30),
        ]
        await self._setup(service, mock_repo, rows)

        page1 = await service.list_clusters("tier_b", limit=2)
        assert [e["distance"] for c in page1["items"] for e in c["edges"]] == [0.05, 0.20]
        assert page1["has_next"] is True
        assert page1["next_cursor"] is not None
        assert "_sort_key" not in page1["items"][0]

        page2 = await service.list_clusters("tier_b", cursor=page1["next_cursor"], limit=2)
        assert [e["distance"] for c in page2["items"] for e in c["edges"]] == [0.30]
        assert page2["has_next"] is False
        assert page2["next_cursor"] is None

    async def test_blank_and_malformed_cursor_start_from_beginning(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        await self._setup(service, mock_repo, [self._row(a1, a2, 0.05)])
        for bad in ("", "   ", "not-a-cursor", "abc|def", "0.1|"):
            page = await service.list_clusters("tier_b", cursor=bad, limit=10)
            assert len(page["items"]) == 1

    async def test_cursor_preserves_distances_beyond_six_decimals(self, service, mock_repo):
        # Two clusters whose min_distance differ only ~9th decimal. A fixed-precision cursor
        # would collapse them and the strict ">" filter would drop the second one forever.
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        b1, b2 = "00000000-0000-0000-0000-0000000000b1", "00000000-0000-0000-0000-0000000000b2"
        rows = [
            self._row(a1, a2, 0.12345678),
            self._row(b1, b2, 0.12345679),
        ]
        await self._setup(service, mock_repo, rows)

        page1 = await service.list_clusters("tier_b", limit=1)
        assert [e["distance"] for c in page1["items"] for e in c["edges"]] == [0.12345678]
        assert page1["has_next"] is True

        page2 = await service.list_clusters("tier_b", cursor=page1["next_cursor"], limit=1)
        assert [e["distance"] for c in page2["items"] for e in c["edges"]] == [0.12345679]
        assert page2["has_next"] is False
        assert page2["next_cursor"] is None

    async def test_exactly_limit_remaining_has_no_next(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        b1, b2 = "00000000-0000-0000-0000-0000000000b1", "00000000-0000-0000-0000-0000000000b2"
        c1, c2 = "00000000-0000-0000-0000-0000000000c1", "00000000-0000-0000-0000-0000000000c2"
        rows = [
            self._row(a1, a2, 0.05),
            self._row(b1, b2, 0.20),
            self._row(c1, c2, 0.30),
        ]
        await self._setup(service, mock_repo, rows)

        # First page consumes one cluster; exactly `limit` (2) remain after the cursor filter.
        page1 = await service.list_clusters("tier_b", limit=1)
        page2 = await service.list_clusters("tier_b", cursor=page1["next_cursor"], limit=2)
        assert [e["distance"] for c in page2["items"] for e in c["edges"]] == [0.20, 0.30]
        assert page2["has_next"] is False
        assert page2["next_cursor"] is None

    async def test_empty_queue(self, service, mock_repo):
        await self._setup(service, mock_repo, [])
        page = await service.list_clusters("tier_b", limit=10)
        assert page == {"items": [], "next_cursor": None, "has_next": False}

    async def test_text_heavy_flag_reflects_repo_result(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        await self._setup(service, mock_repo, [self._row(a1, a2, 0.05)])
        mock_repo.get_text_heavy_ids.return_value = {a1}

        page = await service.list_clusters("tier_b", limit=10)

        members = {m["image_id"]: m["text_heavy"] for m in page["items"][0]["members"]}
        assert members == {a1: True, a2: False}
        assert set(mock_repo.get_text_heavy_ids.call_args.args[0]) == {a1, a2}

    async def test_passes_ocr_thresholds_from_settings(self, service, mock_repo):
        a1, a2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
        await self._setup(service, mock_repo, [self._row(a1, a2, 0.05)])
        await service.list_clusters("tier_b", limit=10)
        kwargs = mock_repo.get_ocr_texts.call_args.kwargs
        args = mock_repo.get_ocr_texts.call_args.args
        expected = (settings.OCR.CONFIDENCE_MIN, settings.OCR.LANG_SCORE_MIN)
        # confidence_min, lang_score_min passed positionally after image_ids (or by keyword)
        assert args[1:] == expected or (
            kwargs.get("confidence_min"), kwargs.get("lang_score_min")
        ) == expected


class TestUndoRejectAfterMoveFailure:
    async def test_undo_reject_is_safe_after_a_move_failure(self, service, mock_repo):
        # A move_failed reject leaves the DB durably "rejected" but the file never actually
        # moved to rejected/ -- undo_reject()'s own precondition (status == "rejected") already
        # matches that state, and image_store.move_from_rejected() is a no-op when the file
        # isn't where it expects it, so undoing is safe without any change to undo_reject()
        # itself. This test lets the real image_store.move_from_rejected run (not mocked) to
        # prove that against Backend/tests/conftest.py's BASE_PATH=/tmp/test_images, where the
        # file in question was never actually created.
        image_id = uuid.uuid4()
        mock_repo.undo_reject.return_value = "file-that-was-never-moved.jpg"

        result = await service.undo_reject(image_id)

        assert result == {"image_id": str(image_id), "status": "pending"}
        mock_repo.undo_reject.assert_awaited_once_with(image_id)


class TestUndoRejectUnsafePath:
    async def test_an_unsafe_file_name_does_not_fail_the_undo(self, service, mock_repo):
        image_id = uuid.uuid4()
        mock_repo.undo_reject.return_value = "../../etc/passwd"

        result = await service.undo_reject(image_id)

        assert result == {"image_id": str(image_id), "status": "pending"}


class TestGetRunStatus:
    async def test_no_tier_stage_returns_none_progress(self, service, mock_repo, mock_bulks):
        import uuid
        from types import SimpleNamespace
        run = SimpleNamespace(id=uuid.uuid4(), name="b", status="open", stage="hash_dedup", stats={},
                              created_at="t", completed_at=None)
        mock_bulks.get.return_value = run

        status = await service.get_run_status(run.id)

        assert status["tier_remaining"] is None
        assert status["blocked_total"] is None
        mock_repo.get_review_progress.assert_not_called()

    async def test_tier_a_review_computes_tier_a_remaining(self, service, mock_repo, mock_bulks):
        import uuid
        from types import SimpleNamespace
        run = SimpleNamespace(id=uuid.uuid4(), name="b", status="open", stage="tier_a_review", stats={},
                              created_at="t", completed_at=None)
        mock_bulks.get.return_value = run
        mock_repo.get_review_progress.return_value = (7, 9)

        status = await service.get_run_status(run.id)

        assert status["tier_remaining"] == 7
        assert status["blocked_total"] == 9
        mock_repo.get_review_progress.assert_awaited_once()
        # Continues the progress-visibility branch's final-review precedent (its own Finding #2):
        # assert the FULL call-args tuple (current_tier + all 4 band bounds), derived from the
        # real _tier_band(), not hardcoded -- a transposed (low, high) or a tier_a/tier_b band
        # mix-up would otherwise pass undetected.
        tier_a_low, tier_a_high = _tier_band("tier_a")
        tier_b_low, tier_b_high = _tier_band("tier_b")
        assert mock_repo.get_review_progress.call_args.args[1:] == (
            "tier_a", tier_a_low, tier_a_high, tier_b_low, tier_b_high)

    async def test_blocked_total_reflects_repo_result(self, service, mock_repo, mock_bulks):
        # Renamed from test_blocked_total_unions_both_tiers: the union-across-both-tiers
        # arithmetic now lives entirely inside get_review_progress's own SQL (see its integration
        # test test_get_review_progress_blocked_total_dedupes_a_subject_open_in_both_tiers in
        # tests/integration/test_ingestion_review_progress.py) -- this unit test, being fully
        # mocked, can only confirm the service passes the repo's tuple through unchanged, not
        # that the union itself is correct; that correctness now belongs to the integration test.
        import uuid
        from types import SimpleNamespace
        run = SimpleNamespace(id=uuid.uuid4(), name="b", status="open", stage="tier_b_review", stats={},
                              created_at="t", completed_at=None)
        mock_bulks.get.return_value = run
        mock_repo.get_review_progress.return_value = (3, 5)

        status = await service.get_run_status(run.id)

        assert status["tier_remaining"] == 3
        assert status["blocked_total"] == 5
        tier_a_low, tier_a_high = _tier_band("tier_a")
        tier_b_low, tier_b_high = _tier_band("tier_b")
        assert mock_repo.get_review_progress.call_args.args[1:] == (
            "tier_b", tier_a_low, tier_a_high, tier_b_low, tier_b_high)

    async def test_promoted_stage_still_computes_tier_b_remaining(self, service, mock_repo, mock_bulks):
        import uuid
        from types import SimpleNamespace
        run = SimpleNamespace(id=uuid.uuid4(), name="b", status="open", stage="promoted", stats={},
                              created_at="t", completed_at=None)
        mock_bulks.get.return_value = run
        mock_repo.get_review_progress.return_value = (0, 0)

        status = await service.get_run_status(run.id)

        assert status["tier_remaining"] == 0
        tier_a_low, tier_a_high = _tier_band("tier_a")
        tier_b_low, tier_b_high = _tier_band("tier_b")
        assert mock_repo.get_review_progress.call_args.args[1:] == (
            "tier_b", tier_a_low, tier_a_high, tier_b_low, tier_b_high)


class TestGetRunStatusFromTheBulk:
    def _bulk(self, status, stage="tier_a_review"):
        return SimpleNamespace(id=uuid.uuid4(), name="the name", status=status, stage=stage, stats={"n": 1},
                               created_at="c", completed_at="d")

    @pytest.mark.parametrize("bulk_status,wire", [
        ("open", "started"), ("completed", "completed"), ("aborted", "aborted"), ("merged", "completed")])
    async def test_status_is_mapped_for_wire_compatibility(self, service, mock_repo, mock_bulks, bulk_status, wire):
        bulk = self._bulk(bulk_status)
        mock_bulks.get.return_value = bulk
        mock_repo.get_review_progress.return_value = (1, 2)

        status = await service.get_run_status(bulk.id)

        assert status == {
            "run_id": str(bulk.id), "bulk_name": "the name", "status": wire, "stage": "tier_a_review",
            "stats": {"n": 1}, "tier_remaining": 1, "blocked_total": 2, "created_at": "c", "completed_at": "d"}

    async def test_without_an_id_the_only_open_bulk_is_used(self, service, mock_repo, mock_bulks):
        bulk = self._bulk("open", stage="format_validation")
        mock_bulks.resolve.return_value = bulk

        status = await service.get_run_status()

        assert status["run_id"] == str(bulk.id) and status["tier_remaining"] is None
        mock_bulks.get.assert_not_awaited()

    async def test_an_unknown_bulk_is_404(self, service, mock_bulks):
        from fastapi import HTTPException
        mock_bulks.get.return_value = None
        with pytest.raises(HTTPException) as err:
            await service.get_run_status(uuid.uuid4())
        assert err.value.status_code == 404


class TestBulkResolutionMapping:
    @pytest.mark.parametrize("code,status,detail", [
        ("no_open_bulk", 404, None), ("unknown_bulk", 404, None),
        ("bulk_required", 409, "bulk_required"), ("not_open", 409, None),
        ("busy", 409, None), ("not_ready", 409, None)])
    async def test_codes_map_to_http(self, service, mock_bulks, code, status, detail):
        from fastapi import HTTPException
        from repository.ingestion_bulks import BulkResolutionError
        mock_bulks.resolve.side_effect = BulkResolutionError(code, f"{code} message")

        with pytest.raises(HTTPException) as err:
            await service.list_pending()

        assert err.value.status_code == status
        assert err.value.detail == (detail or f"{code} message")

    async def test_resolve_checks_a_given_bulk_but_does_not_restrict_decisions(self, service, mock_repo, mock_bulks):
        bulk_id = uuid.uuid4()
        mock_repo.mark_reviewed.return_value = None

        with patch("Backend.app.services.ingestion_service.record_decision"):
            result = await service.resolve("tier_a", [{"image_id": uuid.uuid4(), "decision": "keep"}], batch_id=bulk_id)

        mock_bulks.resolve.assert_awaited_once_with(bulk_id)
        assert len(result["kept"]) == 1