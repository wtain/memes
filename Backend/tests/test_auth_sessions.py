"""Session tokens, the session cookie and reading the token of a request (auth A1, Task 3).

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from Backend.app.auth import tokens
from Backend.app.auth.sessions import (
    SESSION_COOKIE, clear_session_cookie, set_session_cookie, token_from_request,
)
from Backend.app.repositories.auth_repository import AuthRepository
from Storage.models import AuthSession


def test_new_token_is_32_random_bytes_url_safe():
    a, b = tokens.new_token(), tokens.new_token()
    assert a != b
    assert len(a) == 43                     # token_urlsafe(32): 32 bytes, base64url without padding
    assert set(a) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def test_hash_token_is_sha256_hex():
    assert tokens.hash_token("abc") == hashlib.sha256(b"abc").hexdigest()
    assert len(tokens.hash_token(tokens.new_token())) == 64


class _RecordingSession:
    """Stands in for AsyncSession: records what the repository adds, never touches a database."""

    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            obj.id = obj.id or uuid.uuid4()

    async def refresh(self, _obj):
        pass

    async def commit(self):   # pragma: no cover - a repository never commits
        raise AssertionError("repositories never commit")


@pytest.mark.asyncio
async def test_token_hash_is_sha256_and_plain_never_stored():
    session = _RecordingSession()
    expires = datetime.now(timezone.utc) + timedelta(days=30)
    row, token = await AuthRepository(session).create_session(uuid.uuid4(), "web", expires)
    assert [type(o) for o in session.added] == [AuthSession]
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    stored = {c.name: getattr(row, c.name) for c in AuthSession.__table__.columns}
    assert token not in {str(v) for v in stored.values()}, "the plain token is never stored"
    assert row.client == "web" and row.expires_at == expires


def _cookie_app():
    app = FastAPI()

    @app.get("/set")
    def set_(response: Response):
        set_session_cookie(response, "tok", 30 * 86400)
        return {}

    @app.get("/clear")
    def clear(response: Response):
        clear_session_cookie(response)
        return {}

    @app.get("/token")
    def token(request: Request):
        value, via = token_from_request(request)
        return {"token": value, "via": via}

    return app


def _attributes(header: str) -> tuple[str, set[str]]:
    first, *rest = [part.strip() for part in header.split(";")]
    return first, {part.lower() for part in rest}


def test_cookie_attributes():
    client = TestClient(_cookie_app(), base_url="https://testserver")
    first, attrs = _attributes(client.get("/set").headers["set-cookie"])
    assert first == "__Host-memes_session=tok" and SESSION_COOKIE == "__Host-memes_session"
    assert attrs == {"secure", "httponly", "samesite=lax", "path=/", "max-age=2592000"}

    first, attrs = _attributes(client.get("/clear").headers["set-cookie"])
    assert first.startswith("__Host-memes_session=")
    assert {"secure", "httponly", "samesite=lax", "path=/", "max-age=0"} <= attrs


def test_token_from_request_cookie_bearer_none():
    client = TestClient(_cookie_app(), base_url="https://testserver")
    assert client.get("/token").json() == {"token": None, "via": "none"}
    client.cookies.set(SESSION_COOKIE, "from-cookie")
    assert client.get("/token").json() == {"token": "from-cookie", "via": "cookie"}
    client.cookies.clear()
    assert client.get("/token", headers={"Authorization": "Bearer abc"}).json() == {"token": "abc", "via": "bearer"}
    assert client.get("/token", headers={"Authorization": "bearer abc"}).json() == {"token": "abc", "via": "bearer"}
    # not a bearer header, or an empty one: ignored
    assert client.get("/token", headers={"Authorization": "Basic abc"}).json() == {"token": None, "via": "none"}
    assert client.get("/token", headers={"Authorization": "Bearer "}).json() == {"token": None, "via": "none"}


def test_bearer_wins_over_cookie():
    client = TestClient(_cookie_app(), base_url="https://testserver")
    client.cookies.set(SESSION_COOKIE, "from-cookie")
    response = client.get("/token", headers={"Authorization": "Bearer from-header"})
    assert response.json() == {"token": "from-header", "via": "bearer"}
