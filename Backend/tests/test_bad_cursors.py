"""A cursor is client input (the guest routes are open to anyone): one the server could not have made answers 422 and never reaches
the database. GET /api/images/trending is the exception by contract: it restarts at page 1 (test_image_service.py)."""
import base64
import json
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Backend.app.api.images import get_image_service, router as images_router
from Backend.app.api.recommendations import get_recommendations_service, router as recommendations_router
from Backend.app.services.image_service import ImageService
from Backend.app.services.recommendations_service import RecommendationsService

ID = str(uuid.uuid4())
STAMP = "2026-01-01T12:00:00"


def encoded(payload) -> str:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return base64.urlsafe_b64encode(raw).decode()


UNREADABLE = {
    "not base64": "not base64 at all!", "bad padding": "abc", "non-ascii": "курсор", "not utf-8": encoded(b"\xff\xfe"),
    "not json": encoded(b"{"), "not an object": encoded([1, 2]), "empty object": encoded({}), "deeply nested": encoded(b"[" * 5000),
}
BAD_SEARCH = {
    **UNREADABLE,
    "bad id": encoded({"id": "x", "created_at": STAMP}), "id not text": encoded({"id": 5, "created_at": STAMP}),
    "bad date": encoded({"id": ID, "created_at": "yesterday"}), "date not text": encoded({"id": ID, "created_at": 5}),
    "date with a zone": encoded({"id": ID, "created_at": STAMP + "+00:00"}),
    "score not a number": encoded({"id": ID, "created_at": STAMP, "score": [1]}),
    "score too large": encoded(b'{"id": "%s", "created_at": "%s", "score": 1%s}' % (ID.encode(), STAMP.encode(), b"0" * 400)),
    "score nan": encoded(b'{"id": "%s", "created_at": "%s", "score": NaN}' % (ID.encode(), STAMP.encode())),
}
BAD_RECOMMENDATIONS = {
    **UNREADABLE,
    "no hash": encoded({"seed": 1}), "seed not a number": encoded({"seed": "1", "last_hash": "abc"}),
    "seed is true": encoded({"seed": True, "last_hash": "abc"}), "hash of 33 characters": encoded({"seed": 1, "last_hash": "a" * 33}),
    "hash not text": encoded({"seed": 1, "last_hash": 5}), "hash with a nul": encoded({"seed": 1, "last_hash": "ab\x00"}),
    "hash not hex": encoded({"seed": 1, "last_hash": "zz"}),
}


@pytest.fixture
def repo():
    repo = AsyncMock()
    repo.search.return_value = ([], {})
    repo.get_recommendations.return_value = []
    return repo


@pytest.fixture
def client(repo):
    app = FastAPI()
    app.include_router(images_router, prefix="/api")
    app.include_router(recommendations_router, prefix="/api")
    app.dependency_overrides[get_image_service] = lambda: ImageService(repo, AsyncMock(), AsyncMock())
    app.dependency_overrides[get_recommendations_service] = lambda: RecommendationsService(repo, AsyncMock())
    return TestClient(app)


@pytest.mark.parametrize("cursor", BAD_SEARCH.values(), ids=BAD_SEARCH.keys())
def test_a_bad_search_cursor_is_422(client, repo, cursor):
    response = client.get("/api/images", params={"cursor": cursor, "record": False})
    assert response.status_code == 422 and response.json() == {"detail": "cursor is not valid"}
    repo.search.assert_not_awaited()


@pytest.mark.parametrize("cursor", BAD_RECOMMENDATIONS.values(), ids=BAD_RECOMMENDATIONS.keys())
def test_a_bad_recommendations_cursor_is_422(client, repo, cursor):
    response = client.get("/api/recommendations", params={"cursor": cursor})
    assert response.status_code == 422 and response.json() == {"detail": "cursor is not valid"}
    repo.get_recommendations.assert_not_awaited()


@pytest.mark.parametrize("payload", [{"id": ID, "created_at": STAMP}, {"id": ID, "created_at": STAMP, "score": 1.5}],
                         ids=["recency", "relevance"])
def test_a_good_search_cursor_still_pages(client, repo, payload):
    assert client.get("/api/images", params={"cursor": encoded(payload), "record": False}).status_code == 200
    kwargs = repo.search.await_args.kwargs
    assert (str(kwargs["cursor_id"]), kwargs["cursor_score"]) == (ID, payload.get("score"))


def test_a_good_recommendations_cursor_still_pages(client, repo):
    cursor = RecommendationsService._encode_cursor(7, "d41d8cd98f00b204e9800998ecf8427e")
    assert client.get("/api/recommendations", params={"cursor": cursor}).status_code == 200
    assert repo.get_recommendations.await_args.kwargs["last_hash"] == "d41d8cd98f00b204e9800998ecf8427e"
