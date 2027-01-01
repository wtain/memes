"""
Tests for the images endpoints.
Endpoints tested:
- get_images (search with query, facets, pagination)
- get_similar_images
- get_meme (single meme details)
- mark_flagged / unmark_flagged / get_flagged
- get_untagged_images
- get_no_ocr_images
- get_duplicate_images
- dismiss_duplicate_cluster
- undo_dismiss_duplicates
- get_duplicate_decisions
- get_image (file download)
"""
import os
import uuid
from datetime import datetime, timezone

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi import Response
from fastapi.testclient import TestClient
from fastapi import FastAPI

from Backend.app.api.images import router as images_router
from Backend.app.services.image_service import ClusterPairDetail, ClusterPairDetails
from Backend.app.types.generated.meme import Schema as Meme
from Backend.app.types.generated.memetag import Schema as MemeTag
from Backend.app.types.generated.facet import Schema as Facet
from Backend.app.types.generated.facetbucket import Schema as FacetBucket
from Backend.app.types.generated.memesearchresponse import Schema as MemeSearchResponse
from Backend.app.types.generated.imagedescription import Schema as ImageDescription


# Create test app
app = FastAPI()
app.include_router(images_router, prefix="/api")


@pytest.fixture
def mock_image_service():
    """Mock ImageService for testing."""
    service = AsyncMock()
    return service


@pytest.fixture
def client(mock_image_service):
    """Create test client with mocked dependencies."""

    async def override_get_image_service():
        yield mock_image_service

    # Import the dependency function to override it
    from Backend.app.api.images import get_image_service
    app.dependency_overrides[get_image_service] = override_get_image_service

    with TestClient(app) as test_client:
        yield test_client

    # Clean up
    app.dependency_overrides.clear()


class TestGetImages:
    """Tests for GET /api/images endpoint."""

    def test_get_images_without_query(self, client, mock_image_service):
        """Test getting images without search query."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="123",
                    imageUrl="/api/images/123",
                    text=["Sample text (0.95)"],
                    tags=[MemeTag(name="funny", category="mood")],
                    originalFileName="test.jpg",
                    flagged=False
                )
            ],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == "123"
        assert data["items"][0]["imageUrl"] == "/api/images/123"
        assert data["hasNext"] is False

        # Verify service was called with correct params
        mock_image_service.search.assert_called_once()
        call_kwargs = mock_image_service.search.call_args.kwargs
        assert call_kwargs["q"] is None
        assert call_kwargs["limit"] == 20
        assert call_kwargs["cursor"] is None

    def test_endpoint_passes_record_through(self, client, mock_image_service):
        mock_image_service.search.return_value = MemeSearchResponse(
            items=[], nextCursor=None, hasNext=False, facets=[])

        client.get("/api/images?record=false")
        assert mock_image_service.search.call_args.kwargs["record"] is False

        client.get("/api/images")
        assert mock_image_service.search.call_args.kwargs["record"] is True

    def test_endpoint_record_zero_is_false(self, client, mock_image_service):
        mock_image_service.search.return_value = MemeSearchResponse(
            items=[], nextCursor=None, hasNext=False, facets=[])

        response = client.get("/api/images?record=0")
        assert response.status_code == 200
        assert mock_image_service.search.call_args.kwargs["record"] is False

    def test_endpoint_record_garbage_is_422(self, client, mock_image_service):
        mock_image_service.search.reset_mock()

        response = client.get("/api/images?record=maybe")
        assert response.status_code == 422
        mock_image_service.search.assert_not_called()

    def test_get_images_with_search_query(self, client, mock_image_service):
        """Test getting images with search query."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="456",
                    imageUrl="/api/images/456",
                    text=["Cat meme (0.98)"],
                    tags=[MemeTag(name="cats", category="subject")],
                    originalFileName="cat.jpg",
                    flagged=False
                )
            ],
            nextCursor="next123",
            hasNext=True,
            facets=[
                Facet(
                    name="subject",
                    buckets=[FacetBucket(value="cats", count=5.0)]
                )
            ]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images", params={"q": "cat"})

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == "456"
        assert data["nextCursor"] == "next123"
        assert data["hasNext"] is True
        assert len(data["facets"]) == 1
        assert data["facets"][0]["name"] == "subject"

        # Verify service was called with search query
        call_kwargs = mock_image_service.search.call_args.kwargs
        assert call_kwargs["q"] == "cat"

    def test_get_images_with_limit(self, client, mock_image_service):
        """Test getting images with custom limit."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id=str(i),
                    imageUrl=f"/api/images/{i}",
                    text=[],
                    tags=[],
                    originalFileName=f"img{i}.jpg",
                    flagged=False
                )
                for i in range(50)
            ],
            nextCursor="next456",
            hasNext=True,
            facets=[]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images", params={"limit": 50})

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 50

        # Verify service was called with custom limit
        call_kwargs = mock_image_service.search.call_args.kwargs
        assert call_kwargs["limit"] == 50

    def test_get_images_with_cursor(self, client, mock_image_service):
        """Test pagination with cursor."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="789",
                    imageUrl="/api/images/789",
                    text=[],
                    tags=[],
                    originalFileName="page2.jpg",
                    flagged=False
                )
            ],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images", params={"cursor": "cursor123"})

        # Assert
        assert response.status_code == 200

        # Verify service was called with cursor
        call_kwargs = mock_image_service.search.call_args.kwargs
        assert call_kwargs["cursor"] == "cursor123"

    def test_get_images_with_facets(self, client, mock_image_service):
        """Test filtering with facets."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="111",
                    imageUrl="/api/images/111",
                    text=[],
                    tags=[MemeTag(name="happy", category="mood")],
                    originalFileName="happy.jpg",
                    flagged=False
                )
            ],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images", params={"facets": "mood:happy,subject:cat"})

        # Assert
        assert response.status_code == 200

        # Verify service was called with facets
        call_kwargs = mock_image_service.search.call_args.kwargs
        assert call_kwargs["raw_facets"] == "mood:happy,subject:cat"

    def test_get_images_limit_validation(self, client, mock_image_service):
        """Test that limit validation works (should be between 1 and 100)."""
        # Test limit too high
        response = client.get("/api/images", params={"limit": 101})
        assert response.status_code == 422  # Validation error

        # Test limit too low
        response = client.get("/api/images", params={"limit": 0})
        assert response.status_code == 422  # Validation error

    def test_get_images_empty_results(self, client, mock_image_service):
        """Test getting images when no results found."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.search.return_value = mock_response

        # Act
        response = client.get("/api/images", params={"q": "nonexistent"})

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 0
        assert data["hasNext"] is False


class TestMarkFlagged:
    """Tests for PUT /api/images/meme/{image_id}/mark_flagged endpoint."""

    def test_mark_flagged_success(self, client, mock_image_service):
        """Test successfully marking an image as flagged."""
        # Arrange
        mock_image_service.mark_flagged.return_value = None

        # Act
        response = client.put("/api/images/meme/123/mark_flagged")

        # Assert
        assert response.status_code == 200
        mock_image_service.mark_flagged.assert_called_once_with("123", None, None)

    def test_mark_flagged_with_reason(self, client, mock_image_service):
        mock_image_service.mark_flagged.return_value = None

        response = client.put("/api/images/meme/123/mark_flagged?reason=duplicate_review")

        assert response.status_code == 200
        mock_image_service.mark_flagged.assert_called_once_with("123", "duplicate_review", None)

    def test_mark_flagged_with_duplicate_of(self, client, mock_image_service):
        mock_image_service.mark_flagged.return_value = None

        response = client.put("/api/images/meme/123/mark_flagged?reason=agent_review&duplicateOf=456")

        assert response.status_code == 200
        mock_image_service.mark_flagged.assert_called_once_with("123", "agent_review", "456")

    def test_mark_flagged_multiple_times(self, client, mock_image_service):
        """Test marking the same image as flagged multiple times (should be idempotent)."""
        # Arrange
        mock_image_service.mark_flagged.return_value = None

        # Act
        response1 = client.put("/api/images/meme/456/mark_flagged")
        response2 = client.put("/api/images/meme/456/mark_flagged")

        # Assert
        assert response1.status_code == 200
        assert response2.status_code == 200
        assert mock_image_service.mark_flagged.call_count == 2

    def test_mark_flagged_with_uuid_format(self, client, mock_image_service):
        """Test marking flagged with UUID-format image ID."""
        # Arrange
        uuid_id = "550e8400-e29b-41d4-a716-446655440000"
        mock_image_service.mark_flagged.return_value = None

        # Act
        response = client.put(f"/api/images/meme/{uuid_id}/mark_flagged")

        # Assert
        assert response.status_code == 200
        mock_image_service.mark_flagged.assert_called_once_with(uuid_id, None, None)

    def test_mark_flagged_service_error(self, client, mock_image_service):
        """Test handling of service errors when marking flagged."""
        # Arrange
        mock_image_service.mark_flagged.side_effect = Exception("Database error")

        # Act & Assert
        with pytest.raises(Exception, match="Database error"):
            client.put("/api/images/meme/789/mark_flagged")


class TestUnmarkFlagged:
    """Tests for PUT /api/images/meme/{image_id}/unmark_flagged endpoint."""

    def test_unmark_flagged_success(self, client, mock_image_service):
        """Test successfully unmarking an image as flagged."""
        # Arrange
        mock_image_service.unmark_flagged.return_value = None

        # Act
        response = client.put("/api/images/meme/123/unmark_flagged")

        # Assert
        assert response.status_code == 200
        mock_image_service.unmark_flagged.assert_called_once_with("123")

    def test_unmark_flagged_comics_source_is_409(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.unmark_flagged.side_effect = HTTPException(409, detail={"code": "comics_source_flag"})

        response = client.put("/api/images/meme/123/unmark_flagged")

        assert response.status_code == 409
        assert response.json() == {"detail": {"code": "comics_source_flag"}}

    def test_mark_flagged_comics_source_is_409(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.mark_flagged.side_effect = HTTPException(409, detail={"code": "comics_source_flag"})

        response = client.put("/api/images/meme/123/mark_flagged?reason=duplicate_review")

        assert response.status_code == 409
        assert response.json() == {"detail": {"code": "comics_source_flag"}}

    def test_unmark_flagged_multiple_times(self, client, mock_image_service):
        """Test unmarking the same image as flagged multiple times (should be idempotent)."""
        # Arrange
        mock_image_service.unmark_flagged.return_value = None

        # Act
        response1 = client.put("/api/images/meme/456/unmark_flagged")
        response2 = client.put("/api/images/meme/456/unmark_flagged")

        # Assert
        assert response1.status_code == 200
        assert response2.status_code == 200
        assert mock_image_service.unmark_flagged.call_count == 2

    def test_unmark_flagged_with_uuid_format(self, client, mock_image_service):
        """Test unmarking flagged with UUID-format image ID."""
        # Arrange
        uuid_id = "550e8400-e29b-41d4-a716-446655440000"
        mock_image_service.unmark_flagged.return_value = None

        # Act
        response = client.put(f"/api/images/meme/{uuid_id}/unmark_flagged")

        # Assert
        assert response.status_code == 200
        mock_image_service.unmark_flagged.assert_called_once_with(uuid_id)

    def test_unmark_flagged_service_error(self, client, mock_image_service):
        """Test handling of service errors when unmarking flagged."""
        # Arrange
        mock_image_service.unmark_flagged.side_effect = Exception("Database error")

        # Act & Assert
        with pytest.raises(Exception, match="Database error"):
            client.put("/api/images/meme/789/unmark_flagged")


class TestMarkUnmarkFlaggedWorkflow:
    """Integration tests for mark/unmark flagged workflow."""

    def test_mark_then_unmark_workflow(self, client, mock_image_service):
        """Test marking an image as flagged and then unmarking it."""
        # Arrange
        mock_image_service.mark_flagged.return_value = None
        mock_image_service.unmark_flagged.return_value = None
        image_id = "workflow-test-123"

        # Act
        mark_response = client.put(f"/api/images/meme/{image_id}/mark_flagged")
        unmark_response = client.put(f"/api/images/meme/{image_id}/unmark_flagged")

        # Assert
        assert mark_response.status_code == 200
        assert unmark_response.status_code == 200
        mock_image_service.mark_flagged.assert_called_once_with(image_id, None, None)
        mock_image_service.unmark_flagged.assert_called_once_with(image_id)


class TestGetFlagged:
    """Tests for GET /api/images/meme/{image_id}/get_flagged endpoint."""

    def test_get_flagged_when_excluded(self, client, mock_image_service):
        """Test getting flagged status when image is flagged."""
        # Arrange
        mock_image_service.get_is_flagged.return_value = True

        # Act
        response = client.get("/api/images/meme/123/get_flagged")

        # Assert
        assert response.status_code == 200
        assert response.json() == 1
        mock_image_service.get_is_flagged.assert_called_once_with("123")

    def test_get_flagged_when_not_excluded(self, client, mock_image_service):
        """Test getting flagged status when image is not flagged."""
        # Arrange
        mock_image_service.get_is_flagged.return_value = False

        # Act
        response = client.get("/api/images/meme/456/get_flagged")

        # Assert
        assert response.status_code == 200
        assert response.json() == 0
        mock_image_service.get_is_flagged.assert_called_once_with("456")

    def test_get_flagged_with_uuid(self, client, mock_image_service):
        """Test getting flagged status with UUID format."""
        # Arrange
        uuid_id = "550e8400-e29b-41d4-a716-446655440000"
        mock_image_service.get_is_flagged.return_value = True

        # Act
        response = client.get(f"/api/images/meme/{uuid_id}/get_flagged")

        # Assert
        assert response.status_code == 200
        assert response.json() == 1
        mock_image_service.get_is_flagged.assert_called_once_with(uuid_id)


class TestGetPopularity:
    """Tests for GET /api/images/meme/{image_id}/popularity."""

    ID = "550e8400-e29b-41d4-a716-446655440000"

    def test_returns_shape_and_no_cache_headers(self, client, mock_image_service):
        from Backend.app.types.generated.memepopularity import Schema as MemePopularity
        mock_image_service.get_popularity.return_value = MemePopularity(
            popularity=3, status="normal",
            breakdown=[{"source": "own", "count": 1}, {"source": "cluster_review", "count": 2}])

        response = client.get(f"/api/images/meme/{self.ID}/popularity")

        assert response.status_code == 200
        assert response.json() == {
            "popularity": 3, "status": "normal",
            "breakdown": [{"source": "own", "count": 1}, {"source": "cluster_review", "count": 2}]}
        assert "no-cache" in response.headers["cache-control"]
        mock_image_service.get_popularity.assert_called_once_with(self.ID)

    def test_service_404_maps_to_404(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.get_popularity.side_effect = HTTPException(status_code=404, detail="Image not found")
        response = client.get("/api/images/meme/nope/popularity")
        assert response.status_code == 404


class TestPutPopularity:
    """Tests for PUT /api/images/meme/{image_id}/popularity."""

    ID = "550e8400-e29b-41d4-a716-446655440000"

    def test_returns_shape_and_no_cache_headers(self, client, mock_image_service):
        from Backend.app.types.generated.memepopularity import Schema as MemePopularity
        mock_image_service.set_popularity.return_value = MemePopularity(
            popularity=40, status="normal",
            breakdown=[{"source": "own", "count": 1}, {"source": "adjustment", "count": 39}])

        response = client.put(f"/api/images/meme/{self.ID}/popularity", json={"popularity": 40})

        assert response.status_code == 200
        assert response.json() == {
            "popularity": 40, "status": "normal",
            "breakdown": [{"source": "own", "count": 1}, {"source": "adjustment", "count": 39}]}
        assert "no-cache" in response.headers["cache-control"]
        mock_image_service.set_popularity.assert_called_once_with(self.ID, 40)

    @pytest.mark.parametrize("body", [
        {"popularity": 0}, {"popularity": -3}, {"popularity": 1000001},
        {"popularity": 40.5}, {"popularity": "many"}, {},
    ])
    def test_invalid_body_is_422(self, client, mock_image_service, body):
        response = client.put(f"/api/images/meme/{self.ID}/popularity", json=body)
        assert response.status_code == 422
        mock_image_service.set_popularity.assert_not_called()

    def test_bounds_are_accepted(self, client, mock_image_service):
        from Backend.app.types.generated.memepopularity import Schema as MemePopularity
        mock_image_service.set_popularity.return_value = MemePopularity(popularity=1, status="normal", breakdown=[])
        for value in (1, 1000000):
            assert client.put(f"/api/images/meme/{self.ID}/popularity", json={"popularity": value}).status_code == 200

    @pytest.mark.parametrize("code", [404, 409])
    def test_service_errors_map_through(self, client, mock_image_service, code):
        from fastapi import HTTPException
        mock_image_service.set_popularity.side_effect = HTTPException(status_code=code, detail="x")
        response = client.put(f"/api/images/meme/{self.ID}/popularity", json={"popularity": 5})
        assert response.status_code == code


class TestGetSimilarImages:
    """Tests for GET /api/images/{image_id}/similar endpoint."""

    def test_get_similar_images_success(self, client, mock_image_service):
        """Test getting similar images for a given image."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="similar-1",
                    imageUrl="/api/images/similar-1",
                    text=["Similar meme 1"],
                    tags=[MemeTag(name="cat", category="subject")],
                    originalFileName="similar1.jpg",
                    flagged=False,
                    cosineDistance=0.031,
                ),
                Meme(
                    id="similar-2",
                    imageUrl="/api/images/similar-2",
                    text=["Similar meme 2"],
                    tags=[MemeTag(name="cat", category="subject")],
                    originalFileName="similar2.jpg",
                    flagged=False,
                    cosineDistance=0.089,
                )
            ],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_similar.return_value = mock_response

        # Act
        response = client.get("/api/images/123/similar")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 2
        assert data["items"][0]["id"] == "similar-1"
        assert data["items"][0]["cosineDistance"] == 0.031
        assert data["items"][1]["id"] == "similar-2"
        assert data["items"][1]["cosineDistance"] == 0.089
        mock_image_service.get_similar.assert_called_once_with("123", limit=10, source="image", record=True)

    def test_get_similar_images_no_results(self, client, mock_image_service):
        """Test getting similar images when no similar images found."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_similar.return_value = mock_response

        # Act
        response = client.get("/api/images/456/similar")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 0
        mock_image_service.get_similar.assert_called_once_with("456", limit=10, source="image", record=True)

    def test_get_similar_images_with_uuid(self, client, mock_image_service):
        """Test getting similar images with UUID format."""
        # Arrange
        uuid_id = "550e8400-e29b-41d4-a716-446655440000"
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_similar.return_value = mock_response

        # Act
        response = client.get(f"/api/images/{uuid_id}/similar")

        # Assert
        assert response.status_code == 200
        mock_image_service.get_similar.assert_called_once_with(uuid_id, limit=10, source="image", record=True)

    def test_get_similar_images_with_source_description(self, client, mock_image_service):
        """Test that the source query param is passed through to the service."""
        mock_response = MemeSearchResponse(items=[], nextCursor=None, hasNext=False, facets=[])
        mock_image_service.get_similar.return_value = mock_response

        response = client.get("/api/images/123/similar?source=description")

        assert response.status_code == 200
        mock_image_service.get_similar.assert_called_once_with("123", limit=10, source="description", record=True)

    def test_get_similar_images_with_description_note_source(self, client, mock_image_service):
        mock_image_service.get_similar.return_value = MemeSearchResponse(items=[], facets=[], hasNext=False)

        response = client.get("/api/images/123/similar?source=description_note")

        assert response.status_code == 200
        mock_image_service.get_similar.assert_called_once_with("123", limit=10, source="description_note", record=True)

    def test_get_similar_images_with_description_all_source(self, client, mock_image_service):
        mock_image_service.get_similar.return_value = MemeSearchResponse(items=[], facets=[], hasNext=False)

        response = client.get("/api/images/123/similar?source=description_all")

        assert response.status_code == 200
        mock_image_service.get_similar.assert_called_once_with("123", limit=10, source="description_all", record=True)

    def test_get_similar_images_record_false_is_passed_through(self, client, mock_image_service):
        mock_image_service.get_similar.return_value = MemeSearchResponse(items=[], facets=[], hasNext=False)

        response = client.get("/api/images/123/similar?limit=60&record=false")

        assert response.status_code == 200
        mock_image_service.get_similar.assert_called_once_with("123", limit=60, source="image", record=False)


class TestGetImageDescriptions:
    """Tests for GET /api/images/{image_id}/descriptions endpoint."""

    def test_get_image_descriptions_success(self, client, mock_image_service):
        mock_image_service.get_descriptions.return_value = [
            ImageDescription(
                promptKey="general_description",
                text="A cat wearing a hat.",
                modelUsed="qwen2.5vl:7b",
                createdAt="2026-07-18T12:00:00",
                feedback="approved",
            )
        ]

        response = client.get("/api/images/123/descriptions")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["promptKey"] == "general_description"
        assert data[0]["text"] == "A cat wearing a hat."
        assert data[0]["modelUsed"] == "qwen2.5vl:7b"
        assert data[0]["feedback"] == "approved"
        mock_image_service.get_descriptions.assert_called_once_with("123")

    def test_get_image_descriptions_feedback_absent_when_none(self, client, mock_image_service):
        mock_image_service.get_descriptions.return_value = [
            ImageDescription(
                promptKey="general_description",
                text="A cat wearing a hat.",
                modelUsed="qwen2.5vl:7b",
                createdAt="2026-07-18T12:00:00",
            )
        ]

        response = client.get("/api/images/123/descriptions")

        assert response.status_code == 200
        assert response.json()[0]["feedback"] is None

    def test_get_image_descriptions_empty(self, client, mock_image_service):
        mock_image_service.get_descriptions.return_value = []

        response = client.get("/api/images/456/descriptions")

        assert response.status_code == 200
        assert response.json() == []


class TestDescriptionNoteEndpoints:
    """Tests for PUT/DELETE /api/images/{image_id}/description-note."""

    def test_put_description_note_success(self, client, mock_image_service):
        mock_image_service.set_description_note.return_value = None

        response = client.put("/api/images/123/description-note", json={"text": "a cat wearing a hat"})

        assert response.status_code == 200
        mock_image_service.set_description_note.assert_called_once_with("123", "a cat wearing a hat")

    def test_put_description_note_requires_text_field(self, client, mock_image_service):
        response = client.put("/api/images/123/description-note", json={})

        assert response.status_code == 422
        mock_image_service.set_description_note.assert_not_called()

    def test_delete_description_note_success(self, client, mock_image_service):
        mock_image_service.clear_description_note.return_value = None

        response = client.delete("/api/images/123/description-note")

        assert response.status_code == 200
        mock_image_service.clear_description_note.assert_called_once_with("123")


class TestGetMeme:
    """Tests for GET /api/images/meme/{image_id} endpoint."""

    def test_get_meme_success(self, client, mock_image_service):
        """Test getting meme details successfully."""
        # Arrange
        mock_meme = Meme(
            id="123",
            imageUrl="/api/images/123",
            text=["Sample text line 1", "Sample text line 2"],
            tags=[
                MemeTag(name="funny", category="mood", score=0.95),
                MemeTag(name="cat", category="subject", score=0.88)
            ],
            originalFileName="cat_meme.jpg",
            flagged=False
        )
        mock_image_service.get_meme.return_value = mock_meme

        # Act
        response = client.get("/api/images/meme/123")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == "123"
        assert data["imageUrl"] == "/api/images/123"
        assert len(data["text"]) == 2
        assert len(data["tags"]) == 2
        assert data["tags"][0]["name"] == "funny"
        assert data["tags"][0]["category"] == "mood"
        assert data["originalFileName"] == "cat_meme.jpg"
        mock_image_service.get_meme.assert_called_once_with("123")

    def test_get_meme_with_no_tags(self, client, mock_image_service):
        """Test getting meme with no tags."""
        # Arrange
        mock_meme = Meme(
            id="456",
            imageUrl="/api/images/456",
            text=[],
            tags=[],
            originalFileName="no_tags.jpg",
            flagged=False
        )
        mock_image_service.get_meme.return_value = mock_meme

        # Act
        response = client.get("/api/images/meme/456")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == "456"
        assert len(data["tags"]) == 0
        assert len(data["text"]) == 0

    def test_get_meme_with_uuid(self, client, mock_image_service):
        """Test getting meme with UUID format."""
        # Arrange
        uuid_id = "550e8400-e29b-41d4-a716-446655440000"
        mock_meme = Meme(
            id=uuid_id,
            imageUrl=f"/api/images/{uuid_id}",
            text=["UUID test"],
            tags=[],
            originalFileName="uuid_test.jpg",
            flagged=False
        )
        mock_image_service.get_meme.return_value = mock_meme

        # Act
        response = client.get(f"/api/images/meme/{uuid_id}")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == uuid_id
        mock_image_service.get_meme.assert_called_once_with(uuid_id)


class TestGetUntaggedImages:
    """Tests for GET /api/images/untagged endpoint."""

    def test_get_untagged_images_success(self, client, mock_image_service):
        """Test getting untagged images successfully."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="untagged-1",
                    imageUrl="/api/images/untagged-1",
                    text=["Text without tags"],
                    tags=[],
                    originalFileName="untagged1.jpg",
                    flagged=False
                ),
                Meme(
                    id="untagged-2",
                    imageUrl="/api/images/untagged-2",
                    text=[],
                    tags=[],
                    originalFileName="untagged2.jpg",
                    flagged=False
                )
            ],
            nextCursor="next-untagged",
            hasNext=True,
            facets=[]
        )
        mock_image_service.get_untagged.return_value = mock_response

        # Act
        response = client.get("/api/images/untagged")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 2
        assert data["items"][0]["id"] == "untagged-1"
        assert len(data["items"][0]["tags"]) == 0
        assert data["hasNext"] is True
        mock_image_service.get_untagged.assert_called_once()
        call_kwargs = mock_image_service.get_untagged.call_args.kwargs
        assert call_kwargs["limit"] == 20
        assert call_kwargs["cursor"] is None

    def test_get_untagged_images_with_limit(self, client, mock_image_service):
        """Test getting untagged images with custom limit."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_untagged.return_value = mock_response

        # Act
        response = client.get("/api/images/untagged", params={"limit": 50})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_untagged.call_args.kwargs
        assert call_kwargs["limit"] == 50

    def test_get_untagged_images_with_cursor(self, client, mock_image_service):
        """Test pagination of untagged images with cursor."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_untagged.return_value = mock_response

        # Act
        response = client.get("/api/images/untagged", params={"cursor": "cursor123"})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_untagged.call_args.kwargs
        assert call_kwargs["cursor"] == "cursor123"

    def test_get_untagged_images_empty_results(self, client, mock_image_service):
        """Test getting untagged images when none found."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_untagged.return_value = mock_response

        # Act
        response = client.get("/api/images/untagged")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 0
        assert data["hasNext"] is False

    def test_get_untagged_images_limit_validation(self, client, mock_image_service):
        """Test limit validation for untagged images endpoint."""
        # Test limit too high
        response = client.get("/api/images/untagged", params={"limit": 101})
        assert response.status_code == 422

        # Test limit too low
        response = client.get("/api/images/untagged", params={"limit": 0})
        assert response.status_code == 422


class TestGetNoOcrImages:
    """Tests for GET /api/images/no-ocr endpoint."""

    def test_get_no_ocr_images_success(self, client, mock_image_service):
        """Test getting no-OCR images successfully."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="no-ocr-1",
                    imageUrl="/api/images/no-ocr-1",
                    text=[],
                    tags=[],
                    originalFileName="no-ocr1.jpg",
                    flagged=False
                ),
                Meme(
                    id="no-ocr-2",
                    imageUrl="/api/images/no-ocr-2",
                    text=[],
                    tags=[],
                    originalFileName="no-ocr2.jpg",
                    flagged=False
                )
            ],
            nextCursor="next-no-ocr",
            hasNext=True,
            facets=[]
        )
        mock_image_service.get_no_ocr.return_value = mock_response

        # Act
        response = client.get("/api/images/no-ocr")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 2
        assert data["items"][0]["id"] == "no-ocr-1"
        assert len(data["items"][0]["text"]) == 0
        assert data["hasNext"] is True
        mock_image_service.get_no_ocr.assert_called_once()
        call_kwargs = mock_image_service.get_no_ocr.call_args.kwargs
        assert call_kwargs["limit"] == 20
        assert call_kwargs["cursor"] is None

    def test_get_no_ocr_images_with_limit(self, client, mock_image_service):
        """Test getting no-OCR images with custom limit."""
        # Arrange
        mock_response = MemeSearchResponse(items=[], nextCursor=None, hasNext=False, facets=[])
        mock_image_service.get_no_ocr.return_value = mock_response

        # Act
        response = client.get("/api/images/no-ocr", params={"limit": 50})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_no_ocr.call_args.kwargs
        assert call_kwargs["limit"] == 50

    def test_get_no_ocr_images_with_cursor(self, client, mock_image_service):
        """Test pagination of no-OCR images with cursor."""
        # Arrange
        mock_response = MemeSearchResponse(items=[], nextCursor=None, hasNext=False, facets=[])
        mock_image_service.get_no_ocr.return_value = mock_response

        # Act
        response = client.get("/api/images/no-ocr", params={"cursor": "cursor123"})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_no_ocr.call_args.kwargs
        assert call_kwargs["cursor"] == "cursor123"

    def test_get_no_ocr_images_empty_results(self, client, mock_image_service):
        """Test getting no-OCR images when none found."""
        # Arrange
        mock_response = MemeSearchResponse(items=[], nextCursor=None, hasNext=False, facets=[])
        mock_image_service.get_no_ocr.return_value = mock_response

        # Act
        response = client.get("/api/images/no-ocr")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 0
        assert data["hasNext"] is False

    def test_get_no_ocr_images_limit_validation(self, client, mock_image_service):
        """Test limit validation for no-OCR images endpoint."""
        # Test limit too high
        response = client.get("/api/images/no-ocr", params={"limit": 101})
        assert response.status_code == 422

        # Test limit too low
        response = client.get("/api/images/no-ocr", params={"limit": 0})
        assert response.status_code == 422


class TestGetDuplicateImages:
    """Tests for GET /api/images/duplicates endpoint."""

    def test_get_duplicates_success(self, client, mock_image_service):
        """Test getting duplicate images successfully."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="dup-1a",
                    imageUrl="/api/images/dup-1a",
                    text=["Duplicate 1"],
                    tags=[],
                    originalFileName="dup1a.jpg",
                    flagged=False
                ),
                Meme(
                    id="dup-1b",
                    imageUrl="/api/images/dup-1b",
                    text=["Duplicate 1"],
                    tags=[],
                    originalFileName="dup1b.jpg",
                    flagged=False
                )
            ],
            nextCursor="dup-next",
            hasNext=True,
            facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        # Act
        response = client.get("/api/images/duplicates")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 2
        assert data["hasNext"] is True
        mock_image_service.get_duplicates_clustered.assert_called_once()
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["limit"] == 20
        assert call_kwargs["threshold"] == 0.05
        assert call_kwargs["cursor"] is None

    def test_get_duplicates_with_custom_threshold(self, client, mock_image_service):
        """Test getting duplicates with custom threshold."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        # Act
        response = client.get("/api/images/duplicates", params={"threshold": 0.1})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["threshold"] == 0.1

    def test_get_duplicates_with_limit(self, client, mock_image_service):
        """Test getting duplicates with custom limit."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        # Act
        response = client.get("/api/images/duplicates", params={"limit": 50})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["limit"] == 50

    def test_get_duplicates_with_cursor(self, client, mock_image_service):
        """Test pagination of duplicates with cursor."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        # Act
        response = client.get("/api/images/duplicates", params={"cursor": "dup-cursor"})

        # Assert
        assert response.status_code == 200
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["cursor"] == "dup-cursor"

    def test_get_duplicates_threshold_validation(self, client, mock_image_service):
        """Test threshold validation (must be 0.0 to 1.0)."""
        # Test threshold too high
        response = client.get("/api/images/duplicates", params={"threshold": 1.1})
        assert response.status_code == 422

        # Test threshold too low
        response = client.get("/api/images/duplicates", params={"threshold": -0.1})
        assert response.status_code == 422

    def test_get_duplicates_limit_validation(self, client, mock_image_service):
        """Test limit validation for duplicates endpoint."""
        # Test limit too high
        response = client.get("/api/images/duplicates", params={"limit": 101})
        assert response.status_code == 422

        # Test limit too low
        response = client.get("/api/images/duplicates", params={"limit": 0})
        assert response.status_code == 422

    def test_get_duplicates_empty_results(self, client, mock_image_service):
        """Test getting duplicates when none found."""
        # Arrange
        mock_response = MemeSearchResponse(
            items=[],
            nextCursor=None,
            hasNext=False,
            facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        # Act
        response = client.get("/api/images/duplicates")

        # Assert
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 0
        assert data["hasNext"] is False

    def test_get_duplicates_with_backward_direction(self, client, mock_image_service):
        """Test that direction=backward is passed through to the service."""
        mock_response = MemeSearchResponse(
            items=[], nextCursor="dup-cursor", hasNext=True, previousCursor=None, facets=[]
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        response = client.get("/api/images/duplicates", params={"cursor": "dup-cursor", "direction": "backward"})

        assert response.status_code == 200
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["direction"] == "backward"
        assert call_kwargs["cursor"] == "dup-cursor"

    def test_get_duplicates_direction_defaults_to_forward(self, client, mock_image_service):
        mock_response = MemeSearchResponse(items=[], nextCursor=None, hasNext=False, facets=[])
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        response = client.get("/api/images/duplicates")

        assert response.status_code == 200
        call_kwargs = mock_image_service.get_duplicates_clustered.call_args.kwargs
        assert call_kwargs["direction"] == "forward"

    def test_get_duplicates_invalid_direction_rejected(self, client, mock_image_service):
        response = client.get("/api/images/duplicates", params={"direction": "sideways"})
        assert response.status_code == 422


class TestGetImage:
    """Tests for GET /api/images/{image_id} endpoint (file download)."""

    @pytest.fixture
    def mock_image_repository(self):
        """Mock ImageRepository for file download tests."""
        return AsyncMock()

    @pytest.fixture
    def client_with_db_mock(self, mock_image_repository):
        """Create test client with database mock for file operations."""

        async def override_get_async_db():
            yield mock_image_repository

        from Backend.app.api.images import get_async_db
        app.dependency_overrides[get_async_db] = override_get_async_db

        with TestClient(app) as test_client:
            yield test_client, mock_image_repository

        app.dependency_overrides.clear()

    def test_get_image_file_success(self, client_with_db_mock):
        """Test successfully downloading an image file."""
        client, mock_repo = client_with_db_mock

        # Arrange
        image_id = "test-image-123"
        filename = "test_meme.jpg"

        # Create a mock ImageRepository instance
        mock_repo_instance = AsyncMock()
        mock_repo_instance.get_filename.return_value = filename

        # Mock the ImageRepository constructor to return our instance
        with patch('Backend.app.api.images.ImageRepository', return_value=mock_repo_instance):
            mock_path = MagicMock()
            with patch('Backend.app.api.images.image_exists', return_value=True):
                with patch('Backend.app.api.images.get_image_path', return_value=mock_path):
                    with patch('Backend.app.api.images.FileResponse') as mock_file_response:
                        mock_file_response.return_value = MagicMock(
                            status_code=200,
                            headers={"Content-Type": "image/jpeg"}
                        )

                        response = client.get(f"/api/images/{image_id}")

                        assert response.status_code == 200
                        mock_repo_instance.get_filename.assert_called_once_with(image_id)

    def test_get_image_file_not_found(self, client_with_db_mock):
        """Test downloading image when file not found in database."""
        client, mock_repo = client_with_db_mock

        # Arrange
        image_id = "nonexistent-123"

        # Create a mock ImageRepository instance that returns None
        mock_repo_instance = AsyncMock()
        mock_repo_instance.get_filename.return_value = None

        with patch('Backend.app.api.images.ImageRepository', return_value=mock_repo_instance):
            # Act
            response = client.get(f"/api/images/{image_id}")

            # Assert
            assert response.status_code == 404
            data = response.json()
            assert data["detail"] == "Image not found"
            mock_repo_instance.get_filename.assert_called_once_with(image_id)

    def test_get_image_content_disposition_ascii(self, client_with_db_mock):
        """Test Content-Disposition header with ASCII filename."""
        from Backend.app.api.images import content_disposition

        # Test ASCII filename
        result = content_disposition("test_meme.jpg")
        assert "filename=\"test_meme.jpg\"" in result
        assert "filename*=UTF-8''test_meme.jpg" in result
        assert "inline" in result

    def test_get_image_content_disposition_unicode(self, client_with_db_mock):
        """Test Content-Disposition header with Unicode filename."""
        from Backend.app.api.images import content_disposition

        # Test Unicode filename
        result = content_disposition("мем_тест.jpg")
        assert "inline" in result
        assert "filename*=UTF-8''" in result
        # Verify URL encoding of Cyrillic characters
        assert "%D0%BC%D0%B5%D0%BC" in result  # encoded мем

    @pytest.mark.parametrize("prod", [False, True])
    def test_get_image_is_named_by_its_id_on_prod(self, client_with_db_mock, monkeypatch, prod):
        """The route is open and cannot tell who asks, so on prod nobody gets the file name, only its extension."""
        client, _ = client_with_db_mock
        monkeypatch.setattr('Backend.app.api.images.is_prod', lambda: prod)
        image_id = "0f8fad5b-d9cb-469f-a165-70867728950e"
        repo = AsyncMock()
        repo.get_filename.return_value = "Jane Doe passport.PNG"

        with patch('Backend.app.api.images.ImageRepository', return_value=repo), \
                patch('Backend.app.api.images.image_exists', return_value=True), \
                patch('Backend.app.api.images.get_image_path', return_value=MagicMock()), \
                patch('Backend.app.api.images.FileResponse') as file_response:
            file_response.return_value = Response()
            assert client.get(f"/api/images/{image_id.upper()}").status_code == 200

        disposition = file_response.call_args.kwargs["headers"]["Content-Disposition"]
        expected = f"{image_id}.png" if prod else "Jane%20Doe%20passport.PNG"
        assert disposition.endswith(f"filename*=UTF-8''{expected}")
        assert ("passport" in disposition) is not prod

    def test_get_image_mime_type_detection(self, client_with_db_mock):
        """Test MIME type detection for different file extensions."""
        client, mock_repo = client_with_db_mock

        test_cases = [
            ("image.jpg", "image/jpeg"),
            ("image.png", "image/png"),
            ("image.gif", "image/gif"),
            ("image.webp", "image/webp"),
        ]

        for filename, expected_mime in test_cases:
            # Arrange
            mock_repo_instance = AsyncMock()
            mock_repo_instance.get_filename.return_value = filename

            with patch('Backend.app.api.images.ImageRepository', return_value=mock_repo_instance):
                mock_path = MagicMock()
                with patch('Backend.app.api.images.image_exists', return_value=True):
                    with patch('Backend.app.api.images.get_image_path', return_value=mock_path):
                        with patch('Backend.app.api.images.FileResponse') as mock_file_response:
                            mock_file_response.return_value = MagicMock(status_code=200)

                            response = client.get(f"/api/images/test-{filename}")

                            assert response.status_code == 200


class TestFlaggedHydration:
    """Tests that flagged flag is correctly populated in list responses."""

    def test_search_returns_excluded_flag(self, client, mock_image_service):
        """Test that search results include flagged flag."""
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="1",
                    imageUrl="/api/images/1",
                    originalFileName="excluded.jpg",
                    flagged=True
                ),
                Meme(
                    id="2",
                    imageUrl="/api/images/2",
                    originalFileName="normal.jpg",
                    flagged=False
                ),
            ],
            facets=[],
            nextCursor=None,
            hasNext=False
        )
        mock_image_service.search.return_value = mock_response

        response = client.get("/api/images")
        data = response.json()

        assert response.status_code == 200
        assert len(data["items"]) == 2
        assert data["items"][0]["flagged"] is True
        assert data["items"][1]["flagged"] is False

    def test_similar_returns_excluded_flag(self, client, mock_image_service):
        """Test that similar images include flagged flag."""
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="similar-1",
                    imageUrl="/api/images/similar-1",
                    originalFileName="similar1.jpg",
                    flagged=True
                ),
            ],
            facets=[],
            nextCursor=None,
            hasNext=False
        )
        mock_image_service.get_similar.return_value = mock_response

        response = client.get("/api/images/test-id/similar")
        data = response.json()

        assert response.status_code == 200
        assert len(data["items"]) == 1
        assert data["items"][0]["flagged"] is True

    def test_untagged_returns_excluded_flag(self, client, mock_image_service):
        """Test that untagged images include flagged flag."""
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="untagged-1",
                    imageUrl="/api/images/untagged-1",
                    originalFileName="untagged1.jpg",
                    flagged=False
                ),
            ],
            facets=[],
            nextCursor=None,
            hasNext=False
        )
        mock_image_service.get_untagged.return_value = mock_response

        response = client.get("/api/images/untagged")
        data = response.json()

        assert response.status_code == 200
        assert len(data["items"]) == 1
        assert data["items"][0]["flagged"] is False

    def test_duplicates_returns_excluded_flag(self, client, mock_image_service):
        """Test that duplicate images include flagged flag for both images."""
        mock_response = MemeSearchResponse(
            items=[
                Meme(
                    id="dup-1a",
                    imageUrl="/api/images/dup-1a",
                    originalFileName="dup1a.jpg",
                    flagged=True
                ),
                Meme(
                    id="dup-1b",
                    imageUrl="/api/images/dup-1b",
                    originalFileName="dup1b.jpg",
                    flagged=False
                ),
            ],
            facets=[],
            nextCursor=None,
            hasNext=False
        )
        mock_image_service.get_duplicates_clustered.return_value = mock_response

        response = client.get("/api/images/duplicates")
        data = response.json()

        assert response.status_code == 200
        assert len(data["items"]) == 2
        assert data["items"][0]["flagged"] is True
        assert data["items"][1]["flagged"] is False

    def test_get_meme_returns_excluded_flag(self, client, mock_image_service):
        """Test that single meme details include flagged flag."""
        mock_meme = Meme(
            id="123",
            imageUrl="/api/images/123",
            originalFileName="test.jpg",
            flagged=True
        )
        mock_image_service.get_meme.return_value = mock_meme

        response = client.get("/api/images/meme/123")
        data = response.json()

        assert response.status_code == 200
        assert data["flagged"] is True


class TestApproveDescription:
    """Tests for PUT /api/images/{image_id}/descriptions/{prompt_key}/approve endpoint."""

    def test_approve_success(self, client, mock_image_service):
        mock_image_service.approve_description_feedback.return_value = "approved"

        response = client.put("/api/images/123/descriptions/general_description/approve")

        assert response.status_code == 200
        assert response.json() == {"feedback": "approved"}
        mock_image_service.approve_description_feedback.assert_called_once_with("123", "general_description")

    def test_approve_toggle_clears(self, client, mock_image_service):
        mock_image_service.approve_description_feedback.return_value = None

        response = client.put("/api/images/123/descriptions/general_description/approve")

        assert response.status_code == 200
        assert response.json() == {"feedback": None}

    def test_approve_not_found(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.approve_description_feedback.side_effect = HTTPException(
            status_code=404, detail="Description not found"
        )

        response = client.put("/api/images/123/descriptions/unknown_prompt/approve")

        assert response.status_code == 404


class TestRejectDescription:
    """Tests for PUT /api/images/{image_id}/descriptions/{prompt_key}/reject endpoint."""

    def test_reject_success(self, client, mock_image_service):
        mock_image_service.reject_description_feedback.return_value = "rejected"

        response = client.put("/api/images/123/descriptions/general_description/reject")

        assert response.status_code == 200
        assert response.json() == {"feedback": "rejected"}
        mock_image_service.reject_description_feedback.assert_called_once_with("123", "general_description")

    def test_reject_toggle_clears(self, client, mock_image_service):
        mock_image_service.reject_description_feedback.return_value = None

        response = client.put("/api/images/123/descriptions/general_description/reject")

        assert response.status_code == 200
        assert response.json() == {"feedback": None}

    def test_reject_not_found(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.reject_description_feedback.side_effect = HTTPException(
            status_code=404, detail="Description not found"
        )

        response = client.put("/api/images/123/descriptions/unknown_prompt/reject")

        assert response.status_code == 404


class TestDismissDuplicateCluster:
    """Tests for POST /api/images/duplicates/clusters/{cluster_id}/dismiss."""

    def test_dismiss_success(self, client, mock_image_service):
        mock_image_service.dismiss_cluster.return_value = [
            (uuid.UUID("11111111-1111-1111-1111-111111111111"),
             uuid.UUID("22222222-2222-2222-2222-222222222222")),
        ]

        response = client.post("/api/images/duplicates/clusters/141/dismiss")

        assert response.status_code == 200
        data = response.json()
        assert data["pairs"] == [{
            "image_id1": "11111111-1111-1111-1111-111111111111",
            "image_id2": "22222222-2222-2222-2222-222222222222",
        }]
        mock_image_service.dismiss_cluster.assert_called_once_with(141, None)

    def test_dismiss_not_found(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.dismiss_cluster.side_effect = HTTPException(
            status_code=404, detail="Cluster 999 not found"
        )

        response = client.post("/api/images/duplicates/clusters/999/dismiss")

        assert response.status_code == 404

    def test_dismiss_with_member_ids(self, client, mock_image_service):
        mock_image_service.dismiss_cluster.return_value = [
            (uuid.UUID("11111111-1111-1111-1111-111111111111"),
             uuid.UUID("22222222-2222-2222-2222-222222222222")),
        ]

        response = client.post(
            "/api/images/duplicates/clusters/141/dismiss",
            json={"member_ids": [
                "11111111-1111-1111-1111-111111111111",
                "22222222-2222-2222-2222-222222222222",
            ]},
        )

        assert response.status_code == 200
        mock_image_service.dismiss_cluster.assert_called_once_with(
            141,
            [uuid.UUID("11111111-1111-1111-1111-111111111111"),
             uuid.UUID("22222222-2222-2222-2222-222222222222")],
        )

    def test_dismiss_with_empty_member_ids_returns_400(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.dismiss_cluster.side_effect = HTTPException(
            status_code=400, detail="Need at least 2 members to dismiss a subset"
        )

        response = client.post(
            "/api/images/duplicates/clusters/141/dismiss",
            json={"member_ids": []},
        )

        assert response.status_code == 400
        mock_image_service.dismiss_cluster.assert_called_once_with(141, [])

    def test_dismiss_with_malformed_uuid_returns_422(self, client, mock_image_service):
        response = client.post(
            "/api/images/duplicates/clusters/141/dismiss",
            json={"member_ids": ["not-a-uuid"]},
        )

        assert response.status_code == 422


class TestUndoDismissDuplicates:
    """Tests for POST /api/images/duplicates/pairs/undo-dismiss."""

    def test_undo_success(self, client, mock_image_service):
        mock_image_service.undo_dismiss.return_value = None

        response = client.post(
            "/api/images/duplicates/pairs/undo-dismiss",
            json={"pairs": [{
                "image_id1": "11111111-1111-1111-1111-111111111111",
                "image_id2": "22222222-2222-2222-2222-222222222222",
            }]},
        )

        assert response.status_code == 200
        mock_image_service.undo_dismiss.assert_called_once()
        called_pairs = mock_image_service.undo_dismiss.call_args.args[0]
        assert called_pairs == [(
            uuid.UUID("11111111-1111-1111-1111-111111111111"),
            uuid.UUID("22222222-2222-2222-2222-222222222222"),
        )]


class TestClusterSimilarity:
    """Tests for GET /api/images/duplicates/clusters/{cluster_id}/similarity."""

    A = uuid.UUID("11111111-1111-1111-1111-111111111111")
    B = uuid.UUID("22222222-2222-2222-2222-222222222222")

    def test_similarity_success(self, client, mock_image_service):
        mock_image_service.get_cluster_pair_details.return_value = ClusterPairDetails(
            pairs=[ClusterPairDetail(self.A, self.B, 0.75, [(0.03, "clip"), (0.08, "ocr_text")])],
            capped=False,
        )

        response = client.get("/api/images/duplicates/clusters/141/similarity")

        assert response.status_code == 200
        assert response.json() == {
            "pairs": [{
                "image_id1": str(self.A), "image_id2": str(self.B), "overlap": 0.75,
                "candidates": [
                    {"distance": 0.03, "source": "clip"},
                    {"distance": 0.08, "source": "ocr_text"},
                ],
            }],
            "capped": False,
        }
        mock_image_service.get_cluster_pair_details.assert_awaited_once_with(141)

    def test_null_overlap_and_no_candidates(self, client, mock_image_service):
        mock_image_service.get_cluster_pair_details.return_value = ClusterPairDetails(
            pairs=[ClusterPairDetail(self.A, self.B, None, [])], capped=False,
        )

        data = client.get("/api/images/duplicates/clusters/141/similarity").json()

        assert data["pairs"][0]["overlap"] is None
        assert data["pairs"][0]["candidates"] == []

    def test_capped_cluster_has_no_pairs(self, client, mock_image_service):
        mock_image_service.get_cluster_pair_details.return_value = ClusterPairDetails(pairs=[], capped=True)

        data = client.get("/api/images/duplicates/clusters/141/similarity").json()

        assert data == {"pairs": [], "capped": True}

    def test_response_is_not_cached(self, client, mock_image_service):
        mock_image_service.get_cluster_pair_details.return_value = ClusterPairDetails(pairs=[], capped=False)

        response = client.get("/api/images/duplicates/clusters/141/similarity")

        assert "no-store" in response.headers["cache-control"]


class TestListDuplicateDecisions:
    """Tests for GET /api/images/duplicates/decisions."""

    def test_list_success(self, client, mock_image_service):
        mock_image_service.list_duplicate_decisions.return_value = (
            [(uuid.UUID("11111111-1111-1111-1111-111111111111"), "a.jpg",
              uuid.UUID("22222222-2222-2222-2222-222222222222"), "b.jpg",
              datetime(2026, 8, 19, tzinfo=timezone.utc))],
            1,
        )

        response = client.get("/api/images/duplicates/decisions")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["items"][0]["filename1"] == "a.jpg"
        mock_image_service.list_duplicate_decisions.assert_called_once_with(limit=20, offset=0)

    def test_list_with_pagination_params(self, client, mock_image_service):
        mock_image_service.list_duplicate_decisions.return_value = ([], 0)

        response = client.get("/api/images/duplicates/decisions", params={"limit": 5, "offset": 10})

        assert response.status_code == 200
        mock_image_service.list_duplicate_decisions.assert_called_once_with(limit=5, offset=10)


class TestGetTrendingImages:
    """Tests for GET /api/images/trending endpoint."""

    @staticmethod
    def _response():
        from Backend.app.types.generated.trendingmemeitem import Schema as TrendingMemeItem
        from Backend.app.types.generated.trendingmemesresponse import Schema as TrendingMemesResponse
        meme = Meme(id="t-1", imageUrl="/api/images/t-1", text=[], tags=[], originalFileName="t1.jpg", flagged=False)
        return TrendingMemesResponse(items=[TrendingMemeItem(meme=meme, popularity=5)], nextCursor="c1", hasNext=True)

    def test_success_shape_defaults_and_no_cache_headers(self, client, mock_image_service):
        mock_image_service.get_trending.return_value = self._response()

        response = client.get("/api/images/trending")

        assert response.status_code == 200
        data = response.json()
        assert data["items"][0]["meme"]["id"] == "t-1"
        assert data["items"][0]["popularity"] == 5
        assert data["nextCursor"] == "c1" and data["hasNext"] is True
        assert "facets" not in data
        assert "no-cache" in response.headers["cache-control"]
        assert mock_image_service.get_trending.call_args.kwargs == {"cursor": None, "limit": 36, "window": "all"}
        assert "windowGain" not in data["items"][0]

    def test_passes_cursor_and_limit(self, client, mock_image_service):
        mock_image_service.get_trending.return_value = self._response()

        client.get("/api/images/trending", params={"limit": 100, "cursor": "abc"})

        assert mock_image_service.get_trending.call_args.kwargs == {"cursor": "abc", "limit": 100, "window": "all"}

    def test_all_window_response_keeps_null_next_cursor_and_omits_window_gain(self, client, mock_image_service):
        from Backend.app.types.generated.trendingmemeitem import Schema as TrendingMemeItem
        from Backend.app.types.generated.trendingmemesresponse import Schema as TrendingMemesResponse
        meme = Meme(id="t-1", imageUrl="/api/images/t-1", text=[], tags=[], originalFileName="t1.jpg", flagged=False)
        mock_image_service.get_trending.return_value = TrendingMemesResponse(
            items=[TrendingMemeItem(meme=meme, popularity=5)], nextCursor=None, hasNext=False)

        data = client.get("/api/images/trending").json()

        assert set(data) == {"items", "nextCursor", "hasNext"} and data["nextCursor"] is None
        assert set(data["items"][0]) == {"meme", "popularity"}
        assert "clusterId" in data["items"][0]["meme"]   # nested nulls are still sent, as before

    def test_30d_window_is_passed_and_items_carry_window_gain(self, client, mock_image_service):
        from Backend.app.types.generated.trendingmemeitem import Schema as TrendingMemeItem
        from Backend.app.types.generated.trendingmemesresponse import Schema as TrendingMemesResponse
        meme = Meme(id="t-1", imageUrl="/api/images/t-1", text=[], tags=[], originalFileName="t1.jpg", flagged=False)
        mock_image_service.get_trending.return_value = TrendingMemesResponse(
            items=[TrendingMemeItem(meme=meme, popularity=5, windowGain=3)], nextCursor=None, hasNext=False)

        response = client.get("/api/images/trending", params={"window": "30d"})

        assert response.status_code == 200
        assert response.json()["items"][0]["windowGain"] == 3
        assert mock_image_service.get_trending.call_args.kwargs["window"] == "30d"

    def test_trending_with_window_is_not_captured_by_image_id_route(self, client, mock_image_service):
        mock_image_service.get_trending.return_value = self._response()

        response = client.get("/api/images/trending?window=30d")

        assert response.status_code == 200
        mock_image_service.get_trending.assert_called_once()
        mock_image_service.get_image_by_id.assert_not_called()

    @pytest.mark.parametrize("window", ["7d", "", "ALL"])
    def test_unknown_window_is_422(self, client, mock_image_service, window):
        response = client.get("/api/images/trending", params={"window": window})

        assert response.status_code == 422
        mock_image_service.get_trending.assert_not_called()

    @pytest.mark.parametrize("limit", [0, 101])
    def test_limit_out_of_range_is_422(self, client, mock_image_service, limit):
        response = client.get("/api/images/trending", params={"limit": limit})

        assert response.status_code == 422
        mock_image_service.get_trending.assert_not_called()


class TestMemeImpressions:
    """Tests for GET /api/images/meme/{image_id}/impressions."""

    ID = "550e8400-e29b-41d4-a716-446655440000"

    def test_get_returns_five_camel_case_keys(self, client, mock_image_service):
        from Backend.app.types.generated.memeimpressions import Schema as MemeImpressions
        mock_image_service.get_impressions.return_value = MemeImpressions(
            imageId=self.ID, count=12, countWindow=5, windowDays=30,
            lastShownAt=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc))

        response = client.get(f"/api/images/meme/{self.ID}/impressions")

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"imageId", "count", "countWindow", "windowDays", "lastShownAt"}
        assert (body["count"], body["countWindow"], body["windowDays"]) == (12, 5, 30)
        assert "no-cache" in response.headers["cache-control"]
        mock_image_service.get_impressions.assert_called_once_with(self.ID)

    def test_get_with_no_impressions_has_null_last_shown_at(self, client, mock_image_service):
        from Backend.app.types.generated.memeimpressions import Schema as MemeImpressions
        mock_image_service.get_impressions.return_value = MemeImpressions(
            imageId=self.ID, count=0, countWindow=0, windowDays=30, lastShownAt=None)
        assert client.get(f"/api/images/meme/{self.ID}/impressions").json()["lastShownAt"] is None

    def test_service_404_maps_to_404(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.get_impressions.side_effect = HTTPException(status_code=404, detail="Image not found")
        assert client.get("/api/images/meme/nope/impressions").status_code == 404

    def test_there_is_no_write_route(self, client, mock_image_service):
        assert client.post(f"/api/images/meme/{self.ID}/impressions").status_code == 405


class TestMemeSaves:
    """Tests for POST/GET /api/images/meme/{image_id}/saves."""

    ID = "550e8400-e29b-41d4-a716-446655440000"

    def test_post_answers_204_empty_and_records_once(self, client, mock_image_service):
        mock_image_service.record_save.return_value = None

        response = client.post(f"/api/images/meme/{self.ID}/saves")

        assert response.status_code == 204
        assert response.content == b""
        assert "no-cache" in response.headers["cache-control"]
        mock_image_service.record_save.assert_called_once_with(self.ID, None)

    def test_post_passes_the_search_id_query_parameter(self, client, mock_image_service):
        mock_image_service.record_save.return_value = None

        response = client.post(f"/api/images/meme/{self.ID}/saves?searchId=abc-123")

        assert response.status_code == 204
        mock_image_service.record_save.assert_called_once_with(self.ID, "abc-123")

    def test_get_returns_three_camel_case_keys(self, client, mock_image_service):
        from Backend.app.types.generated.memesaves import Schema as MemeSaves
        mock_image_service.get_saves.return_value = MemeSaves(
            imageId=self.ID, count=2, lastSavedAt=datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc))

        response = client.get(f"/api/images/meme/{self.ID}/saves")

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"imageId", "count", "lastSavedAt"}
        assert body["imageId"] == self.ID and body["count"] == 2 and body["lastSavedAt"] is not None
        assert "no-cache" in response.headers["cache-control"]
        mock_image_service.get_saves.assert_called_once_with(self.ID)

    def test_get_with_no_saves_has_null_last_saved_at(self, client, mock_image_service):
        from Backend.app.types.generated.memesaves import Schema as MemeSaves
        mock_image_service.get_saves.return_value = MemeSaves(imageId=self.ID, count=0, lastSavedAt=None)
        assert client.get(f"/api/images/meme/{self.ID}/saves").json() == {
            "imageId": self.ID, "count": 0, "lastSavedAt": None}

    def test_service_404_maps_to_404(self, client, mock_image_service):
        from fastapi import HTTPException
        mock_image_service.record_save.side_effect = HTTPException(status_code=404, detail="Image not found")
        mock_image_service.get_saves.side_effect = HTTPException(status_code=404, detail="Image not found")
        assert client.post("/api/images/meme/nope/saves").status_code == 404
        assert client.get("/api/images/meme/nope/saves").status_code == 404


class TestImageCaching:
    """#343: prod image bytes are cached for a day and then revalidated, so a hidden meme stops being shown."""

    IMAGE_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"

    @pytest.fixture
    def serve(self, monkeypatch, tmp_path):
        """get(prod, filename="a.jpg", **request) against a real file; the repository answers `filename`."""
        from Backend.app.api.images import get_async_db

        picture = tmp_path / "a.jpg"
        picture.write_bytes(b"JPEG-BYTES")

        async def db():
            yield AsyncMock()

        app.dependency_overrides[get_async_db] = db

        def get(prod, filename="a.jpg", headers=None):
            monkeypatch.setattr("config.stage.STAGE", "prod" if prod else "dev")
            repo = AsyncMock()
            repo.get_filename.return_value = filename
            with patch("Backend.app.api.images.ImageRepository", return_value=repo), \
                    patch("Backend.app.api.images.image_exists", return_value=True), \
                    patch("Backend.app.api.images.get_image_path", return_value=picture):
                return TestClient(app).get(f"/api/images/{self.IMAGE_ID}", headers=headers or {})

        yield get
        app.dependency_overrides.clear()

    def test_prod_caches_for_a_day_with_an_etag(self, serve):
        response = serve(prod=True)
        assert response.status_code == 200 and response.content == b"JPEG-BYTES"
        assert response.headers["cache-control"] == "public, max-age=86400"
        assert response.headers["etag"].startswith('"')

    @pytest.mark.parametrize("form", ["{}", "W/{}", '"other", {}', "*"])
    def test_a_matching_tag_is_304_without_a_body(self, serve, form):
        etag = serve(prod=True).headers["etag"]
        response = serve(prod=True, headers={"If-None-Match": form.format(etag)})
        assert response.status_code == 304 and response.content == b""
        assert response.headers["etag"] == etag
        assert response.headers["cache-control"] == "public, max-age=86400"

    def test_a_stale_tag_gets_the_file(self, serve):
        assert serve(prod=True, headers={"If-None-Match": '"old"'}).status_code == 200

    def test_a_hidden_image_is_404_even_to_a_revalidation(self, serve):
        etag = serve(prod=True).headers["etag"]
        response = serve(prod=True, filename=None, headers={"If-None-Match": etag})
        assert response.status_code == 404

    @pytest.mark.parametrize("form", ["x{}", "{}x", '"a", x{}'])
    def test_a_tag_that_only_contains_the_current_one_gets_the_file(self, serve, form):
        etag = serve(prod=True).headers["etag"]
        assert serve(prod=True, headers={"If-None-Match": form.format(etag)}).status_code == 200

    def test_a_piece_of_the_current_tag_gets_the_file(self, serve):
        etag = serve(prod=True).headers["etag"]
        assert serve(prod=True, headers={"If-None-Match": etag[1:-1]}).status_code == 200

    @pytest.mark.parametrize("change", ["time", "size"])
    def test_a_changed_file_gets_a_new_tag(self, serve, tmp_path, change):
        picture = tmp_path / "a.jpg"
        before = serve(prod=True).headers["etag"]
        stat = picture.stat()
        if change == "size":
            picture.write_bytes(b"JPEG-BYTES-AND-MORE")
        os.utime(picture, ns=(stat.st_atime_ns, stat.st_mtime_ns + (10 ** 9 if change == "time" else 0)))
        response = serve(prod=True, headers={"If-None-Match": before})
        assert response.status_code == 200 and response.headers["etag"] != before

    def test_a_304_is_counted(self, serve, monkeypatch):
        etag = serve(prod=True).headers["etag"]
        counted = []
        monkeypatch.setattr("Backend.app.api.images.metrics_enabled", lambda: True)
        monkeypatch.setattr("Backend.app.observability.metrics.record_image", counted.append)
        assert serve(prod=True, headers={"If-None-Match": etag}).status_code == 304
        assert 304 in counted

    def test_a_file_that_cannot_be_statted_for_the_tag_is_still_served(self, serve, monkeypatch):
        def refuse(stat_result):
            raise OSError("gone")

        monkeypatch.setattr("Backend.app.api.images.image_etag", refuse)
        response = serve(prod=True)
        assert response.status_code == 200 and response.content == b"JPEG-BYTES"

    def test_dev_is_unchanged(self, serve):
        etag = serve(prod=False).headers["etag"]
        response = serve(prod=False, headers={"If-None-Match": etag})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
