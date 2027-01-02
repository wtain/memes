"""
Unit tests for ConceptService, mocking ConceptRepository directly.

Regression coverage for the /concepts/for-image 500: an image with no row in
the embeddings table must produce a 404 (matching ImageService.get_similar's
handling of the same condition), not an unhandled NoResultFound.
"""
import pytest
from unittest.mock import AsyncMock
from fastapi import HTTPException
from sqlalchemy.exc import NoResultFound

from Backend.app.services.concept_service import ConceptService


@pytest.fixture
def mock_repo():
    return AsyncMock()


@pytest.fixture
def service(mock_repo):
    return ConceptService(mock_repo)


class TestUnknownConcept:
    @pytest.mark.parametrize("method", ["get_by_id", "get_top_images"])
    async def test_a_missing_concept_is_404(self, service, mock_repo, method):
        mock_repo.get_by_id.side_effect = NoResultFound()

        with pytest.raises(HTTPException) as exc_info:
            await getattr(service, method)(5)

        assert exc_info.value.status_code == 404
        mock_repo.top_images_for_concept.assert_not_awaited()

    @pytest.mark.parametrize("method", ["get_by_id", "get_top_images"])
    @pytest.mark.parametrize("concept_id", [2 ** 31, -2 ** 31 - 1, 10 ** 30])
    async def test_an_id_no_integer_column_can_hold_is_404_without_a_query(self, service, mock_repo, method, concept_id):
        with pytest.raises(HTTPException) as exc_info:
            await getattr(service, method)(concept_id)

        assert exc_info.value.status_code == 404
        mock_repo.get_by_id.assert_not_awaited()

    async def test_a_concept_without_images_is_an_empty_list(self, service, mock_repo):
        mock_repo.get_by_id.return_value = (5, "Metal Music")
        mock_repo.top_images_for_concept.return_value = []

        assert (await service.get_top_images(5)).items == []
        assert (await service.get_by_id(5)).name == "Metal Music"


class TestGetForImage:
    async def test_raises_404_when_image_has_no_embedding(self, service, mock_repo):
        mock_repo.top_concepts_for_image.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await service.get_for_image("no-embedding-image")

        assert exc_info.value.status_code == 404

    async def test_returns_empty_list_when_no_concepts_match(self, service, mock_repo):
        mock_repo.top_concepts_for_image.return_value = []

        result = await service.get_for_image("some-image")

        assert result == []

    async def test_returns_concepts_when_found(self, service, mock_repo):
        mock_repo.top_concepts_for_image.return_value = [
            ("Metal Music", 1, 0.1),
            ("Rock Music", 2, 0.15),
        ]

        result = await service.get_for_image("some-image")

        assert [(c.id, c.name) for c in result] == [(1, "Metal Music"), (2, "Rock Music")]
