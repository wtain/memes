"""
Tests for the diagnostics endpoints.
Endpoints tested:
- health
- statistics (including the description-feedback counts)
"""
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock

from Backend.app.api import diagnostics as diagnostics_module
from Backend.app.auth.roles import ANONYMOUS_CALLER
from Backend.app.api.diagnostics import router as diagnostics_router
from Backend.app.services.statistics_snapshot_service import statistics_payload

app = FastAPI()
app.include_router(diagnostics_router, prefix="/api")


@pytest.fixture
def mock_diagnostics_repo():
    return AsyncMock()


@pytest.fixture
def mock_snapshots_repo():
    repo = AsyncMock()
    repo.get.return_value = None
    return repo


@pytest.fixture
def client(mock_diagnostics_repo, mock_snapshots_repo):
    async def override_get_diagnostics_repo():
        yield mock_diagnostics_repo

    async def override_get_snapshots_repo():
        yield mock_snapshots_repo

    from Backend.app.api.diagnostics import get_diagnostics_repo, get_statistics_snapshots_repo
    app.dependency_overrides[get_diagnostics_repo] = override_get_diagnostics_repo
    app.dependency_overrides[get_statistics_snapshots_repo] = override_get_snapshots_repo

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


def _fake_stats_row(**overrides):
    defaults = dict(
        total_memes=100, pending=6, rejected=2, with_embeddings=90, with_ocr=80, with_tags=70,
        without_tags=30, with_descriptions=60, with_concept_tags=40,
        flagged=5, duplicate_clusters=3,
        ocr_texts=200, tags=300, concepts=10, concept_image_sets=12,
        concept_images=150,
        tag_keys=8, tag_values=90,
        trends_runs=4, trend_sources=2,
        descriptions_approved=21, descriptions_rejected=3, descriptions_feedback_total=24,
        ocr_missing_text_heavy_classification=7, text_heavy_missing_embeddings=4, embeddings_missing_lemmas=2,
        comics_draft=2, comics_built=5, comics_panels_kept=9, comics_panels_retired=11,
        comics_built_unprocessed=1,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _fresh_time(minutes=5):
    """Second-precision UTC timestamp `minutes` in the past (so the "Z" string is exact)."""
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=minutes)


class TestStatistics:
    def test_statistics_includes_description_feedback_counts(self, client, mock_diagnostics_repo):
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row()

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["content"]["descriptions_approved"] == 21
        assert data["content"]["descriptions_rejected"] == 3
        assert data["content"]["descriptions_feedback_total"] == 24

    def test_statistics_includes_pending_and_rejected_image_counts(self, client, mock_diagnostics_repo):
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(pending=6, rejected=2)

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["memes"]["pending"] == 6
        assert data["memes"]["rejected"] == 2

    def test_statistics_includes_coverage_gap_counts(self, client, mock_diagnostics_repo):
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(
            ocr_missing_text_heavy_classification=7, text_heavy_missing_embeddings=4, embeddings_missing_lemmas=2,
        )

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["memes"]["ocr_missing_text_heavy_classification"] == 7
        assert data["memes"]["text_heavy_missing_embeddings"] == 4
        assert data["memes"]["embeddings_missing_lemmas"] == 2

    def test_statistics_includes_comics_block(self, client, mock_diagnostics_repo):
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row()

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        assert response.json()["comics"] == {
            "draft": 2, "built": 5, "panelsKept": 9, "panelsRetired": 11, "builtUnprocessed": 1,
        }

    def test_snapshot_without_comics_block_is_recomputed(self, client, mock_diagnostics_repo, mock_snapshots_repo):
        # a snapshot stored before the comics block existed
        old_payload = statistics_payload(_fake_stats_row())
        del old_payload["comics"]
        mock_snapshots_repo.get.return_value = SimpleNamespace(payload=old_payload, computed_at=_fresh_time())
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(comics_built=42)

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        assert response.json()["comics"]["built"] == 42
        mock_snapshots_repo.upsert.assert_awaited_once()

    def test_statistics_zero_feedback(self, client, mock_diagnostics_repo):
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(
            descriptions_approved=0, descriptions_rejected=0, descriptions_feedback_total=0,
        )

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["content"]["descriptions_approved"] == 0
        assert data["content"]["descriptions_rejected"] == 0
        assert data["content"]["descriptions_feedback_total"] == 0

    def test_serves_stored_snapshot_without_recomputing(self, client, mock_diagnostics_repo, mock_snapshots_repo):
        fresh = _fresh_time()
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload=statistics_payload(_fake_stats_row(total_memes=555)),
            computed_at=fresh,
        )

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["memes"]["total"] == 555
        assert data["computed_at"] == fresh.strftime("%Y-%m-%dT%H:%M:%SZ")
        mock_diagnostics_repo.get_statistics.assert_not_awaited()
        mock_snapshots_repo.upsert.assert_not_awaited()

    def test_without_snapshot_computes_live_stores_it_and_reports_computed_at(
        self, client, mock_diagnostics_repo, mock_snapshots_repo,
    ):
        row = _fake_stats_row(total_memes=321)
        mock_diagnostics_repo.get_statistics.return_value = row

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        data = response.json()
        assert data["memes"]["total"] == 321
        assert isinstance(data["computed_at"], str) and data["computed_at"]
        mock_snapshots_repo.upsert.assert_awaited_once()
        args = mock_snapshots_repo.upsert.await_args.args
        assert args[1] == statistics_payload(row)

    def test_unusable_stored_payload_is_recomputed_instead_of_failing(
        self, client, mock_diagnostics_repo, mock_snapshots_repo, caplog,
    ):
        # e.g. an older snapshot written before a new stat field existed
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload={"memes": {"total": 1}},
            computed_at=_fresh_time(),
        )
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(total_memes=777)

        with caplog.at_level(logging.WARNING, logger=diagnostics_module.logger.name):
            response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        assert response.json()["memes"]["total"] == 777
        mock_snapshots_repo.upsert.assert_awaited_once()
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "recomputed" in r.getMessage()]
        assert len(warnings) == 1

    def test_snapshot_older_than_max_age_is_recomputed(self, client, mock_diagnostics_repo, mock_snapshots_repo):
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload=statistics_payload(_fake_stats_row(total_memes=555)),
            computed_at=_fresh_time(minutes=180),
        )
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(total_memes=888)

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        assert response.json()["memes"]["total"] == 888
        mock_diagnostics_repo.get_statistics.assert_awaited_once()
        mock_snapshots_repo.upsert.assert_awaited_once()

    def test_snapshot_just_inside_max_age_is_served(self, client, mock_diagnostics_repo, mock_snapshots_repo):
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload=statistics_payload(_fake_stats_row(total_memes=555)),
            computed_at=_fresh_time(minutes=119),
        )

        response = client.get("/api/diagnostics/statistics")

        assert response.status_code == 200
        assert response.json()["memes"]["total"] == 555
        mock_diagnostics_repo.get_statistics.assert_not_awaited()
        mock_snapshots_repo.upsert.assert_not_awaited()

    def test_live_true_computes_stores_and_ignores_a_fresh_snapshot(
        self, client, mock_diagnostics_repo, mock_snapshots_repo,
    ):
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload=statistics_payload(_fake_stats_row(total_memes=555)),
            computed_at=_fresh_time(),
        )
        mock_diagnostics_repo.get_statistics.return_value = _fake_stats_row(total_memes=999)

        response = client.get("/api/diagnostics/statistics?live=true")

        assert response.status_code == 200
        data = response.json()
        assert data["memes"]["total"] == 999          # live value, not the stored 555
        assert data["computed_at"] is not None
        mock_diagnostics_repo.get_statistics.assert_awaited_once()
        mock_snapshots_repo.upsert.assert_awaited_once()   # write-through
        mock_snapshots_repo.get.assert_not_awaited()

    def test_live_false_behaves_like_the_default_and_serves_the_snapshot(
        self, client, mock_diagnostics_repo, mock_snapshots_repo,
    ):
        mock_snapshots_repo.get.return_value = SimpleNamespace(
            payload=statistics_payload(_fake_stats_row(total_memes=555)),
            computed_at=_fresh_time(),
        )

        response = client.get("/api/diagnostics/statistics?live=false")

        assert response.status_code == 200
        assert response.json()["memes"]["total"] == 555
        mock_diagnostics_repo.get_statistics.assert_not_awaited()
        mock_snapshots_repo.upsert.assert_not_awaited()

    def test_live_compute_failure_propagates_as_500_and_writes_nothing(
        self, mock_diagnostics_repo, mock_snapshots_repo,
    ):
        # A separate client that does not re-raise server exceptions, to observe the 500.
        from Backend.app.api.diagnostics import get_diagnostics_repo, get_statistics_snapshots_repo

        async def override_diagnostics():
            yield mock_diagnostics_repo

        async def override_snapshots():
            yield mock_snapshots_repo

        app.dependency_overrides[get_diagnostics_repo] = override_diagnostics
        app.dependency_overrides[get_statistics_snapshots_repo] = override_snapshots
        mock_diagnostics_repo.get_statistics.side_effect = RuntimeError("db down")
        try:
            with TestClient(app, raise_server_exceptions=False) as c:
                response = c.get("/api/diagnostics/statistics?live=true")
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 500
        mock_snapshots_repo.upsert.assert_not_awaited()


# --- capabilities: the auth block (auth A7a) ------------------------------------------------------------------------------------

def _capabilities_auth(monkeypatch, stage, client_id=None, anonymous_access="closed", whole=False):
    import asyncio

    import config.stage
    from Backend.app import stage_policy

    monkeypatch.setattr(config.stage, "STAGE", stage)
    if client_id is None:
        monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    else:
        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", client_id)
    real_get = stage_policy.settings.get
    monkeypatch.setattr(stage_policy, "settings", SimpleNamespace(
        get=lambda key, default=None: anonymous_access if key == "auth.anonymous_access" else real_get(key, default)))
    body = asyncio.run(diagnostics_module.capabilities(Response(), ANONYMOUS_CALLER)).model_dump(mode="json")
    return body if whole else body["auth"]


def test_capabilities_auth_on_prod(monkeypatch):
    assert _capabilities_auth(monkeypatch, "prod", "web-client.apps.example") == {
        "googleWebClientId": "web-client.apps.example", "anonymousAccess": "closed", "guestAccess": False}
    assert _capabilities_auth(monkeypatch, "prod", "web-client.apps.example", "guest") == {
        # always closed on prod: installed Android builds read any other value as "no sign-in needed" (#342)
        "googleWebClientId": "web-client.apps.example", "anonymousAccess": "closed", "guestAccess": True}


@pytest.mark.parametrize("mode,served", [("closed", False), ("guest", True)])
def test_capabilities_features_of_a_guest_follow_the_mode(monkeypatch, mode, served):
    body = _capabilities_auth(monkeypatch, "prod", None, mode, whole=True)
    assert body["features"]["concepts"] is served
    assert body["features"]["contribute"] is False and body["role"] == "anonymous"


@pytest.mark.parametrize("value", ["not-configured", "", None])
def test_capabilities_auth_placeholder_is_null(monkeypatch, value):
    assert _capabilities_auth(monkeypatch, "prod", value) == {
        "googleWebClientId": None, "anonymousAccess": "closed", "guestAccess": False}


def test_capabilities_auth_on_dev(monkeypatch):
    """Dev enforces nothing: no Google sign-in to offer, and everything is browsable."""
    assert _capabilities_auth(monkeypatch, "dev", "web-client.apps.example") == {
        "googleWebClientId": None, "anonymousAccess": "browse", "guestAccess": False}


def test_capabilities_route_carries_the_auth_block(client):
    body = client.get("/api/diagnostics/capabilities").json()
    assert set(body) == {"stage", "environment", "features", "auth", "role"}
    assert set(body["auth"]) == {"googleWebClientId", "anonymousAccess", "guestAccess"}
