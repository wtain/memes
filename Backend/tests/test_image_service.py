"""
Unit tests for ImageService.get_similar, mocking ImageRepository directly.

Regression coverage for the description-mode dispatch branch: prior to this
file, no test exercised ImageService.get_similar's actual branching logic
(choosing get_similar_by_description vs get_similar, and the two distinct
404s) - test_images_endpoints.py mocks ImageService wholesale, and the
integration tests call ImageRepository directly, never through the service.
"""
import base64
import uuid
import pytest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi import HTTPException

from Backend.app.services.abuse import current_guest
from Backend.app.services import image_service as image_service_module
from Backend.app.services.image_service import ImageService


@pytest.fixture
def mock_repo():
    return AsyncMock()


@pytest.fixture
def mock_decision_repo():
    return AsyncMock()


@pytest.fixture
def mock_ocr_lemmas_repo():
    return AsyncMock()


@pytest.fixture
def service(mock_repo, mock_decision_repo, mock_ocr_lemmas_repo):
    return ImageService(mock_repo, mock_decision_repo, mock_ocr_lemmas_repo)


class TestGetSimilarRecord:
    @pytest.fixture
    def wired(self, service, mock_repo, monkeypatch):
        mock_repo.get_embedding.return_value = [0.1, 0.2, 0.3]
        mock_repo.get_similar.return_value = [("image-2", 0.05, "second.png", False)]
        self.impressions = AsyncMock()
        monkeypatch.setattr("Backend.app.services.image_service.record_impressions", self.impressions)
        return service

    async def test_record_false_records_no_impressions(self, wired):
        result = await wired.get_similar("image-1", limit=5, source="image", record=False)
        self.impressions.assert_not_called()
        assert [item.id for item in result.items] == ["image-2"]

    async def test_default_still_records_similar_impressions(self, wired):
        await wired.get_similar("image-1", limit=5, source="image")
        self.impressions.assert_awaited_once()
        assert self.impressions.await_args.args[1:] == ("similar", ["image-2"])


class TestGetSimilarImageMode:
    async def test_raises_404_when_no_embedding(self, service, mock_repo):
        mock_repo.get_embedding.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await service.get_similar("image-1", limit=10, source="image")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "No embedding found for this image"
        mock_repo.get_similar.assert_not_called()
        mock_repo.get_similar_by_description.assert_not_called()

    async def test_happy_path_calls_repo_get_similar(self, service, mock_repo):
        # A real list[float], not a MagicMock -- pgvector's SQLAlchemy VECTOR type
        # (result_processor in pgvector/sqlalchemy/vector.py) returns embeddings as
        # plain list[float] as of pgvector 0.5.0, not a numpy array. A MagicMock with
        # a stubbed .tolist() previously masked a real AttributeError here (repo
        # get_embedding() -- no .tolist() attribute on a plain list).
        embedding = [0.1, 0.2, 0.3]
        mock_repo.get_embedding.return_value = embedding
        mock_repo.get_similar.return_value = [
            ("image-2", 0.05, "second.png", False),
            ("image-3", 0.12, "third.png", True),
        ]

        result = await service.get_similar("image-1", limit=5, source="image")

        mock_repo.get_similar.assert_awaited_once_with("image-1", [0.1, 0.2, 0.3], limit=5)
        mock_repo.get_similar_by_description.assert_not_called()
        mock_repo.has_description_embedding.assert_not_called()

        assert [item.id for item in result.items] == ["image-2", "image-3"]
        assert [item.cosineDistance for item in result.items] == [0.05, 0.12]


class TestGetSimilarDescriptionMode:
    async def test_raises_404_when_no_description_embedding(self, service, mock_repo):
        mock_repo.has_description_embedding.return_value = False

        with pytest.raises(HTTPException) as exc_info:
            await service.get_similar("image-1", limit=10, source="description")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "No description embedding found for this image"
        mock_repo.get_similar_by_description.assert_not_called()

    async def test_404_detail_differs_from_image_mode(self, service, mock_repo):
        mock_repo.has_description_embedding.return_value = False
        mock_repo.get_embedding.return_value = None

        with pytest.raises(HTTPException) as description_exc:
            await service.get_similar("image-1", limit=10, source="description")

        with pytest.raises(HTTPException) as image_exc:
            await service.get_similar("image-1", limit=10, source="image")

        assert description_exc.value.detail != image_exc.value.detail

    async def test_happy_path_calls_repo_get_similar_by_description(self, service, mock_repo):
        mock_repo.has_description_embedding.return_value = True
        mock_repo.get_similar_by_description.return_value = [
            ("image-4", 0.02, "fourth.png", False),
        ]

        result = await service.get_similar("image-1", limit=7, source="description")

        mock_repo.get_similar_by_description.assert_awaited_once_with("image-1", limit=7)
        mock_repo.get_similar.assert_not_called()
        mock_repo.get_embedding.assert_not_called()

        assert [item.id for item in result.items] == ["image-4"]
        assert [item.cosineDistance for item in result.items] == [0.02]


class TestGetSimilarDescriptionNoteMode:
    async def test_raises_404_when_no_note_embedding(self, service, mock_repo):
        mock_repo.get_description_note_embedding.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await service.get_similar("image-1", limit=10, source="description_note")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "No description note embedding found for this image"
        mock_repo.get_similar_by_note.assert_not_called()

    async def test_happy_path_calls_repo_get_similar_by_note(self, service, mock_repo):
        embedding = [0.1, 0.2, 0.3]
        mock_repo.get_description_note_embedding.return_value = embedding
        mock_repo.get_similar_by_note.return_value = [
            ("image-2", 0.02, "second.png", False),
        ]

        result = await service.get_similar("image-1", limit=5, source="description_note")

        mock_repo.get_similar_by_note.assert_awaited_once_with("image-1", embedding, limit=5)
        assert [item.id for item in result.items] == ["image-2"]
        assert [item.cosineDistance for item in result.items] == [0.02]


class TestGetSimilarDescriptionAllMode:
    async def test_raises_404_when_no_text_embedding(self, service, mock_repo):
        mock_repo.has_text_embedding.return_value = False

        with pytest.raises(HTTPException) as exc_info:
            await service.get_similar("image-1", limit=10, source="description_all")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "No description or note embedding found for this image"
        mock_repo.get_similar_by_description_all.assert_not_called()

    async def test_happy_path_calls_repo_get_similar_by_description_all(self, service, mock_repo):
        mock_repo.has_text_embedding.return_value = True
        mock_repo.get_similar_by_description_all.return_value = [
            ("image-4", 0.02, "fourth.png", False),
        ]

        result = await service.get_similar("image-1", limit=7, source="description_all")

        mock_repo.get_similar_by_description_all.assert_awaited_once_with("image-1", limit=7)
        assert [item.id for item in result.items] == ["image-4"]
        assert [item.cosineDistance for item in result.items] == [0.02]


class TestGetDescriptionsFeedback:
    async def test_feedback_is_none_when_no_row(self, service, mock_repo):
        mock_repo.get_descriptions.return_value = [
            ("general_description", "A cat.", "llava", datetime(2026, 7, 19, 12, 0, 0), None),
        ]

        result = await service.get_descriptions("image-1")

        assert result[0].feedback is None

    async def test_feedback_approved_maps_to_string(self, service, mock_repo):
        mock_repo.get_descriptions.return_value = [
            ("general_description", "A cat.", "llava", datetime(2026, 7, 19, 12, 0, 0), True),
        ]

        result = await service.get_descriptions("image-1")

        assert result[0].feedback == "approved"

    async def test_feedback_rejected_maps_to_string(self, service, mock_repo):
        mock_repo.get_descriptions.return_value = [
            ("general_description", "A cat.", "llava", datetime(2026, 7, 19, 12, 0, 0), False),
        ]

        result = await service.get_descriptions("image-1")

        assert result[0].feedback == "rejected"


class TestApproveDescriptionFeedback:
    async def test_raises_404_when_description_missing(self, service, mock_repo):
        mock_repo.get_description_id.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await service.approve_description_feedback("image-1", "unknown_prompt")

        assert exc_info.value.status_code == 404
        mock_repo.set_description_feedback.assert_not_called()

    async def test_approve_when_no_prior_feedback_sets_approved(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = None

        result = await service.approve_description_feedback("image-1", "general_description")

        mock_repo.set_description_feedback.assert_awaited_once_with("desc-uuid-1", True)
        mock_repo.clear_description_feedback.assert_not_called()
        assert result == "approved"

    async def test_approve_when_already_approved_clears(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = True

        result = await service.approve_description_feedback("image-1", "general_description")

        mock_repo.clear_description_feedback.assert_awaited_once_with("desc-uuid-1")
        mock_repo.set_description_feedback.assert_not_called()
        assert result is None

    async def test_approve_when_currently_rejected_switches(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = False

        result = await service.approve_description_feedback("image-1", "general_description")

        mock_repo.set_description_feedback.assert_awaited_once_with("desc-uuid-1", True)
        assert result == "approved"


class TestRejectDescriptionFeedback:
    async def test_raises_404_when_description_missing(self, service, mock_repo):
        mock_repo.get_description_id.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await service.reject_description_feedback("image-1", "unknown_prompt")

        assert exc_info.value.status_code == 404

    async def test_reject_when_no_prior_feedback_sets_rejected(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = None

        result = await service.reject_description_feedback("image-1", "general_description")

        mock_repo.set_description_feedback.assert_awaited_once_with("desc-uuid-1", False)
        assert result == "rejected"

    async def test_reject_when_already_rejected_clears(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = False

        result = await service.reject_description_feedback("image-1", "general_description")

        mock_repo.clear_description_feedback.assert_awaited_once_with("desc-uuid-1")
        mock_repo.set_description_feedback.assert_not_called()
        assert result is None

    async def test_reject_when_currently_approved_switches(self, service, mock_repo):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = True

        result = await service.reject_description_feedback("image-1", "general_description")

        mock_repo.set_description_feedback.assert_awaited_once_with("desc-uuid-1", False)
        assert result == "rejected"


class TestGetDuplicatesClusteredPagination:
    """
    Regression coverage for the compound-cursor fix: pagination for
    /api/images/duplicates used to cursor on cluster_id alone. When a
    cluster's members straddled the page's `limit` row cutoff, the
    remaining members were permanently skipped - the next page's filter
    (cluster_id > last_seen_cluster_id) excludes same-cluster rows outright.

    Here cluster 1 has 3 members (A, B, C) and cluster 2 has 1 member (D),
    with limit=2 so cluster 1 alone straddles the boundary. The fake repo
    below mirrors the real ImageRepository.get_duplicates_clustered's
    keyset filter (`tuple_(cluster_id, image_id) > cursor`) so the test
    exercises the same cursor semantics the service now relies on.
    """

    IMAGE_A = uuid.UUID("00000000-0000-0000-0000-000000000001")
    IMAGE_B = uuid.UUID("00000000-0000-0000-0000-000000000002")
    IMAGE_C = uuid.UUID("00000000-0000-0000-0000-000000000003")
    IMAGE_D = uuid.UUID("00000000-0000-0000-0000-000000000004")

    @staticmethod
    def _make_fake_rows():
        now = datetime(2026, 8, 10, 12, 0, 0)
        return [
            (TestGetDuplicatesClusteredPagination.IMAGE_A, "a.jpg", now, 1, False),
            (TestGetDuplicatesClusteredPagination.IMAGE_B, "b.jpg", now, 1, False),
            (TestGetDuplicatesClusteredPagination.IMAGE_C, "c.jpg", now, 1, False),
            (TestGetDuplicatesClusteredPagination.IMAGE_D, "d.jpg", now, 2, False),
        ]

    def _wire_fake_repo(self, mock_repo):
        full_rows = self._make_fake_rows()

        async def fake_get_duplicates_clustered(cursor_cluster_id, cursor_image_id, limit):
            if cursor_cluster_id is not None and cursor_image_id is not None:
                cursor = (cursor_cluster_id, cursor_image_id)
                rows = [r for r in full_rows if (r[3], r[0]) > cursor]
            else:
                rows = list(full_rows)
            return rows[: limit + 1]

        mock_repo.get_duplicates_clustered.side_effect = fake_get_duplicates_clustered
        mock_repo.get_texts.return_value = []
        mock_repo.get_tags.return_value = []

    async def test_split_cluster_members_all_appear_exactly_once_across_pages(self, service, mock_repo):
        self._wire_fake_repo(mock_repo)

        page1 = await service.get_duplicates_clustered(cursor=None, limit=2, threshold=0.2)
        assert [item.id for item in page1.items] == [str(self.IMAGE_A), str(self.IMAGE_B)]
        assert page1.hasNext is True
        assert page1.nextCursor is not None

        page2 = await service.get_duplicates_clustered(cursor=page1.nextCursor, limit=2, threshold=0.2)

        all_ids = [item.id for item in page1.items] + [item.id for item in page2.items]

        # Nothing dropped, nothing duplicated: cluster 1's 3 members (A, B, C)
        # plus cluster 2's 1 member (D), each exactly once.
        assert sorted(all_ids) == sorted(
            [str(self.IMAGE_A), str(self.IMAGE_B), str(self.IMAGE_C), str(self.IMAGE_D)]
        )
        assert len(all_ids) == len(set(all_ids))

        # Specifically: C (the tail of the split cluster) must not have been
        # skipped - this is the exact row the old cluster_id-only cursor lost.
        assert str(self.IMAGE_C) in all_ids
        assert page2.hasNext is False

    async def test_no_cursor_and_malformed_cursor_both_start_from_beginning(self, service, mock_repo):
        self._wire_fake_repo(mock_repo)

        result_no_cursor = await service.get_duplicates_clustered(cursor=None, limit=2, threshold=0.2)
        result_bad_cursor = await service.get_duplicates_clustered(cursor="not-a-valid-cursor", limit=2, threshold=0.2)

        assert [item.id for item in result_no_cursor.items] == [item.id for item in result_bad_cursor.items]

    def _wire_fake_repo_backward(self, mock_repo):
        full_rows = self._make_fake_rows()  # A,B,C in cluster 1; D in cluster 2

        async def fake_get_duplicates_clustered_before(cursor_cluster_id, cursor_image_id, limit):
            if cursor_cluster_id is not None and cursor_image_id is not None:
                cursor = (cursor_cluster_id, cursor_image_id)
                rows = [r for r in full_rows if (r[3], r[0]) < cursor]
            else:
                rows = list(full_rows)
            rows_desc = sorted(rows, key=lambda r: (r[3], r[0]), reverse=True)
            return rows_desc[: limit + 1]

        mock_repo.get_duplicates_clustered_before.side_effect = fake_get_duplicates_clustered_before
        mock_repo.get_texts.return_value = []
        mock_repo.get_tags.return_value = []

    async def test_backward_fetch_returns_items_before_cursor_in_ascending_order(self, service, mock_repo):
        self._wire_fake_repo_backward(mock_repo)
        cursor = service._encode_cluster_cursor(2, self.IMAGE_D)  # anchor: right after D

        page = await service.get_duplicates_clustered(cursor=cursor, limit=2, threshold=0.2, direction="backward")

        # limit=2 takes the 2 rows immediately before D in descending order (C, B),
        # reversed back to ascending for the response.
        assert [item.id for item in page.items] == [str(self.IMAGE_B), str(self.IMAGE_C)]
        # Forward continuation from this backward page must be the cursor we anchored on.
        assert page.nextCursor == cursor
        assert page.hasNext is True
        # One more row (A) exists before this page, so previousCursor must be set.
        assert page.previousCursor is not None

    async def test_backward_fetch_at_true_beginning_has_no_previous_cursor(self, service, mock_repo):
        self._wire_fake_repo_backward(mock_repo)
        cursor = service._encode_cluster_cursor(1, self.IMAGE_B)  # anchor: right after B

        page = await service.get_duplicates_clustered(cursor=cursor, limit=5, threshold=0.2, direction="backward")

        assert [item.id for item in page.items] == [str(self.IMAGE_A)]
        assert page.previousCursor is None  # nothing before A

    async def test_backward_fetch_with_no_earlier_items_returns_empty(self, service, mock_repo):
        self._wire_fake_repo_backward(mock_repo)
        cursor = service._encode_cluster_cursor(1, self.IMAGE_A)  # anchor: right before A, nothing earlier

        page = await service.get_duplicates_clustered(cursor=cursor, limit=5, threshold=0.2, direction="backward")

        assert page.items == []
        assert page.previousCursor is None

    async def test_backward_fetch_with_no_cursor_has_no_next_cursor(self, service, mock_repo):
        # direction="backward" with cursor=None has no real anchor to resume
        # forward from - hasNext=True with nextCursor=None would let a caller
        # that trusts hasNext loop on the same page forever.
        self._wire_fake_repo_backward(mock_repo)

        page = await service.get_duplicates_clustered(cursor=None, limit=5, threshold=0.2, direction="backward")

        assert page.hasNext is False
        assert page.nextCursor is None
        # With no real anchor, there's nothing that exists "before the start" -- the response
        # must be empty, matching backend_api.md's documented contract. The fake repo above
        # would happily return the tail of the corpus if the service still queried it with no
        # cursor filter, so this also guards against that regression.
        assert page.items == []
        mock_repo.get_duplicates_clustered_before.assert_not_called()


class TestDismissCluster:
    async def test_dismiss_generates_all_pairs_for_current_members(self, service, mock_repo, mock_decision_repo):
        a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b, c]

        pairs = await service.dismiss_cluster(141)

        mock_repo.get_cluster_member_ids.assert_awaited_once_with(141)
        assert sorted(pairs) == sorted([(a, b), (a, c), (b, c)])
        mock_decision_repo.record_decisions_bulk.assert_awaited_once()
        recorded = mock_decision_repo.record_decisions_bulk.call_args.args[0]
        assert sorted(recorded) == sorted(pairs)

    async def test_dismiss_raises_404_for_unknown_cluster(self, service, mock_repo):
        mock_repo.get_cluster_member_ids.return_value = []

        with pytest.raises(HTTPException) as exc_info:
            await service.dismiss_cluster(999)

        assert exc_info.value.status_code == 404


class TestUndoDismiss:
    async def test_undo_delegates_to_repository(self, service, mock_decision_repo):
        pairs = [(uuid.uuid4(), uuid.uuid4())]

        await service.undo_dismiss(pairs)

        mock_decision_repo.delete_decisions.assert_awaited_once_with(pairs)


class TestListDuplicateDecisions:
    async def test_list_delegates_to_repository(self, service, mock_decision_repo):
        mock_decision_repo.list_recent.return_value = ([], 0)

        result = await service.list_duplicate_decisions(limit=10, offset=5)

        mock_decision_repo.list_recent.assert_awaited_once_with(10, 5)
        assert result == ([], 0)


class TestDescriptionNoteService:
    async def test_set_description_note_saves_stripped_text(self, service, mock_repo):
        await service.set_description_note("image-1", "  a cat wearing a hat  ")

        mock_repo.set_description_note.assert_awaited_once_with("image-1", "a cat wearing a hat")
        mock_repo.clear_description_note.assert_not_called()

    async def test_set_description_note_with_empty_text_clears_instead(self, service, mock_repo):
        await service.set_description_note("image-1", "   ")

        mock_repo.clear_description_note.assert_awaited_once_with("image-1")
        mock_repo.set_description_note.assert_not_called()

    async def test_clear_description_note_delegates_to_repo(self, service, mock_repo):
        await service.clear_description_note("image-1")

        mock_repo.clear_description_note.assert_awaited_once_with("image-1")

    async def test_get_meme_includes_description_note(self, service, mock_repo):
        mock_repo.get_meme_data.return_value = ("file.jpg", [], [])
        mock_repo.get_is_flagged.return_value = False
        mock_repo.get_description_note.return_value = "a cat wearing a hat"

        result = await service.get_meme("image-1")

        assert result.descriptionNote == "a cat wearing a hat"

    async def test_get_meme_leaves_the_note_and_file_name_out_for_a_guest(self, service, mock_repo):
        mock_repo.get_meme_data.return_value = ("file.jpg", ["text"], [("topic", "work")])
        mock_repo.get_is_flagged.return_value = False
        mock_repo.get_description_note.return_value = "a cat wearing a hat"
        token = current_guest.set(True)
        try:
            result = await service.get_meme("image-1")
        finally:
            current_guest.reset(token)

        assert result.descriptionNote is None
        assert (result.originalFileName, result.text, result.tags[0].name) == (None, ["text"], "work")

    async def test_get_meme_with_no_note_leaves_field_none(self, service, mock_repo):
        mock_repo.get_meme_data.return_value = ("file.jpg", [], [])
        mock_repo.get_is_flagged.return_value = False
        mock_repo.get_description_note.return_value = None

        result = await service.get_meme("image-1")

        assert result.descriptionNote is None


class TestDismissClusterSubset:
    async def test_dismiss_subset_generates_only_subset_pairs(self, service, mock_repo, mock_decision_repo):
        a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b, c]

        pairs = await service.dismiss_cluster(141, member_ids=[a, b])

        assert sorted(pairs) == sorted([(a, b)])
        mock_decision_repo.record_decisions_bulk.assert_awaited_once_with([(a, b)])

    async def test_dismiss_subset_rejects_id_not_in_cluster(self, service, mock_repo):
        a, b = uuid.uuid4(), uuid.uuid4()
        outsider = uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b]

        with pytest.raises(HTTPException) as exc_info:
            await service.dismiss_cluster(141, member_ids=[a, outsider])

        assert exc_info.value.status_code == 400

    async def test_dismiss_subset_of_one_is_rejected(self, service, mock_repo):
        a, b = uuid.uuid4(), uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b]

        with pytest.raises(HTTPException) as exc_info:
            await service.dismiss_cluster(141, member_ids=[a])

        assert exc_info.value.status_code == 400

    async def test_dismiss_subset_dedupes_repeated_ids_before_pairing(self, service, mock_repo, mock_decision_repo):
        # A repeated id in member_ids (e.g. [a, b, a]) must not produce a self-pair (a, a) --
        # duplicate_decisions has no constraint preventing that insert, so this is enforced here.
        a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b, c]

        pairs = await service.dismiss_cluster(141, member_ids=[a, b, a])

        assert sorted(pairs) == sorted([(a, b)])
        mock_decision_repo.record_decisions_bulk.assert_awaited_once_with([(a, b)])

    async def test_dismiss_subset_of_one_after_dedup_is_rejected(self, service, mock_repo):
        # [a, a] dedupes down to a single id -- must still be rejected as "need at least 2".
        a, b = uuid.uuid4(), uuid.uuid4()
        mock_repo.get_cluster_member_ids.return_value = [a, b]

        with pytest.raises(HTTPException) as exc_info:
            await service.dismiss_cluster(141, member_ids=[a, a])

        assert exc_info.value.status_code == 400


class TestMarkFlaggedReason:
    async def test_mark_flagged_passes_reason_through(self, service, mock_repo):
        image_id = uuid.uuid4()

        await service.mark_flagged(image_id, reason="duplicate_review")

        mock_repo.set_flagged.assert_awaited_once_with(image_id, True, "duplicate_review")

    async def test_mark_flagged_without_reason_passes_none(self, service, mock_repo):
        image_id = uuid.uuid4()

        await service.mark_flagged(image_id)

        mock_repo.set_flagged.assert_awaited_once_with(image_id, True, None)


class TestComicsSourceFlagGuard:
    async def test_unflag_of_comics_source_is_409_and_writes_nothing(self, service, mock_repo):
        from unittest.mock import MagicMock, patch
        mock_repo.get_flag_reason.return_value = "comics_source"
        pop_cls = MagicMock()
        with patch("Backend.app.services.image_service.PopularityRepository", pop_cls):
            with pytest.raises(HTTPException) as exc_info:
                await service.unmark_flagged(str(uuid.uuid4()))

        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == {"code": "comics_source_flag"}
        mock_repo.set_flagged.assert_not_awaited()
        pop_cls.assert_not_called()

    async def test_reflag_with_other_reason_is_409_and_writes_nothing(self, service, mock_repo):
        mock_repo.get_flag_reason.return_value = "comics_source"

        with pytest.raises(HTTPException) as exc_info:
            await service.mark_flagged(str(uuid.uuid4()), "duplicate_review")

        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == {"code": "comics_source_flag"}
        mock_repo.set_flagged.assert_not_awaited()

    async def test_reflag_without_reason_is_409(self, service, mock_repo):
        mock_repo.get_flag_reason.return_value = "comics_source"

        with pytest.raises(HTTPException) as exc_info:
            await service.mark_flagged(str(uuid.uuid4()))

        assert exc_info.value.status_code == 409
        mock_repo.set_flagged.assert_not_awaited()

    async def test_requested_comics_source_reason_is_422_and_writes_nothing(self, service, mock_repo):
        for current in (None, "comics_source", "other"):
            mock_repo.get_flag_reason.return_value = current
            mock_repo.set_flagged.reset_mock()

            with pytest.raises(HTTPException) as exc_info:
                await service.mark_flagged(str(uuid.uuid4()), "comics_source")

            assert exc_info.value.status_code == 422
            assert exc_info.value.detail == {"code": "comics_source_reserved"}
            mock_repo.set_flagged.assert_not_awaited()

    async def test_ordinary_flagged_image_still_unflags(self, service, mock_repo):
        image_id = str(uuid.uuid4())
        mock_repo.get_flag_reason.return_value = "duplicate_review"

        await service.unmark_flagged(image_id)

        mock_repo.set_flagged.assert_awaited_once_with(image_id, False)

    async def test_unflagged_image_still_flags(self, service, mock_repo):
        image_id = str(uuid.uuid4())
        mock_repo.get_flag_reason.return_value = None

        await service.mark_flagged(image_id, "duplicate_review")

        mock_repo.set_flagged.assert_awaited_once_with(image_id, True, "duplicate_review")


class TestMarkFlaggedDuplicateOf:
    @staticmethod
    async def _passthrough(session, label, call):
        return await call()

    async def test_records_absorb_with_mapped_source(self, service, mock_repo):
        from unittest.mock import MagicMock, patch
        image_id, other_id = uuid.uuid4(), uuid.uuid4()
        pop_cls = MagicMock()
        pop_cls.return_value.absorb = AsyncMock()
        with patch("Backend.app.services.image_service.PopularityRepository", pop_cls), \
                patch("Backend.app.services.image_service.guarded", self._passthrough):
            await service.mark_flagged(str(image_id), "duplicate_review", str(other_id))

        mock_repo.set_flagged.assert_awaited_once_with(str(image_id), True, "duplicate_review")
        pop_cls.return_value.absorb.assert_awaited_once_with(image_id, other_id, "cluster_review")

    async def test_invalid_combination_is_422_before_any_write(self, service, mock_repo):
        with pytest.raises(HTTPException) as exc_info:
            await service.mark_flagged(str(uuid.uuid4()), "other", str(uuid.uuid4()))

        assert exc_info.value.status_code == 422
        mock_repo.set_flagged.assert_not_awaited()

    async def test_malformed_ids_name_the_right_parameter(self, service, mock_repo):
        with pytest.raises(HTTPException) as bad_winner:
            await service.mark_flagged(str(uuid.uuid4()), "duplicate_review", "nope")
        assert "duplicateOf" in bad_winner.value.detail
        with pytest.raises(HTTPException) as bad_loser:
            await service.mark_flagged("nope", "duplicate_review", str(uuid.uuid4()))
        assert bad_loser.value.status_code == 422
        assert "duplicateOf" not in bad_loser.value.detail
        mock_repo.set_flagged.assert_not_awaited()


class TestClusterPairDetails:
    async def test_returns_every_member_pair_with_overlap_and_candidates(self, service, mock_repo, mock_ocr_lemmas_repo):
        a, b, c = sorted([uuid.uuid4(), uuid.uuid4(), uuid.uuid4()])
        mock_repo.get_cluster_member_ids.return_value = [c, a, b]
        mock_ocr_lemmas_repo.get_pairwise_overlap_coefficients.return_value = {(a, b): 0.5}
        mock_repo.get_cluster_pair_candidates.return_value = {
            (a, b): [(0.03, "clip"), (0.08, "ocr_text")],
        }

        result = await service.get_cluster_pair_details(141)

        mock_ocr_lemmas_repo.get_pairwise_overlap_coefficients.assert_awaited_once_with([c, a, b])
        mock_repo.get_cluster_pair_candidates.assert_awaited_once_with([c, a, b])
        assert result.capped is False
        assert [(p.image_id1, p.image_id2) for p in result.pairs] == [(a, b), (a, c), (b, c)]
        assert result.pairs[0].overlap == 0.5
        assert result.pairs[0].candidates == [(0.03, "clip"), (0.08, "ocr_text")]
        # No lemmas and no tmp_duplicates row: still returned, with nothing to show.
        assert result.pairs[1].overlap is None
        assert result.pairs[1].candidates == []

    async def test_skips_computation_above_the_member_cap(self, service, mock_repo, mock_ocr_lemmas_repo):
        from Backend.app.services.image_service import SIMILARITY_MEMBER_CAP
        mock_repo.get_cluster_member_ids.return_value = [uuid.uuid4() for _ in range(SIMILARITY_MEMBER_CAP + 1)]

        result = await service.get_cluster_pair_details(141)

        mock_ocr_lemmas_repo.get_pairwise_overlap_coefficients.assert_not_awaited()
        mock_repo.get_cluster_pair_candidates.assert_not_awaited()
        assert result.pairs == []
        assert result.capped is True

    async def test_exactly_at_the_cap_still_returns_pairs(self, service, mock_repo, mock_ocr_lemmas_repo):
        from Backend.app.services.image_service import SIMILARITY_MEMBER_CAP
        mock_repo.get_cluster_member_ids.return_value = [uuid.uuid4() for _ in range(SIMILARITY_MEMBER_CAP)]
        mock_ocr_lemmas_repo.get_pairwise_overlap_coefficients.return_value = {}
        mock_repo.get_cluster_pair_candidates.return_value = {}

        result = await service.get_cluster_pair_details(141)

        assert result.capped is False
        assert len(result.pairs) == SIMILARITY_MEMBER_CAP * (SIMILARITY_MEMBER_CAP - 1) // 2

    async def test_single_member_cluster_has_no_pairs(self, service, mock_repo, mock_ocr_lemmas_repo):
        mock_repo.get_cluster_member_ids.return_value = [uuid.uuid4()]
        mock_ocr_lemmas_repo.get_pairwise_overlap_coefficients.return_value = {}
        mock_repo.get_cluster_pair_candidates.return_value = {}

        result = await service.get_cluster_pair_details(141)

        assert result.pairs == []
        assert result.capped is False


class TestFeedbackChangeDeletesDescriptionTags:
    """Ollama tags are unioned across an image's descriptions and carry no per-description
    provenance, so any feedback change drops them and the next description_tags run rebuilds
    them from the non-rejected descriptions (task 149)."""

    @pytest.mark.parametrize("prior, method", [
        (None, "approve_description_feedback"),    # set approved
        (True, "approve_description_feedback"),    # clear
        (False, "approve_description_feedback"),   # reject -> approve
        (None, "reject_description_feedback"),     # set rejected
        (False, "reject_description_feedback"),    # clear
        (True, "reject_description_feedback"),     # approve -> reject
    ])
    async def test_every_feedback_change_deletes_the_images_description_tags(
        self, service, mock_repo, prior, method
    ):
        mock_repo.get_description_id.return_value = "desc-uuid-1"
        mock_repo.get_description_feedback.return_value = prior

        await getattr(service, method)("image-1", "general_description")

        mock_repo.delete_description_tags.assert_awaited_once_with("image-1")

    async def test_missing_description_deletes_nothing(self, service, mock_repo):
        mock_repo.get_description_id.return_value = None

        with pytest.raises(HTTPException):
            await service.reject_description_feedback("image-1", "unknown_prompt")

        mock_repo.delete_description_tags.assert_not_called()


class TestPaginateResponseCursor:
    def _rows(self, n):
        base = datetime(2026, 1, 1, 12, 0, 0)
        return [
            SimpleNamespace(id=uuid.UUID(int=i + 1), created_at=base.replace(minute=59 - i))
            for i in range(n)
        ]

    @staticmethod
    def _items(rows):
        return [{"id": str(r.id), "imageUrl": f"/api/images/{r.id}"} for r in rows]

    def test_cursor_points_at_last_returned_row_not_the_extra_row(self):
        rows = self._rows(4)            # limit 3 -> the repo returned limit + 1 rows
        items = self._items(rows)

        response = ImageService._paginate_response(rows, items, limit=3)

        assert response.hasNext is True
        cursor_created_at, cursor_id = ImageService._decode_cursor(response.nextCursor)
        assert cursor_id == rows[2].id          # the 3rd (last returned) row, not rows[3]
        assert cursor_created_at == rows[2].created_at

    def test_cursor_is_last_row_when_there_is_no_next_page(self):
        rows = self._rows(2)

        response = ImageService._paginate_response(rows, self._items(rows), limit=3)

        assert response.hasNext is False
        _, cursor_id = ImageService._decode_cursor(response.nextCursor)
        assert cursor_id == rows[-1].id


class TestSearchCursor:
    def test_ranked_cursor_round_trips_with_score(self):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()
        row = SimpleNamespace(id=image_id, created_at=created_at, score=1.9)

        cursor = ImageService._encode_cursor(row)
        score, decoded_created_at, decoded_id = ImageService._decode_search_cursor(cursor)

        assert (score, decoded_created_at, decoded_id) == (1.9, created_at, image_id)

    def test_recency_cursor_has_no_score(self):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()
        cursor = ImageService._encode_cursor(SimpleNamespace(id=image_id, created_at=created_at))

        assert ImageService._decode_search_cursor(cursor) == (None, created_at, image_id)
        assert ImageService._decode_search_cursor(None) == (None, None, None)

    async def test_search_passes_the_decoded_score_to_the_repository(self, service, mock_repo, monkeypatch):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()
        cursor = ImageService._encode_cursor(SimpleNamespace(id=image_id, created_at=created_at, score=0.9))
        mock_repo.search.return_value = ([], {})
        monkeypatch.setattr(ImageService, "_record_history", AsyncMock())
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        await service.search(q="cat", raw_facets=None, cursor=cursor, limit=10)

        kwargs = mock_repo.search.call_args.kwargs
        assert kwargs["cursor_score"] == 0.9
        assert kwargs["cursor_created_at"] == created_at and kwargs["cursor_id"] == image_id


class TestSearchId:
    """S6: the response carries the id of the search_history row for a real search only."""

    @pytest.fixture
    def wired(self, service, mock_repo, monkeypatch):
        mock_repo.search.return_value = ([], {})
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())
        self.history_id = uuid.uuid4()
        monkeypatch.setattr(ImageService, "_record_history", AsyncMock(return_value=self.history_id))
        return service

    async def test_a_text_search_returns_the_history_id(self, wired):
        result = await wired.search(q="cat", raw_facets=None, cursor=None, limit=10)
        assert result.searchId == str(self.history_id)

    async def test_a_facet_only_search_returns_the_history_id(self, wired):
        result = await wired.search(q=None, raw_facets="topic:work", cursor=None, limit=10)
        assert result.searchId == str(self.history_id)

    async def test_the_unfiltered_browse_feed_has_no_search_id(self, wired):
        result = await wired.search(q="  ", raw_facets=None, cursor=None, limit=10)
        assert result.searchId is None

    async def test_switch_off_means_no_search_id(self, wired, monkeypatch):
        monkeypatch.setattr("Backend.app.services.image_service.outcomes_enabled", lambda: False)
        result = await wired.search(q="cat", raw_facets=None, cursor=None, limit=10)
        assert result.searchId is None

    async def test_a_failed_history_write_means_no_search_id(self, wired, monkeypatch):
        monkeypatch.setattr(ImageService, "_record_history", AsyncMock(return_value=None))
        result = await wired.search(q="cat", raw_facets=None, cursor=None, limit=10)
        assert result.searchId is None


class TestSearchRecord:
    @pytest.fixture
    def wired(self, service, mock_repo, monkeypatch):
        mock_repo.search.return_value = ([], {})
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())
        self.history_id = uuid.uuid4()
        self.record_history = AsyncMock(return_value=self.history_id)
        monkeypatch.setattr(ImageService, "_record_history", self.record_history)
        self.impressions = AsyncMock()
        monkeypatch.setattr("Backend.app.services.image_service.record_impressions", self.impressions)
        return service

    async def test_search_with_record_false_records_nothing_and_has_no_search_id(self, wired):
        result = await wired.search(q="cat", raw_facets=None, cursor=None, limit=10, record=False)
        self.record_history.assert_not_called()
        self.impressions.assert_not_called()
        assert result.searchId is None

    async def test_search_default_still_records(self, wired):
        result = await wired.search(q="cat", raw_facets=None, cursor=None, limit=10)
        self.record_history.assert_called_once()
        self.impressions.assert_called_once()
        assert result.searchId == str(self.history_id)


class TestPopularity:
    IMAGE_ID = "550e8400-e29b-41d4-a716-446655440000"

    @pytest.mark.parametrize("popularity,flagged,expected", [
        (0, False, "discarded"), (0, True, "discarded"),
        (3, True, "flagged"), (3, False, "normal"), (1, False, "normal"),
    ])
    def test_popularity_status(self, popularity, flagged, expected):
        from Backend.app.services.image_service import popularity_status
        assert popularity_status(popularity, flagged) == expected

    def test_order_breakdown(self):
        from Backend.app.services.image_service import order_breakdown
        parts = {"own": 1, "cluster_review": 2, "agent_review": 2, "hash_in_batch": 5}
        assert order_breakdown(parts) == [
            ("own", 1), ("hash_in_batch", 5), ("agent_review", 2), ("cluster_review", 2)]

    def test_order_breakdown_own_first_even_when_smaller(self):
        from Backend.app.services.image_service import order_breakdown
        assert order_breakdown({"b": 9, "own": 1})[0] == ("own", 1)

    async def test_root_returns_cached_number_and_breakdown_rows(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_popularity.return_value = 3
        mock_repo.get_is_flagged.return_value = False
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.breakdown = AsyncMock(return_value={"own": 1, "cluster_review": 2})
            result = await service.get_popularity(self.IMAGE_ID)
        assert result.popularity == 3
        assert result.status.value == "normal"
        assert [(r.source, r.count) for r in result.breakdown] == [("own", 1), ("cluster_review", 2)]

    async def test_discarded_has_no_rows_and_skips_breakdown(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_popularity.return_value = 0
        mock_repo.get_is_flagged.return_value = True
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.breakdown = AsyncMock()
            result = await service.get_popularity(self.IMAGE_ID)
            pr.return_value.breakdown.assert_not_called()
        assert (result.popularity, result.status.value, result.breakdown) == (0, "discarded", [])

    async def test_flagged_root_status(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_popularity.return_value = 2
        mock_repo.get_is_flagged.return_value = True
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.breakdown = AsyncMock(return_value={"own": 2})
            result = await service.get_popularity(self.IMAGE_ID)
        assert result.status.value == "flagged"

    async def test_non_uuid_is_404_before_touching_repo(self, service, mock_repo):
        with pytest.raises(HTTPException) as exc_info:
            await service.get_popularity("not-a-uuid")
        assert exc_info.value.status_code == 404
        mock_repo.get_popularity.assert_not_called()

    @pytest.mark.parametrize("spelling", [
        "{550e8400-e29b-41d4-a716-446655440000}",
        "urn:uuid:550e8400-e29b-41d4-a716-446655440000",
        "550E8400E29B41D4A716446655440000",
    ])
    async def test_odd_uuid_spellings_reach_the_repo_in_canonical_form(self, service, mock_repo, spelling):
        mock_repo.get_popularity.return_value = None
        with pytest.raises(HTTPException) as exc_info:
            await service.get_popularity(spelling)
        assert exc_info.value.status_code == 404
        mock_repo.get_popularity.assert_called_once_with("550e8400-e29b-41d4-a716-446655440000")

    async def test_unknown_image_is_404(self, service, mock_repo):
        mock_repo.get_popularity.return_value = None
        with pytest.raises(HTTPException) as exc_info:
            await service.get_popularity(self.IMAGE_ID)
        assert exc_info.value.status_code == 404

    async def test_cache_differing_from_breakdown_sum_is_returned_as_stored(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_popularity.return_value = 7
        mock_repo.get_is_flagged.return_value = False
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.breakdown = AsyncMock(return_value={"own": 1, "cluster_review": 2})
            result = await service.get_popularity(self.IMAGE_ID)
        assert result.popularity == 7
        assert sum(r.count for r in result.breakdown) == 3


class TestSetPopularity:
    IMAGE_ID = "550e8400-e29b-41d4-a716-446655440000"

    def test_order_breakdown_puts_adjustment_last(self):
        from Backend.app.services.image_service import order_breakdown
        assert order_breakdown({"own": 1, "adjustment": -4, "cluster_review": 2}) == [
            ("own", 1), ("cluster_review", 2), ("adjustment", -4)]

    async def test_sets_target_then_returns_fresh_read(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_status.return_value = "active"
        mock_repo.get_popularity.return_value = 40
        mock_repo.get_is_flagged.return_value = False
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.adjust = AsyncMock()
            pr.return_value.breakdown = AsyncMock(return_value={"own": 1, "adjustment": 39})
            result = await service.set_popularity(self.IMAGE_ID, 40)
        pr.return_value.adjust.assert_awaited_once_with(uuid.UUID(self.IMAGE_ID), 40)
        assert result.popularity == 40
        assert [(r.source, r.count) for r in result.breakdown] == [("own", 1), ("adjustment", 39)]

    async def test_non_uuid_is_404_before_touching_repo(self, service, mock_repo):
        with pytest.raises(HTTPException) as exc_info:
            await service.set_popularity("not-a-uuid", 5)
        assert exc_info.value.status_code == 404
        mock_repo.get_status.assert_not_called()

    async def test_odd_uuid_spelling_reaches_repo_canonical(self, service, mock_repo):
        mock_repo.get_status.return_value = None
        with pytest.raises(HTTPException) as exc_info:
            await service.set_popularity("550E8400E29B41D4A716446655440000", 5)
        assert exc_info.value.status_code == 404
        mock_repo.get_status.assert_called_once_with("550e8400-e29b-41d4-a716-446655440000")

    async def test_missing_row_is_404(self, service, mock_repo):
        mock_repo.get_status.return_value = None
        with pytest.raises(HTTPException) as exc_info:
            await service.set_popularity(self.IMAGE_ID, 5)
        assert exc_info.value.status_code == 404

    @pytest.mark.parametrize("status", ["pending", "rejected", "cut_proposed"])
    async def test_non_active_is_409_and_nothing_adjusted(self, service, mock_repo, status):
        from unittest.mock import patch
        mock_repo.get_status.return_value = status
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.adjust = AsyncMock()
            with pytest.raises(HTTPException) as exc_info:
                await service.set_popularity(self.IMAGE_ID, 5)
            pr.return_value.adjust.assert_not_called()
        assert exc_info.value.status_code == 409

    async def test_stored_zero_is_409(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_status.return_value = "active"
        mock_repo.get_popularity.return_value = 0
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.adjust = AsyncMock()
            with pytest.raises(HTTPException) as exc_info:
                await service.set_popularity(self.IMAGE_ID, 5)
            pr.return_value.adjust.assert_not_called()
        assert exc_info.value.status_code == 409

    async def test_already_discarded_is_409(self, service, mock_repo):
        from unittest.mock import patch
        from repository.popularity import AlreadyDiscardedError
        mock_repo.get_status.return_value = "active"
        mock_repo.get_popularity.return_value = 1
        existing = SimpleNamespace(loser_image_id="a", winner_image_id="b")
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.adjust = AsyncMock(side_effect=AlreadyDiscardedError(existing))
            with pytest.raises(HTTPException) as exc_info:
                await service.set_popularity(self.IMAGE_ID, 5)
        assert exc_info.value.status_code == 409

    async def test_winner_gone_is_404(self, service, mock_repo):
        from unittest.mock import patch
        from repository.popularity import WinnerGoneError
        mock_repo.get_status.return_value = "active"
        mock_repo.get_popularity.return_value = 1
        with patch("Backend.app.services.image_service.PopularityRepository") as pr:
            pr.return_value.adjust = AsyncMock(side_effect=WinnerGoneError("gone"))
            with pytest.raises(HTTPException) as exc_info:
                await service.set_popularity(self.IMAGE_ID, 5)
        assert exc_info.value.status_code == 404

class TestTrendingCursor:
    def test_round_trips_popularity_created_at_and_id(self):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()

        cursor = ImageService._encode_trending_cursor(7, created_at, image_id)

        assert ImageService._decode_trending_cursor(cursor) == (7, created_at, image_id)

    def test_no_cursor_decodes_to_none(self):
        assert ImageService._decode_trending_cursor(None) == (None, None, None)
        assert ImageService._decode_trending_cursor("") == (None, None, None)

    def test_invalid_truncated_or_foreign_cursors_restart_at_page_one(self):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        valid = ImageService._encode_trending_cursor(7, created_at, uuid.uuid4())
        relevance = ImageService._encode_cursor(SimpleNamespace(id=uuid.uuid4(), created_at=created_at, score=1.5))
        recency = ImageService._encode_cursor(SimpleNamespace(id=uuid.uuid4(), created_at=created_at))
        for bad in ("not base64 at all!", valid[:-6], valid[:10], relevance, recency, "e30="):
            assert ImageService._decode_trending_cursor(bad) == (None, None, None), bad

    def test_a_trending_cursor_the_database_would_refuse_restarts_at_page_one(self):
        created_at = datetime(2026, 1, 1)
        for bad in (
            ImageService._encode_trending_cursor(2 ** 31, created_at, uuid.uuid4()),
            ImageService._encode_trending_cursor(7, created_at.replace(tzinfo=timezone.utc), uuid.uuid4()),
            base64.urlsafe_b64encode(b"[" * 100_000).decode(),
        ):
            assert ImageService._decode_trending_cursor(bad) == (None, None, None), bad[:60]


class TestTrendingWindowCursor:
    def test_window_cursor_round_trips_and_is_rejected_by_the_all_time_decoder(self):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()
        cursor = ImageService._encode_trending_cursor(4, created_at, image_id, window="30d")
        assert ImageService._decode_trending_cursor(cursor, window="30d") == (4, created_at, image_id)
        assert ImageService._decode_trending_cursor(cursor) == (None, None, None)

    def test_all_time_cursor_is_rejected_by_the_window_decoder(self):
        cursor = ImageService._encode_trending_cursor(7, datetime(2026, 1, 1), uuid.uuid4())
        assert ImageService._decode_trending_cursor(cursor, window="30d") == (None, None, None)


class TestGetTrendingWindow:
    @staticmethod
    def _rows(n):
        base = datetime(2026, 1, 1, 12, 0, 0)
        return [
            SimpleNamespace(
                id=uuid.UUID(int=i + 1), filename=f"{i}.jpg", created_at=base.replace(minute=59 - i),
                flagged=None, popularity=20 + i, gain=5 - i,
            )
            for i in range(n)
        ]

    async def test_window_uses_window_repo_method_and_items_carry_gain(self, service, mock_repo, monkeypatch):
        rows = self._rows(4)
        mock_repo.get_trending_window.return_value = rows
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        response = await service.get_trending(cursor=None, limit=3, window="30d")

        mock_repo.get_trending.assert_not_called()
        assert [(i.popularity, i.windowGain) for i in response.items] == [(r.popularity, r.gain) for r in rows[:3]]
        assert response.hasNext is True
        assert ImageService._decode_trending_cursor(response.nextCursor, window="30d") == (
            rows[2].gain, rows[2].created_at, rows[2].id,
        )
        kwargs = mock_repo.get_trending_window.call_args.kwargs
        assert kwargs["limit"] == 3 and kwargs["cursor_gain"] is None

    async def test_all_time_cursor_on_window_request_restarts_at_page_one(self, service, mock_repo, monkeypatch):
        mock_repo.get_trending_window.return_value = []
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())
        cursor = ImageService._encode_trending_cursor(7, datetime(2026, 1, 1), uuid.uuid4())

        await service.get_trending(cursor=cursor, limit=3, window="30d")

        kwargs = mock_repo.get_trending_window.call_args.kwargs
        assert (kwargs["cursor_gain"], kwargs["cursor_created_at"], kwargs["cursor_id"]) == (None, None, None)

    async def test_window_cursor_on_all_request_restarts_at_page_one(self, service, mock_repo, monkeypatch):
        mock_repo.get_trending.return_value = []
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())
        cursor = ImageService._encode_trending_cursor(4, datetime(2026, 1, 1), uuid.uuid4(), window="30d")

        await service.get_trending(cursor=cursor, limit=3)

        assert mock_repo.get_trending.call_args.kwargs["cursor_popularity"] is None

    async def test_all_window_items_have_no_window_gain(self, service, mock_repo, monkeypatch):
        mock_repo.get_trending.return_value = [
            SimpleNamespace(id=uuid.uuid4(), filename="a.jpg", created_at=datetime(2026, 1, 1), flagged=None, popularity=3)
        ]
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        response = await service.get_trending(cursor=None, limit=3)

        assert response.items[0].windowGain is None


class TestGetTrending:
    @staticmethod
    def _rows(n):
        base = datetime(2026, 1, 1, 12, 0, 0)
        return [
            SimpleNamespace(
                id=uuid.UUID(int=i + 1), filename=f"{i}.jpg", created_at=base.replace(minute=59 - i),
                flagged=None, popularity=10 - i,
            )
            for i in range(n)
        ]

    async def test_items_carry_the_number_beside_the_meme_and_cursor_points_at_last_returned_row(
        self, service, mock_repo, monkeypatch,
    ):
        rows = self._rows(4)                    # limit 3 -> the repo returned limit + 1 rows
        mock_repo.get_trending.return_value = rows
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        response = await service.get_trending(cursor=None, limit=3)

        assert [(i.meme.id, i.popularity) for i in response.items] == [
            (str(r.id), r.popularity) for r in rows[:3]
        ]
        assert response.items[0].meme.originalFileName == "0.jpg"
        assert response.items[0].meme.flagged is False
        assert response.hasNext is True
        assert ImageService._decode_trending_cursor(response.nextCursor) == (
            rows[2].popularity, rows[2].created_at, rows[2].id,
        )
        kwargs = mock_repo.get_trending.call_args.kwargs
        assert kwargs["limit"] == 3 and kwargs["min_popularity"] == 2
        assert kwargs["cursor_popularity"] is None

    async def test_last_page_has_no_next(self, service, mock_repo, monkeypatch):
        rows = self._rows(2)
        mock_repo.get_trending.return_value = rows
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        response = await service.get_trending(cursor=None, limit=3)

        assert response.hasNext is False
        assert ImageService._decode_trending_cursor(response.nextCursor)[2] == rows[-1].id

    async def test_empty_result_has_no_cursor(self, service, mock_repo, monkeypatch):
        mock_repo.get_trending.return_value = []
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        response = await service.get_trending(cursor=None, limit=3)

        assert response.items == [] and response.hasNext is False and response.nextCursor is None

    async def test_cursor_is_passed_to_the_repository_and_a_bad_one_is_ignored(
        self, service, mock_repo, monkeypatch,
    ):
        created_at = datetime(2026, 1, 1, 12, 0, 0)
        image_id = uuid.uuid4()
        mock_repo.get_trending.return_value = []
        monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())

        await service.get_trending(cursor=ImageService._encode_trending_cursor(7, created_at, image_id), limit=3)
        kwargs = mock_repo.get_trending.call_args.kwargs
        assert (kwargs["cursor_popularity"], kwargs["cursor_created_at"], kwargs["cursor_id"]) == (
            7, created_at, image_id,
        )

        await service.get_trending(cursor="garbage", limit=3)
        kwargs = mock_repo.get_trending.call_args.kwargs
        assert (kwargs["cursor_popularity"], kwargs["cursor_created_at"], kwargs["cursor_id"]) == (None, None, None)


class TestTrendingSetting:
    @staticmethod
    def _load(monkeypatch, value, present=True):
        from repository import search_ranking

        block = SimpleNamespace(MIN_POPULARITY=value) if present else SimpleNamespace()
        fake = SimpleNamespace(SEARCH=SimpleNamespace(TRENDING=block))
        monkeypatch.setattr(search_ranking, "settings", fake)
        search_ranking.get_trending_min_popularity.cache_clear()
        try:
            return search_ranking.get_trending_min_popularity()
        finally:
            search_ranking.get_trending_min_popularity.cache_clear()

    def test_shipped_value(self):
        from repository.search_ranking import get_trending_min_popularity

        assert get_trending_min_popularity() == 2

    def test_valid_value(self, monkeypatch):
        assert self._load(monkeypatch, 5) == 5

    @pytest.mark.parametrize("bad", [0, -1, 1.5, True, "2", None])
    def test_invalid_values_are_rejected(self, monkeypatch, bad):
        with pytest.raises(ValueError, match="search.trending"):
            self._load(monkeypatch, bad)

    def test_missing_key_is_rejected(self, monkeypatch):
        with pytest.raises(ValueError, match="search.trending"):
            self._load(monkeypatch, None, present=False)


class TestGetImpressions:
    async def test_unknown_image_is_404_before_touching_impressions_repository(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_status.return_value = None

        with patch("Backend.app.services.image_service.MemeImpressionRepository") as impressions_repo:
            with pytest.raises(HTTPException) as exc_info:
                await service.get_impressions(str(uuid.uuid4()))

        assert exc_info.value.status_code == 404
        impressions_repo.assert_not_called()


class TestRecordSave:
    async def test_unknown_image_is_404_before_touching_saves_repository(self, service, mock_repo):
        from unittest.mock import patch
        mock_repo.get_status.return_value = None

        with patch("Backend.app.services.image_service.MemeSaveRepository") as saves_repo:
            with pytest.raises(HTTPException) as exc_info:
                await service.record_save(str(uuid.uuid4()))

        assert exc_info.value.status_code == 404
        saves_repo.assert_not_called()

    async def test_unparsable_id_is_404(self, service, mock_repo):
        with pytest.raises(HTTPException) as exc_info:
            await service.record_save("not-a-uuid")
        assert exc_info.value.status_code == 404
        mock_repo.get_status.assert_not_called()


class TestRowsWithoutInlineText:
    """get_untagged and get_no_ocr turn repository rows into Meme items the same way."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("service_method, repo_method", [("get_untagged", "get_untagged"),
                                                            ("get_no_ocr", "get_no_ocr")])
    async def test_maps_rows_and_pages(self, service, mock_repo, service_method, repo_method):
        rows = [SimpleNamespace(id=uuid.uuid4(), filename=f"{n}.png", flagged=flagged,
                                created_at=datetime(2026, 1, 3 - n))
                for n, flagged in enumerate([True, None, False])]
        getattr(mock_repo, repo_method).return_value = rows
        mock_repo.get_texts.return_value = []
        mock_repo.get_tags.return_value = []

        response = await getattr(service, service_method)(cursor=None, limit=2)

        assert [(m.id, m.imageUrl, m.originalFileName, m.flagged, m.text, m.tags) for m in response.items] == [
            (str(rows[0].id), f"/api/images/{rows[0].id}", "0.png", True, [], []),
            (str(rows[1].id), f"/api/images/{rows[1].id}", "1.png", False, [], []),
        ]
        assert response.hasNext is True
        assert response.nextCursor == ImageService._encode_cursor(rows[1])


class TestGuestActivityTimes:
    """A guest gets the counts, never when something was last saved or shown (with few users that dates a person's action)."""

    @pytest.mark.parametrize("guest", [True, False])
    async def test_last_saved_and_last_shown(self, service, mock_repo, monkeypatch, guest):
        when = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)
        saves, impressions = AsyncMock(), AsyncMock()
        saves.summary.return_value = (2, when)
        impressions.summary.return_value = (5, 3, when)
        monkeypatch.setattr(image_service_module, "MemeSaveRepository", lambda session: saves)
        monkeypatch.setattr(image_service_module, "MemeImpressionRepository", lambda session: impressions)
        image_id = str(uuid.uuid4())
        token = current_guest.set(guest)
        try:
            saved = await service.get_saves(image_id)
            shown = await service.get_impressions(image_id)
        finally:
            current_guest.reset(token)

        assert (saved.count, shown.count, shown.countWindow) == (2, 5, 3)
        assert (saved.lastSavedAt is None, shown.lastShownAt is None) == (guest, guest)
