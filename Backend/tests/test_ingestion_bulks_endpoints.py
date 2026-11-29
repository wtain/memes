"""Bulk list / get / start / merge endpoints (docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md)."""
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from Backend.app.api import ingestion as ingestion_api
from Backend.app.services.ingestion_service import IngestionService
from repository.ingestion_bulks import BulkResolutionError

TS = datetime(2026, 11, 29, 9, 0, 0, tzinfo=timezone.utc)
TS_JSON = "2026-11-29T09:00:00Z"
BULK_A = uuid.uuid4()
BULK_B = uuid.uuid4()

app = FastAPI()
app.include_router(ingestion_api.router, prefix="/api")


def _item(bulk_id=BULK_A, **over):
    base = {
        "id": str(bulk_id), "name": "bulk-1", "status": "open", "stage": "tier_a_review", "created_at": TS,
        "completed_at": None, "merged_into": None, "stats": {"registered": 4}, "pending_count": 4,
        "tier_remaining": 3, "job_running": False,
    }
    return {**base, **over}


def _item_json(bulk_id=BULK_A, **over):
    return {**_item(bulk_id, **over), "created_at": TS_JSON}


@pytest.fixture
def service():
    svc = AsyncMock()
    app.dependency_overrides[ingestion_api.get_ingestion_service] = lambda: svc
    yield svc
    app.dependency_overrides.clear()


@pytest.fixture
def admin():
    svc = AsyncMock()
    app.dependency_overrides[ingestion_api.get_admin_trigger_service] = lambda: svc
    yield svc
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class TestListAndGet:
    def test_list_shape_and_default_excludes_closed(self, client, service):
        service.list_bulks.return_value = [_item(), _item(BULK_B, job_running=True, tier_remaining=None)]
        r = client.get("/api/ingestion/bulks")
        assert r.status_code == 200
        assert r.json() == {"items": [_item_json(), _item_json(BULK_B, job_running=True, tier_remaining=None)]}
        service.list_bulks.assert_awaited_once_with(include_closed=False)

    def test_include_closed_is_forwarded(self, client, service):
        service.list_bulks.return_value = []
        assert client.get("/api/ingestion/bulks?include_closed=true").json() == {"items": []}
        service.list_bulks.assert_awaited_once_with(include_closed=True)

    def test_get_one(self, client, service):
        service.get_bulk.return_value = _item()
        assert client.get(f"/api/ingestion/bulks/{BULK_A}").json() == _item_json()
        service.get_bulk.assert_awaited_once_with(BULK_A)

    def test_get_unknown_is_404(self, client, service):
        service.get_bulk.side_effect = HTTPException(status_code=404, detail="no bulk")
        assert client.get(f"/api/ingestion/bulks/{BULK_A}").status_code == 404


class TestStart:
    def test_start_triggers_auto_prep_with_params_and_no_bulk_id(self, client, admin):
        admin.trigger_run.return_value = {"run_id": "r1", "status": "running"}
        r = client.post("/api/ingestion/bulks", json={"limit": 50, "name": "  holiday dump  "})
        assert r.status_code == 200
        assert r.json() == {"run_id": "r1", "status": "running"}
        admin.trigger_run.assert_awaited_once_with("ingest_auto_prep", params={"limit": 50, "name": "holiday dump"})

    def test_start_without_body_or_fields_uses_nulls(self, client, admin):
        admin.trigger_run.return_value = {"run_id": "r1", "status": "running"}
        assert client.post("/api/ingestion/bulks").status_code == 200
        assert client.post("/api/ingestion/bulks", json={}).status_code == 200
        for call in admin.trigger_run.await_args_list:
            assert call.kwargs["params"] == {"limit": None, "name": None}

    def test_blank_name_becomes_null(self, client, admin):
        admin.trigger_run.return_value = {"run_id": "r1", "status": "running"}
        client.post("/api/ingestion/bulks", json={"name": "   "})
        assert admin.trigger_run.await_args.kwargs["params"]["name"] is None

    @pytest.mark.parametrize("body", [{"limit": 0}, {"limit": -3}, {"limit": "x"}, {"name": "x" * 81}])
    def test_invalid_input_is_422(self, client, admin, body):
        assert client.post("/api/ingestion/bulks", json=body).status_code == 422
        admin.trigger_run.assert_not_awaited()

    def test_name_limit_counts_the_trimmed_name(self, client, admin):
        admin.trigger_run.return_value = {"run_id": "r1", "status": "running"}
        assert client.post("/api/ingestion/bulks", json={"name": "  " + "x" * 80 + "  "}).status_code == 200

    def test_already_running_409_passes_through(self, client, admin):
        admin.trigger_run.side_effect = HTTPException(status_code=409, detail="ingest_auto_prep is already running")
        r = client.post("/api/ingestion/bulks", json={})
        assert r.status_code == 409
        assert "already running" in r.json()["detail"]


class TestMerge:
    def test_merge_returns_target(self, client, service):
        service.merge_bulks.return_value = _item(BULK_B, pending_count=9)
        r = client.post(f"/api/ingestion/bulks/{BULK_A}/merge", json={"into": str(BULK_B)})
        assert r.status_code == 200
        assert r.json() == _item_json(BULK_B, pending_count=9)
        service.merge_bulks.assert_awaited_once_with(BULK_A, BULK_B)

    def test_merge_needs_a_uuid_body(self, client, service):
        assert client.post(f"/api/ingestion/bulks/{BULK_A}/merge", json={}).status_code == 422
        assert client.post(f"/api/ingestion/bulks/{BULK_A}/merge", json={"into": "nope"}).status_code == 422


def _real_service(bulks):
    repo = MagicMock()
    repo.session = MagicMock()
    return IngestionService(repo, bulks=bulks)


class TestServiceErrorMapping:
    async def test_merge_refusal_is_409_with_reason(self):
        bulks = AsyncMock()
        bulks.merge.side_effect = BulkResolutionError("not_open", "a job is running on one of the bulks")
        with pytest.raises(HTTPException) as e:
            await _real_service(bulks).merge_bulks(BULK_A, BULK_B)
        assert e.value.status_code == 409
        assert e.value.detail == "a job is running on one of the bulks"

    async def test_merge_of_a_busy_bulk_is_409_with_reason(self):
        bulks = AsyncMock()
        bulks.merge.side_effect = BulkResolutionError("busy", "bulk x is busy with another job -- try again shortly")
        with pytest.raises(HTTPException) as e:
            await _real_service(bulks).merge_bulks(BULK_A, BULK_B)
        assert e.value.status_code == 409
        assert "busy" in e.value.detail

    async def test_merge_unknown_bulk_is_404(self):
        bulks = AsyncMock()
        bulks.merge.side_effect = BulkResolutionError("unknown_bulk", "no ingestion bulk x")
        with pytest.raises(HTTPException) as e:
            await _real_service(bulks).merge_bulks(BULK_A, BULK_B)
        assert e.value.status_code == 404

    async def test_get_unknown_bulk_is_404(self):
        bulks = AsyncMock()
        bulks.get.return_value = None
        with pytest.raises(HTTPException) as e:
            await _real_service(bulks).get_bulk(BULK_A)
        assert e.value.status_code == 404

    async def test_list_builds_items_from_repository_helpers(self):
        bulk = SimpleNamespace(
            id=BULK_A, name="bulk-1", status="open", stage="hash_dedup", created_at=TS, completed_at=None,
            merged_into=None, stats={"x": 1})
        bulks = AsyncMock()
        bulks.list_recent.return_value = [bulk]
        bulks.pending_counts.return_value = {BULK_A: 7}
        bulks.running_bulk_ids.return_value = {BULK_A}
        items = await _real_service(bulks).list_bulks(include_closed=False)
        bulks.list_recent.assert_awaited_once_with(include_closed=False)
        assert items == [{
            "id": str(BULK_A), "name": "bulk-1", "status": "open", "stage": "hash_dedup", "created_at": TS,
            "completed_at": None, "merged_into": None, "stats": {"x": 1}, "pending_count": 7,
            "tier_remaining": None, "job_running": True,
        }]

    @pytest.mark.parametrize("path", ["/run", "/pending", "/clusters/tier_a", "/review/tier_b"])
    def test_review_endpoints_say_bulk_required_with_two_open_bulks(self, path):
        bulks = AsyncMock()
        bulks.resolve.side_effect = BulkResolutionError("bulk_required", "several bulks are open")
        bulks.get.return_value = None
        svc = _real_service(bulks)
        app.dependency_overrides[ingestion_api.get_ingestion_service] = lambda: svc
        try:
            with TestClient(app) as c:
                r = c.get("/api/ingestion" + path)
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 409
        assert r.json() == {"detail": "bulk_required"}

    def test_resolve_never_needs_a_bulk_but_checks_one_when_named(self):
        # Decisions are deliberately not scoped to the selected bulk (a cross-bulk pair settles both bulks).
        bulks = AsyncMock()
        bulks.resolve.side_effect = BulkResolutionError("unknown_bulk", "no ingestion bulk x")
        svc = _real_service(bulks)
        app.dependency_overrides[ingestion_api.get_ingestion_service] = lambda: svc
        body = {"decisions": [{"image_id": str(uuid.uuid4()), "decision": "keep"}]}
        try:
            with TestClient(app) as c:
                r = c.post(f"/api/ingestion/clusters/tier_a/resolve?bulk_id={BULK_A}", json=body)
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 404
        bulks.resolve.assert_awaited_once_with(BULK_A)
