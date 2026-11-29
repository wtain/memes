"""POST /api/admin/batches/{name}/run with optional bulk parameters, and AdminBatchService.trigger_run(params)."""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from Backend.app.api.admin import router as admin_router
from Backend.app.services.admin_batch_service import AdminBatchService, BULK_PARAMS
from repository.batch_runs import BatchAlreadyRunningError
from repository.ingestion_bulks import BulkResolutionError

BULK = uuid.uuid4()
app = FastAPI()
app.include_router(admin_router, prefix="/api")


class TestEndpointBody:
    @pytest.fixture
    def svc(self):
        s = AsyncMock()
        s.trigger_run.return_value = {"run_id": "r", "status": "running"}

        async def override():
            yield s

        from Backend.app.api.admin import get_admin_batch_service
        app.dependency_overrides[get_admin_batch_service] = override
        yield s
        app.dependency_overrides.clear()

    def test_body_is_optional_and_call_is_unchanged_without_it(self, svc):
        with TestClient(app) as c:
            assert c.post("/api/admin/batches/trends_batch/run").status_code == 200
        svc.trigger_run.assert_awaited_once_with("trends_batch")

    def test_empty_json_body_means_no_params(self, svc):
        with TestClient(app) as c:
            assert c.post("/api/admin/batches/trends_batch/run", json={}).status_code == 200
        svc.trigger_run.assert_awaited_once_with("trends_batch")

    def test_body_params_are_forwarded(self, svc):
        with TestClient(app) as c:
            r = c.post("/api/admin/batches/ingest_auto_prep/run",
                       json={"bulk_id": str(BULK), "limit": 5, "name": "x"})
        assert r.status_code == 200
        svc.trigger_run.assert_awaited_once_with(
            "ingest_auto_prep", params={"bulk_id": BULK, "limit": 5, "name": "x"})

    @pytest.mark.parametrize("body", [{"limit": 0}, {"bulk_id": "nope"}, {"name": "x" * 81}])
    def test_bad_values_are_422(self, svc, body):
        with TestClient(app) as c:
            assert c.post("/api/admin/batches/ingest_auto_prep/run", json=body).status_code == 422
        svc.trigger_run.assert_not_awaited()


@pytest.fixture
def registry():
    reg = MagicMock()

    def get(name):
        return {"module": f"batch.{name}", "kind": {"ingest_auto_prep": "ingestion_auto_prep"}.get(name, name)}

    reg.get.side_effect = get
    return reg


@pytest.fixture
def repo():
    r = AsyncMock()
    r.create_run.return_value = uuid.uuid4()
    return r


@pytest.fixture
def bulks():
    b = AsyncMock()
    b.resolve.return_value = MagicMock(id=BULK, stage="tier_b_review")
    return b


@pytest.fixture
def spawn(monkeypatch):
    fire = AsyncMock()
    monkeypatch.setattr("Backend.app.services.admin_batch_service.fire_and_forget", fire)
    captured = {}

    def fake_spawn(args, *a, **k):
        captured["args"] = args
        return MagicMock()

    monkeypatch.setattr("Backend.app.services.admin_batch_service.spawn_and_track", fake_spawn)
    return captured


@pytest.fixture
def service(repo, registry, bulks):
    return AdminBatchService(repo, AsyncMock(), registry, bulks=bulks)


class TestTriggerWithParams:
    def test_allowed_set_is_one_explicit_table(self):
        assert BULK_PARAMS == {
            "ingest_auto_prep": {"bulk_id", "limit", "name"},
            "ingest_find_duplicates_tier_b": {"bulk_id"},
            "ingest_text_filter": {"bulk_id"},
            "ingest_promote": {"bulk_id"},
        }

    async def test_bulk_id_creates_run_with_bulk_id_and_passes_flag(self, service, repo, bulks, spawn):
        await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        bulks.resolve.assert_awaited_once_with(BULK)
        repo.create_run.assert_awaited_once_with(kind="ingest_promote", trigger="manual", bulk_id=BULK)
        assert spawn["args"][-1] == f"--bulk-id={BULK}"

    async def test_auto_prep_without_bulk_id_creates_plain_run_with_limit_and_name(self, service, repo, spawn):
        await service.trigger_run("ingest_auto_prep", params={"bulk_id": None, "limit": 25, "name": "dump"})
        repo.create_run.assert_awaited_once_with(kind="ingestion_auto_prep", trigger="manual")
        args = spawn["args"]
        assert "--limit=25" in args
        assert "--name=dump" in args
        assert not any(a.startswith("--bulk-id") for a in args)

    async def test_a_name_starting_with_a_dash_is_one_argument(self, service, repo, spawn):
        """`--name -x` would make run_wrapper's argparse read -x as an option and fail before tracking the run."""
        await service.trigger_run("ingest_auto_prep", params={"name": "-x"})
        assert "--name=-x" in spawn["args"]

    async def test_none_params_add_no_flags(self, service, repo, spawn):
        await service.trigger_run("ingest_auto_prep", params={"limit": None, "name": None})
        for flag in ("--limit", "--name", "--bulk-id"):
            assert not any(a.startswith(flag) for a in spawn["args"])

    async def test_no_params_keeps_the_old_create_call(self, service, repo, spawn):
        await service.trigger_run("trends_batch")
        repo.create_run.assert_awaited_once_with(kind="trends_batch", trigger="manual")

    @pytest.mark.parametrize("name,params", [
        ("trends_batch", {"bulk_id": BULK}),
        ("ingest_promote", {"limit": 3}),
        ("ingest_text_filter", {"name": "x"}),
        ("ingest_find_duplicates_tier_b", {"limit": 3}),
    ])
    async def test_params_for_other_scripts_are_422(self, service, repo, name, params):
        with pytest.raises(HTTPException) as e:
            await service.trigger_run(name, params=params)
        assert e.value.status_code == 422
        repo.create_run.assert_not_awaited()

    async def test_unknown_bulk_is_404_and_closed_bulk_409(self, service, repo, bulks):
        bulks.resolve.side_effect = BulkResolutionError("unknown_bulk", "no ingestion bulk x")
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        assert e.value.status_code == 404
        bulks.resolve.side_effect = BulkResolutionError("not_open", "bulk x is completed, not open")
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        assert e.value.status_code == 409
        repo.create_run.assert_not_awaited()

    @pytest.mark.parametrize("stage", ["hash_dedup", "format_validation", "tier_a_review"])
    async def test_promote_before_tier_b_is_409_not_ready_and_starts_nothing(self, service, repo, bulks, stage):
        bulks.resolve.return_value = MagicMock(id=BULK, stage=stage)
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        assert e.value.status_code == 409
        assert "Tier B" in e.value.detail
        repo.create_run.assert_not_awaited()

    @pytest.mark.parametrize("stage", ["tier_b_review", "promoted"])
    async def test_promote_at_tier_b_review_or_promoted_is_started(self, service, repo, bulks, spawn, stage):
        bulks.resolve.return_value = MagicMock(id=BULK, stage=stage)
        await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        repo.create_run.assert_awaited_once()

    async def test_other_bulk_jobs_have_no_stage_precheck(self, service, repo, bulks, spawn):
        bulks.resolve.return_value = MagicMock(id=BULK, stage="tier_a_review")
        await service.trigger_run("ingest_find_duplicates_tier_b", params={"bulk_id": BULK})
        repo.create_run.assert_awaited_once()

    async def test_nonpositive_limit_is_422(self, service):
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_auto_prep", params={"limit": 0})
        assert e.value.status_code == 422

    async def test_busy_bulk_is_409_naming_the_bulk(self, service, repo):
        repo.create_run.side_effect = BatchAlreadyRunningError("ingest_promote", reason="bulk")
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        assert e.value.status_code == 409
        assert e.value.detail == "another ingestion job is already running for this bulk"

    async def test_same_kind_on_another_bulk_is_409_saying_so(self, service, repo):
        repo.create_run.side_effect = BatchAlreadyRunningError("ingest_promote", reason="kind")
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("ingest_promote", params={"bulk_id": BULK})
        assert e.value.status_code == 409
        assert e.value.detail == "ingest_promote is already running (on another bulk; it runs one at a time)"

    async def test_same_kind_without_a_bulk_keeps_the_plain_message(self, service, repo):
        repo.create_run.side_effect = BatchAlreadyRunningError("trends_batch", reason="kind")
        with pytest.raises(HTTPException) as e:
            await service.trigger_run("trends_batch")
        assert e.value.detail == "trends_batch is already running"
