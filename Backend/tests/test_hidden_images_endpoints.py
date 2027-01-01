"""Hidden memes routes (#343): through a mini app over an in-memory repository. No database, no network.

The role matrix over the real prod app is in test_route_roles.py; the queries are tests/integration/test_hidden_images_*."""
import base64
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import config.stage
from Backend.app import stage_policy
from Backend.app.api import hidden_images as hidden_api
from Backend.app.auth.roles import Caller, Role
from Backend.app.error_handlers import validation_error_handler
from Backend.app.stage_policy import ADMIN, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .test_people_endpoints import FakeDb, check_schema

ROUTES = {
    ("GET", "/api/hidden-images"), ("GET", "/api/hidden-images/{image_id}/image"),
    ("POST", "/api/images/meme/{image_id}/hide"), ("POST", "/api/images/meme/{image_id}/unhide"),
}


class FakeHidden:
    def __init__(self):
        self.images: dict[uuid.UUID, str] = {}
        self.open: dict[uuid.UUID, SimpleNamespace] = {}
        self.clock = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def add_image(self, filename="a.jpg"):
        image_id = uuid.uuid4()
        self.images[image_id] = filename
        return image_id

    async def image_known(self, image_id):
        return image_id in self.images

    async def hide(self, image_id, user_id, note):
        if image_id not in self.open:
            self.clock += timedelta(seconds=1)
            self.open[image_id] = SimpleNamespace(
                id=uuid.uuid4(), image_id=image_id, note=note, hidden_at=self.clock, hidden_by=user_id,
                hidden_by_name="Boss", filename=self.images.get(image_id))

    async def unhide(self, image_id, user_id):
        self.open.pop(image_id, None)

    async def list_hidden(self, after, limit):
        rows = sorted(self.open.values(), key=lambda r: (r.hidden_at, r.id), reverse=True)
        if after is not None:
            rows = [r for r in rows if (r.hidden_at, r.id) < after]
        return rows[:limit]

    async def filename_of_hidden(self, image_id):
        return self.images.get(image_id) if image_id in self.open else None


@pytest.fixture(autouse=True)
def _fresh_policy_cache():
    clear_policy_cache()
    yield
    clear_policy_cache()


def make_client(monkeypatch, repo, stage="prod"):
    monkeypatch.setattr(config.stage, "STAGE", stage)
    admin = Caller(user_id=uuid.uuid4(), role=Role.ADMIN, display_name="Boss", session_id=uuid.uuid4(), via="cookie")

    async def resolver(_request):
        return admin

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)
    monkeypatch.setattr(hidden_api, "HiddenImagesRepository", lambda _db: repo)
    clear_policy_cache()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(hidden_api.router, prefix="/api")
    app.dependency_overrides[get_async_db] = lambda: FakeDb()
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def world(monkeypatch):
    repo = FakeHidden()
    return repo, make_client(monkeypatch, repo)


def test_every_route_is_admin_and_writes_are_post():
    for key in ROUTES:
        assert ROUTE_POLICY[key] == ADMIN, key
    assert not any(method in ("PUT", "PATCH", "DELETE") for method, _ in ROUTES)


def test_hide_then_unhide(world):
    repo, client = world
    image = repo.add_image()
    response = client.post(f"/api/images/meme/{image}/hide", json={"note": "  asked to remove  "})
    assert response.status_code == 204 and response.content == b""
    assert repo.open[image].note == "asked to remove"
    assert client.post(f"/api/images/meme/{image}/hide", json={}).status_code == 204  # already hidden
    assert client.post(f"/api/images/meme/{image}/unhide").status_code == 204
    assert repo.open == {}
    assert client.post(f"/api/images/meme/{image}/unhide").status_code == 204


@pytest.mark.parametrize("note", [None, "", "   "])
def test_a_blank_note_is_stored_as_none(world, note):
    repo, client = world
    image = repo.add_image()
    assert client.post(f"/api/images/meme/{image}/hide", json={"note": note}).status_code == 204
    assert repo.open[image].note is None


def test_hide_errors_never_echo_the_note(world, caplog):
    repo, client = world
    image = repo.add_image()
    caplog.set_level(logging.DEBUG)
    unknown = client.post(f"/api/images/meme/{uuid.uuid4()}/hide", json={"note": "SECRET"})
    assert unknown.status_code == 404 and unknown.json() == {"detail": "Image not found"}
    for bad in ("SECRET" + "x" * 495, "SECRET\x00"):
        refused = client.post(f"/api/images/meme/{image}/hide", json={"note": bad})
        assert refused.status_code == 422 and "SECRET" not in refused.text
    assert client.post(f"/api/images/meme/{image}/hide", json={"note": "x" * 500}).status_code == 204
    assert client.post("/api/images/meme/not-a-uuid/hide", json={}).status_code == 422
    assert "SECRET" not in caplog.text


def test_list_pages_and_matches_the_schema(world):
    repo, client = world
    first, gone_from_here = repo.add_image(), uuid.uuid4()
    client.post(f"/api/images/meme/{first}/hide", json={"note": "n"})
    repo.open[gone_from_here] = SimpleNamespace(
        id=uuid.uuid4(), image_id=gone_from_here, note=None, hidden_at=repo.clock + timedelta(seconds=1),
        hidden_by=uuid.uuid4(), hidden_by_name=None, filename=None)
    page = client.get("/api/hidden-images", params={"limit": 1})
    assert page.status_code == 200 and page.headers["cache-control"] == "private, no-store"
    body = page.json()
    check_schema(body, "hidden-image-page.schema.json")
    assert body["items"][0]["imageId"] == str(gone_from_here)
    assert body["items"][0]["imageUrl"] is None and body["items"][0]["hiddenBy"] is None
    rest = client.get("/api/hidden-images", params={"limit": 1, "cursor": body["nextCursor"]}).json()
    assert rest["nextCursor"] is None
    row = rest["items"][0]
    assert (row["imageId"], row["note"], row["hiddenBy"]) == (str(first), "n", "Boss")
    assert row["imageUrl"] == f"/api/hidden-images/{first}/image" and row["hiddenAt"]


@pytest.mark.parametrize("cursor", ["###", base64.urlsafe_b64encode(b"{}").decode(),
                                    base64.urlsafe_b64encode(b'{"at": "x", "id": "y"}').decode(),
                                    base64.urlsafe_b64encode(b'{"at": "2026-12-30T00:00:00",'
                                                             b' "id": "11111111-2222-3333-4444-555555555555"}').decode()])
def test_a_cursor_the_server_did_not_make_is_422(world, cursor):
    _, client = world
    assert client.get("/api/hidden-images", params={"cursor": cursor}).status_code == 422


def test_limit_bounds(world):
    _, client = world
    assert client.get("/api/hidden-images", params={"limit": 0}).status_code == 422
    assert client.get("/api/hidden-images", params={"limit": 101}).status_code == 422


def test_the_thumbnail_is_served_uncacheable_only_while_hidden(world, monkeypatch, tmp_path):
    repo, client = world
    picture = tmp_path / "a.jpg"
    picture.write_bytes(b"JPEG")
    monkeypatch.setattr(hidden_api, "image_exists", lambda name: name == "a.jpg")
    monkeypatch.setattr(hidden_api, "get_image_path", lambda name: picture)
    image = repo.add_image()
    assert client.get(f"/api/hidden-images/{image}/image").status_code == 404
    client.post(f"/api/images/meme/{image}/hide", json={})
    response = client.get(f"/api/hidden-images/{image}/image")
    assert response.status_code == 200 and response.content == b"JPEG"
    assert response.headers["cache-control"] == "private, no-store"
    repo.images[image] = "missing.jpg"
    assert client.get(f"/api/hidden-images/{image}/image").status_code == 404


def test_dev_refuses_writes_and_lists(monkeypatch):
    repo = FakeHidden()
    client = make_client(monkeypatch, repo, stage="dev")
    image = repo.add_image()
    for action in ("hide", "unhide"):
        response = client.post(f"/api/images/meme/{image}/{action}", json={})
        assert response.status_code == 409 and response.json() == {"detail": "memes_are_hidden_on_prod"}
    assert repo.open == {}
    assert client.get("/api/hidden-images").json() == {"items": [], "nextCursor": None}
