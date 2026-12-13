"""
Tests for the ingestion endpoints (Tier A/B review — see
docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md).
"""
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock

from Backend.app.api.ingestion import router as ingestion_router

app = FastAPI()
app.include_router(ingestion_router, prefix="/api")


@pytest.fixture
def mock_service():
    return AsyncMock()


@pytest.fixture
def client(mock_service):
    async def override_get_ingestion_service():
        yield mock_service

    from Backend.app.api.ingestion import get_ingestion_service
    app.dependency_overrides[get_ingestion_service] = override_get_ingestion_service

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


class TestGetRunStatus:
    def test_returns_run_status(self, client, mock_service):
        mock_service.get_run_status.return_value = {
            "run_id": str(uuid.uuid4()), "status": "started", "stage": "tier_a_review",
            "stats": {"intake": 3}, "tier_remaining": None, "blocked_total": None,
            "created_at": datetime.now(timezone.utc), "completed_at": None,
        }

        response = client.get("/api/ingestion/run")

        assert response.status_code == 200
        assert response.json()["status"] == "started"
        assert response.json()["stage"] == "tier_a_review"

    def test_returns_review_progress_fields(self, client, mock_service):
        mock_service.get_run_status.return_value = {
            "run_id": str(uuid.uuid4()), "status": "started", "stage": "tier_b_review",
            "stats": {}, "tier_remaining": 12, "blocked_total": 20,
            "created_at": datetime.now(timezone.utc), "completed_at": None,
        }

        response = client.get("/api/ingestion/run")

        assert response.status_code == 200
        body = response.json()
        assert body["tier_remaining"] == 12
        assert body["blocked_total"] == 20


class TestListPending:
    def test_returns_pending_images(self, client, mock_service):
        image_id = str(uuid.uuid4())
        mock_service.list_pending.return_value = [
            {"image_id": image_id, "filename": "new.jpg", "created_at": datetime.now(timezone.utc)},
        ]

        response = client.get("/api/ingestion/pending")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["image_id"] == image_id
        assert data[0]["filename"] == "new.jpg"


class TestListClusters:
    def test_returns_cluster_page_for_tier(self, client, mock_service):
        mock_service.list_clusters.return_value = {
            "items": [{
                "members": [
                    {"image_id": "11111111-1111-1111-1111-111111111111", "filename": "a.jpg",
                     "status": "pending", "ocr_text": "Не смешно", "text_heavy": True},
                ],
                "edges": [
                    {"image_id1": "11111111-1111-1111-1111-111111111111",
                     "image_id2": "22222222-2222-2222-2222-222222222222",
                     "distance": 0.03, "match_source": "cross_corpus", "distance_source": "ocr_text"},
                ],
                "total_members": 1,
            }],
            "next_cursor": "0.05|11111111-1111-1111-1111-111111111111",
            "has_next": True,
        }
        response = client.get("/api/ingestion/clusters/tier_a")
        assert response.status_code == 200
        body = response.json()
        assert body["has_next"] is True
        assert body["next_cursor"] == "0.05|11111111-1111-1111-1111-111111111111"
        assert body["items"][0]["members"][0]["ocr_text"] == "Не смешно"
        assert body["items"][0]["members"][0]["text_heavy"] is True
        assert body["items"][0]["edges"][0]["distance_source"] == "ocr_text"  # in the cluster test
        mock_service.list_clusters.assert_awaited_once_with("tier_a", batch_id=None, cursor=None, limit=40)

    def test_member_defaults_text_heavy_to_false_when_service_omits_it(self, client, mock_service):
        # A response_model field with no matching key in the service's dict must still
        # serialize -- this is exactly the shape a stale/unwired response model would silently
        # drop the new field for, so the default matters as much as the True case above.
        mock_service.list_clusters.return_value = {
            "items": [{
                "members": [
                    {"image_id": "11111111-1111-1111-1111-111111111111", "filename": "a.jpg",
                     "status": "pending", "ocr_text": None},
                ],
                "edges": [],
                "total_members": 1,
            }],
            "next_cursor": None,
            "has_next": False,
        }
        response = client.get("/api/ingestion/clusters/tier_a")
        assert response.json()["items"][0]["members"][0]["text_heavy"] is False

    def test_forwards_cursor_and_limit(self, client, mock_service):
        mock_service.list_clusters.return_value = {"items": [], "next_cursor": None, "has_next": False}
        response = client.get("/api/ingestion/clusters/tier_b?cursor=0.1%7Cabc&limit=10")
        assert response.status_code == 200
        mock_service.list_clusters.assert_awaited_once_with("tier_b", batch_id=None, cursor="0.1|abc", limit=10)

    def test_rejects_out_of_range_limit(self, client, mock_service):
        assert client.get("/api/ingestion/clusters/tier_a?limit=0").status_code == 422
        assert client.get("/api/ingestion/clusters/tier_a?limit=999").status_code == 422

    def test_rejects_unknown_tier(self, client, mock_service):
        assert client.get("/api/ingestion/clusters/tier_z").status_code == 422


class TestResolveCluster:
    def test_applies_reject_and_keep_decisions(self, client, mock_service):
        reject_id = str(uuid.uuid4())
        keep_id = str(uuid.uuid4())
        mock_service.resolve.return_value = {
            "rejected": [reject_id], "kept": [keep_id], "failed": [], "move_failed": [],
        }

        response = client.post(
            "/api/ingestion/clusters/tier_a/resolve",
            json={"decisions": [
                {"image_id": reject_id, "decision": "reject"},
                {"image_id": keep_id, "decision": "keep"},
            ]},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["rejected"] == [reject_id]
        assert data["kept"] == [keep_id]
        assert data["failed"] == []
        assert data["move_failed"] == []

    def test_returns_failed_and_move_failed_entries(self, client, mock_service):
        failed_id = str(uuid.uuid4())
        move_failed_id = str(uuid.uuid4())
        mock_service.resolve.return_value = {
            "rejected": [move_failed_id],
            "kept": [],
            "failed": [{"image_id": failed_id, "decision": "keep", "error": "db down"}],
            "move_failed": [{"image_id": move_failed_id, "error": "file locked"}],
        }

        response = client.post(
            "/api/ingestion/clusters/tier_a/resolve",
            json={"decisions": [
                {"image_id": failed_id, "decision": "keep"},
                {"image_id": move_failed_id, "decision": "reject"},
            ]},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["failed"] == [{"image_id": failed_id, "decision": "keep", "error": "db down"}]
        assert data["move_failed"] == [{"image_id": move_failed_id, "error": "file locked"}]

    def test_rejects_unknown_decision_value(self, client, mock_service):
        response = client.post(
            "/api/ingestion/clusters/tier_a/resolve",
            json={"decisions": [{"image_id": str(uuid.uuid4()), "decision": "maybe"}]},
        )

        assert response.status_code == 422  # pydantic Literal validation, service never called
        mock_service.resolve.assert_not_awaited()


class TestTierBReview:
    def test_returns_page(self, client, mock_service):
        mock_service.list_tier_b_review.return_value = {
            "items": [{
                "image": {"image_id": "s1", "filename": "s1.jpg", "status": "pending", "ocr_text": "t",
                          "text_heavy": False},
                "candidates": [{
                    "member": {"image_id": "c1", "filename": "c1.jpg", "status": "active", "ocr_text": None,
                              "text_heavy": True},
                    "distance": 0.08, "match_source": "cross_corpus", "distance_source": "ocr_text"}],
                "total_candidates": 5,
            }],
            "next_cursor": "0.08|s1", "has_next": True,
        }
        r = client.get("/api/ingestion/review/tier_b")
        assert r.status_code == 200
        b = r.json()
        assert b["items"][0]["image"]["image_id"] == "s1"
        assert b["items"][0]["image"]["text_heavy"] is False
        assert b["items"][0]["candidates"][0]["member"]["text_heavy"] is True
        assert b["items"][0]["candidates"][0]["distance"] == 0.08
        assert b["items"][0]["total_candidates"] == 5
        assert b["items"][0]["candidates"][0]["distance_source"] == "ocr_text"  # in the tier_b test
        assert b["has_next"] is True
        mock_service.list_tier_b_review.assert_awaited_once_with(batch_id=None, cursor=None, limit=40)

    def test_forwards_cursor_and_limit(self, client, mock_service):
        mock_service.list_tier_b_review.return_value = {"items": [], "next_cursor": None, "has_next": False}
        client.get("/api/ingestion/review/tier_b?cursor=0.1%7Cabc&limit=10")
        mock_service.list_tier_b_review.assert_awaited_once_with(batch_id=None, cursor="0.1|abc", limit=10)

    def test_rejects_bad_limit(self, client, mock_service):
        assert client.get("/api/ingestion/review/tier_b?limit=0").status_code == 422
        assert client.get("/api/ingestion/review/tier_b?limit=999").status_code == 422


class TestBulkIdParameter:
    def test_bulk_id_query_parameter_reaches_every_endpoint_that_works_on_a_bulk(self, client, mock_service):
        bulk = uuid.uuid4()
        mock_service.get_run_status.return_value = {
            "run_id": str(bulk), "bulk_name": "b", "status": "started", "stage": "hash_dedup", "stats": None,
            "tier_remaining": None, "blocked_total": None,
            "created_at": datetime.now(timezone.utc), "completed_at": None,
        }
        mock_service.list_pending.return_value = []
        mock_service.list_clusters.return_value = {"items": [], "next_cursor": None, "has_next": False}
        mock_service.list_tier_b_review.return_value = {"items": [], "next_cursor": None, "has_next": False}
        mock_service.resolve.return_value = {"rejected": [], "kept": [], "failed": [], "move_failed": []}

        body = client.get(f"/api/ingestion/run?bulk_id={bulk}").json()
        client.get(f"/api/ingestion/pending?bulk_id={bulk}")
        client.get(f"/api/ingestion/clusters/tier_a?bulk_id={bulk}")
        client.get(f"/api/ingestion/review/tier_b?bulk_id={bulk}")
        client.post(f"/api/ingestion/clusters/tier_a/resolve?bulk_id={bulk}", json={"decisions": []})

        assert body["bulk_name"] == "b"
        mock_service.get_run_status.assert_awaited_once_with(batch_id=bulk)
        mock_service.list_pending.assert_awaited_once_with(batch_id=bulk)
        mock_service.list_clusters.assert_awaited_once_with("tier_a", batch_id=bulk, cursor=None, limit=40)
        mock_service.list_tier_b_review.assert_awaited_once_with(batch_id=bulk, cursor=None, limit=40)
        mock_service.resolve.assert_awaited_once_with("tier_a", [], batch_id=bulk)

    def test_bad_bulk_id_is_422(self, client, mock_service):
        assert client.get("/api/ingestion/run?bulk_id=nope").status_code == 422


class TestBulkResolutionErrors:
    """A real IngestionService over a stubbed bulk repository: the HTTP mapping of every resolution failure."""

    @pytest.fixture
    def failing_client(self):
        from Backend.app.api.ingestion import get_ingestion_service
        from Backend.app.services.ingestion_service import IngestionService
        from repository.ingestion_bulks import BulkResolutionError

        state = {"code": "bulk_required"}

        class _Bulks:
            async def resolve(self, bulk_id):
                raise BulkResolutionError(state["code"], f"cannot resolve ({state['code']})")

        async def override():
            yield IngestionService(AsyncMock(), bulks=_Bulks())

        app.dependency_overrides[get_ingestion_service] = override
        with TestClient(app) as test_client:
            yield test_client, state
        app.dependency_overrides.clear()

    def test_two_open_bulks_without_id_is_409_bulk_required(self, failing_client):
        client, _ = failing_client
        for path in ("/api/ingestion/run", "/api/ingestion/pending", "/api/ingestion/clusters/tier_a",
                     "/api/ingestion/review/tier_b"):
            response = client.get(path)
            assert (path, response.status_code, response.json()["detail"]) == (path, 409, "bulk_required")

    def test_no_open_and_unknown_bulk_are_404(self, failing_client):
        client, state = failing_client
        for code in ("no_open_bulk", "unknown_bulk"):
            state["code"] = code
            assert client.get("/api/ingestion/pending").status_code == 404

    def test_closed_bulk_is_409_not_open(self, failing_client):
        client, state = failing_client
        state["code"] = "not_open"
        response = client.get(f"/api/ingestion/clusters/tier_a?bulk_id={uuid.uuid4()}")
        assert response.status_code == 409
        assert response.json()["detail"] != "bulk_required"

    def test_resolve_with_a_closed_bulk_is_refused_before_any_decision(self, failing_client):
        client, state = failing_client
        state["code"] = "not_open"
        response = client.post(f"/api/ingestion/clusters/tier_a/resolve?bulk_id={uuid.uuid4()}",
                               json={"decisions": [{"image_id": str(uuid.uuid4()), "decision": "keep"}]})
        assert response.status_code == 409


class TestUndoReject:
    def test_reverts_to_pending(self, client, mock_service):
        image_id = str(uuid.uuid4())
        mock_service.undo_reject.return_value = {"image_id": image_id, "status": "pending"}

        response = client.post(f"/api/ingestion/images/{image_id}/undo-reject")

        assert response.status_code == 200
        assert response.json()["status"] == "pending"
