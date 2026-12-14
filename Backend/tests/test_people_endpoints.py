"""People routes (auth A2, Task 3): /api/people/* through a mini app with APP_STAGE=prod (or dev), over the in-memory repository
of test_people_service.py. No database, no network. The role matrix over the real prod app is in test_route_roles.py.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import config.stage
from Backend.app import observability, stage_policy
from Backend.app.api import people as people_api
from Backend.app.auth.roles import ANONYMOUS_CALLER, Caller, Role
from Backend.app.error_handlers import validation_error_handler
from Backend.app.stage_policy import ADMIN, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .test_people_service import FakeRepo

SCHEMAS = Path(__file__).resolve().parents[2] / "shared" / "schemas"
PEOPLE_ROUTES = {
    ("GET", "/api/people/users"), ("GET", "/api/people/invites"), ("POST", "/api/people/invites"),
    ("POST", "/api/people/invites/{invite_id}/revoke"), ("POST", "/api/people/users/{user_id}/role"),
    ("POST", "/api/people/users/{user_id}/disable"), ("POST", "/api/people/users/{user_id}/enable"),
    ("POST", "/api/people/users/{user_id}/revoke-sessions"),
}
SECRET_KEYS = {"token_hash", "tokenHash", "session_id", "sessionId", "sessionToken", "token"}


class FakeDb:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def commit(self):
        pass

    async def rollback(self):
        pass


def check_schema(value, file):
    """A small structural check against shared/schemas (no jsonschema dependency): required, no extras, types, enums, arrays."""
    schema = json.loads((SCHEMAS / file).read_text(encoding="utf-8"))
    assert isinstance(value, dict), (value, file)
    assert set(schema["required"]) <= set(value) <= set(schema["properties"]), (value, file)
    for key, item in value.items():
        prop = schema["properties"][key]
        types = prop["type"] if isinstance(prop.get("type"), list) else [prop.get("type")]
        if item is None:
            assert "null" in types, (key, file)
        elif prop.get("type") == "array":
            assert isinstance(item, list)
            for element in item:
                check_schema(element, prop["items"]["$ref"].lstrip("./"))
        elif "boolean" in types:
            assert isinstance(item, bool), (key, file)
        elif "integer" in types:
            assert isinstance(item, int) and not isinstance(item, bool) and item >= prop.get("minimum", item), (key, file)
        else:
            assert isinstance(item, str) and ("enum" not in prop or item in prop["enum"]), (key, item, file)


def make_client(monkeypatch, repo, caller, stage="prod"):
    monkeypatch.setattr(config.stage, "STAGE", stage)

    async def resolver(_request):
        return caller

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)
    monkeypatch.setattr(people_api, "AuthRepository", lambda _db: repo)
    clear_policy_cache()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(people_api.router, prefix="/api")
    db = FakeDb()
    app.dependency_overrides[get_async_db] = lambda: db
    return TestClient(app, base_url="https://testserver")


@pytest.fixture(autouse=True)
def _fresh_policy_cache():
    clear_policy_cache()
    yield
    clear_policy_cache()


@pytest.fixture
def world(monkeypatch):
    repo = FakeRepo()
    admin = repo.add_user("admin", email="boss@example.invalid")
    actor = Caller(user_id=admin.id, role=Role.ADMIN, display_name="Boss", session_id=uuid.uuid4(), via="cookie")
    return repo, admin, make_client(monkeypatch, repo, actor)


def test_policy_has_eight_admin_lines():
    people = {key: verdict for key, verdict in ROUTE_POLICY.items() if key[1].startswith("/api/people/")}
    assert set(people) == PEOPLE_ROUTES and set(people.values()) == {ADMIN}
    assert not any(path.startswith("/api/admin") for _m, path in people)
    assert {m for m, _p in people} == {"GET", "POST"}   # the edge refuses PUT, PATCH and DELETE under /api/*


def test_list_users_matches_the_schema_and_has_no_secrets(world):
    repo, admin, client = world
    other = repo.add_user("contributor", status="disabled", email="friend@example.invalid")
    response = client.get("/api/people/users")
    assert response.status_code == 200, response.text
    body = response.json()
    check_schema(body, "people-users-response.schema.json")
    assert [u["email"] for u in body["users"]] == ["boss@example.invalid", "friend@example.invalid"]
    row = next(u for u in body["users"] if u["id"] == str(other.id))
    assert row["displayName"] == "Someone" and row["role"] == "contributor" and row["status"] == "disabled"
    assert row["lastLoginAt"] is None


def test_only_the_callers_own_row_is_marked_even_with_an_equal_name(world):
    repo, admin, client = world
    twin = repo.add_user("contributor")
    twin.display_name = admin.display_name
    rows = client.get("/api/people/users").json()["users"]
    assert {u["id"]: u["isSelf"] for u in rows} == {str(admin.id): True, str(twin.id): False}
    changed = client.post(f"/api/people/users/{twin.id}/role", json={"role": "user"}).json()
    assert changed["isSelf"] is False


def test_list_invites_has_a_state_and_matches_the_schema(world, monkeypatch):
    repo, admin, client = world
    client.post("/api/people/invites", json={"email": "new@example.invalid", "role": "user"})
    body = client.get("/api/people/invites").json()
    check_schema(body, "people-invites-response.schema.json")
    assert [(i["email"], i["role"], i["state"]) for i in body["invites"]] == [("new@example.invalid", "user", "open")]


def test_create_invite_201_normalises_the_email(world):
    repo, admin, client = world
    response = client.post("/api/people/invites", json={"email": " New@Example.invalid ", "role": "contributor"})
    assert response.status_code == 201, response.text
    body = response.json()
    check_schema(body, "people-invite.schema.json")
    assert body["email"] == "new@example.invalid" and body["state"] == "open" and body["role"] == "contributor"
    assert [a.action for a in repo.audit] == ["invite_created"]


def test_create_invite_errors(world):
    repo, admin, client = world
    assert client.post("/api/people/invites", json={"email": "boss@example.invalid", "role": "user"}).json() == {
        "detail": "user_exists"}
    assert client.post("/api/people/invites", json={"email": "a@example.invalid", "role": "user"}).status_code == 201
    dup = client.post("/api/people/invites", json={"email": "a@example.invalid", "role": "admin"})
    assert dup.status_code == 409 and dup.json() == {"detail": "invite_exists"}
    bad_email = client.post("/api/people/invites", json={"email": "not-an-email", "role": "user"})
    assert bad_email.status_code == 422 and bad_email.json() == {"detail": "bad_email"}
    assert client.post("/api/people/invites", json={"email": "b@example.invalid", "role": "root"}).status_code == 422
    assert client.post("/api/people/invites", json={"email": "b@example.invalid"}).status_code == 422
    assert client.post("/api/people/invites", json={"role": "user"}).status_code == 422


def test_user_exists_is_409(world):
    repo, admin, client = world
    response = client.post("/api/people/invites", json={"email": "BOSS@example.invalid", "role": "user"})
    assert response.status_code == 409 and response.json() == {"detail": "user_exists"}


def test_revoke_invite_and_not_found(world):
    repo, admin, client = world
    invite = client.post("/api/people/invites", json={"email": "a@example.invalid", "role": "user"}).json()
    response = client.post(f"/api/people/invites/{invite['id']}/revoke")
    assert response.status_code == 204 and response.content == b""
    assert client.get("/api/people/invites").json()["invites"][0]["state"] == "revoked"
    again = client.post(f"/api/people/invites/{invite['id']}/revoke")
    assert again.status_code == 404 and again.json() == {"detail": "not_found"}
    assert client.post(f"/api/people/invites/{uuid.uuid4()}/revoke").status_code == 404
    assert client.post("/api/people/invites/not-a-uuid/revoke").status_code == 422


def test_change_role(world):
    repo, admin, client = world
    target = repo.add_user("user")
    response = client.post(f"/api/people/users/{target.id}/role", json={"role": "contributor"})
    assert response.status_code == 200, response.text
    check_schema(response.json(), "people-user.schema.json")
    assert response.json()["role"] == "contributor" and target.role == "contributor"
    assert client.post(f"/api/people/users/{target.id}/role", json={"role": "root"}).status_code == 422
    assert client.post(f"/api/people/users/{target.id}/role", json={}).status_code == 422
    missing = client.post(f"/api/people/users/{uuid.uuid4()}/role", json={"role": "user"})
    assert missing.status_code == 404 and missing.json() == {"detail": "not_found"}


def test_self_and_last_admin_are_409(world):
    repo, admin, client = world
    own = client.post(f"/api/people/users/{admin.id}/role", json={"role": "user"})
    assert own.status_code == 409 and own.json() == {"detail": "self"}
    assert client.post(f"/api/people/users/{admin.id}/disable").json() == {"detail": "self"}
    # the actor is a different admin than the only active admin: the last-admin rule protects the target
    sole = repo.add_user("admin")
    admin.status = "disabled"
    for path, body in ((f"/api/people/users/{sole.id}/role", {"role": "user"}), (f"/api/people/users/{sole.id}/disable", None)):
        response = client.post(path, json=body) if body else client.post(path)
        assert response.status_code == 409 and response.json() == {"detail": "last_admin"}, path


def test_disable_enable_and_revoke_sessions(world):
    repo, admin, client = world
    target = repo.add_user("user")
    disabled = client.post(f"/api/people/users/{target.id}/disable")
    assert disabled.status_code == 200 and disabled.json()["status"] == "disabled"
    check_schema(disabled.json(), "people-user.schema.json")
    assert repo.sessions[target.id] == 0                                   # disabling revoked its sessions
    enabled = client.post(f"/api/people/users/{target.id}/enable")
    assert enabled.status_code == 200 and enabled.json()["status"] == "active"
    repo.sessions[target.id] = 3
    revoked = client.post(f"/api/people/users/{target.id}/revoke-sessions")
    assert revoked.status_code == 200 and revoked.json() == {"revoked": 3}
    check_schema(revoked.json(), "people-revoked-response.schema.json")
    for action in ("disable", "enable", "revoke-sessions"):
        missing = client.post(f"/api/people/users/{uuid.uuid4()}/{action}")
        assert missing.status_code == 404 and missing.json() == {"detail": "not_found"}, action


def test_people_answers_carry_no_secrets(world):
    repo, admin, client = world
    target = repo.add_user("user")
    texts = [client.get("/api/people/users").text, client.get("/api/people/invites").text,
             client.post("/api/people/invites", json={"email": "a@example.invalid", "role": "user"}).text,
             client.post(f"/api/people/users/{target.id}/disable").text,
             client.post(f"/api/people/users/{target.id}/revoke-sessions").text]
    for text in texts:
        assert not any(key in text for key in SECRET_KEYS), text


def test_validation_errors_do_not_echo_the_email(world):
    repo, admin, client = world
    response = client.post("/api/people/invites", json={"email": "zq-secret@example.invalid", "role": "root"})
    assert response.status_code == 422 and "zq-secret" not in response.text


# --- dev ------------------------------------------------------------------------------------------------------------------------

def test_dev_serves_the_two_gets_and_refuses_every_post(monkeypatch):
    repo = FakeRepo()
    pulled = repo.add_user("admin", email="pulled@example.invalid")
    client = make_client(monkeypatch, repo, ANONYMOUS_CALLER, stage="dev")   # dev never resolves a caller
    assert [u["email"] for u in client.get("/api/people/users").json()["users"]] == ["pulled@example.invalid"]
    assert client.get("/api/people/invites").json() == {"invites": []}
    posts = [("/api/people/invites", {"email": "a@example.invalid", "role": "user"}),
             (f"/api/people/invites/{uuid.uuid4()}/revoke", None),
             (f"/api/people/users/{pulled.id}/role", {"role": "user"}),
             (f"/api/people/users/{pulled.id}/disable", None), (f"/api/people/users/{pulled.id}/enable", None),
             (f"/api/people/users/{pulled.id}/revoke-sessions", None)]
    for path, body in posts:
        response = client.post(path, json=body) if body else client.post(path)
        assert response.status_code == 409 and response.json() == {"detail": "people_are_managed_on_prod"}, path
    assert repo.audit == [] and pulled.role == "admin"


# --- roles ----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("role,status", [("anonymous", 401), ("user", 404), ("contributor", 404)])
def test_non_admins_are_refused_on_all_eight_routes(monkeypatch, role, status):
    repo = FakeRepo()
    caller = ANONYMOUS_CALLER if role == "anonymous" else Caller(
        user_id=uuid.uuid4(), role=Role[role.upper()], display_name="x", session_id=uuid.uuid4(), via="cookie")
    client = make_client(monkeypatch, repo, caller)
    for method, template in sorted(PEOPLE_ROUTES):
        path = template.replace("{invite_id}", str(uuid.uuid4())).replace("{user_id}", str(uuid.uuid4()))
        response = client.request(method, path, json={"email": "a@example.invalid", "role": "user"} if method == "POST" else None)
        assert response.status_code == status, (role, method, path, response.status_code)
        assert response.json() == ({"detail": "Not authenticated"} if status == 401 else {"detail": "Not Found"})
    assert repo.audit == [] and repo.invites == []


# --- privacy --------------------------------------------------------------------------------------------------------------------

def test_an_invite_email_never_reaches_logs_or_metrics(world, monkeypatch, caplog):
    from prometheus_client import REGISTRY, generate_latest

    from Backend.app.observability import metrics

    monkeypatch.setattr(observability, "enabled", lambda: True)
    metrics.PEOPLE_COUNTER   # created lazily on first access
    repo, admin, client = world
    caplog.set_level(logging.DEBUG)
    email = "zq-people-private@example.invalid"
    assert client.post("/api/people/invites", json={"email": email, "role": "user"}).status_code == 201
    client.post("/api/people/invites", json={"email": email, "role": "user"})            # a refusal
    client.post("/api/people/invites", json={"email": "zq-bad-email", "role": "user"})   # a malformed one
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    exposition = generate_latest(REGISTRY).decode()
    assert 'people_actions_total{action="invite_created"} 1.0' in exposition
    for secret in (email, "zq-people-private", "zq-bad-email", "boss@example.invalid"):
        assert secret not in logs, secret
        assert secret not in exposition, secret
    assert all("@" not in repr(vars(row)) for row in repo.audit)


# --- the old cookie of a disabled person (real resolver path) -------------------------------------------------------------------

class SessionRepo(FakeRepo):
    """FakeRepo plus the session methods the real caller resolver (Backend/app/auth/caller.py) and the service use."""

    def __init__(self):
        super().__init__()
        self.rows = []

    def sign_in(self, user):
        from Backend.app.auth.tokens import hash_token, new_token

        token = new_token()
        now = datetime.now(timezone.utc)
        self.rows.append(SimpleNamespace(id=uuid.uuid4(), token_hash=hash_token(token), user_id=user.id, client="web",
                                         expires_at=now + timedelta(days=30), last_seen_at=now, revoked_at=None))
        return token

    async def find_active_session(self, token_hash, now):
        for row in self.rows:
            user = next(u for u in self.users if u.id == row.user_id)
            if row.token_hash == token_hash and row.revoked_at is None and row.expires_at > now and user.status == "active":
                return row, user
        return None

    async def touch_session(self, session_id, now, new_expires_at=None):
        pass

    async def revoke_all_for_user(self, user_id, now):
        open_rows = [r for r in self.rows if r.user_id == user_id and r.revoked_at is None]
        for row in open_rows:
            row.revoked_at = now
        return len(open_rows)


def test_a_disabled_persons_old_cookie_is_anonymous_and_stays_dead_after_enable(monkeypatch):
    from Backend.app.api import auth as auth_api
    from Backend.app.auth import caller as caller_module
    from Backend.app.auth.sessions import SESSION_COOKIE

    repo = SessionRepo()
    admin = repo.add_user("admin", email="boss@example.invalid")
    person = repo.add_user("user", email="friend@example.invalid")
    admin_token, person_token = repo.sign_in(admin), repo.sign_in(person)
    monkeypatch.setattr(config.stage, "STAGE", "prod")
    monkeypatch.setattr(caller_module, "AsyncSessionLocal", lambda: FakeDb())
    monkeypatch.setattr(caller_module, "AuthRepository", lambda _db: repo)
    monkeypatch.setattr(people_api, "AuthRepository", lambda _db: repo)
    clear_policy_cache()
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    app.include_router(people_api.router, prefix="/api")
    db = FakeDb()
    app.dependency_overrides[get_async_db] = lambda: db
    admin_client = TestClient(app, base_url="https://testserver", headers={"Authorization": "Bearer " + admin_token})
    person_client = TestClient(app, base_url="https://testserver", cookies={SESSION_COOKIE: person_token})

    assert person_client.get("/api/auth/me").json() == {"user": {"displayName": "Someone", "role": "user"}}
    disabled = admin_client.post(f"/api/people/users/{person.id}/disable")
    assert disabled.status_code == 200, disabled.text
    assert person_client.get("/api/auth/me").json() == {"user": None}
    assert person_client.get("/api/people/users").status_code == 401
    assert admin_client.post(f"/api/people/users/{person.id}/enable").status_code == 200
    assert person_client.get("/api/auth/me").json() == {"user": None}            # the old cookie stays dead
    assert person_client.get("/api/people/users").status_code == 401
    assert admin_client.get("/api/auth/me").json()["user"]["role"] == "admin"    # the admin's own session is untouched


# --- no advertising of the routes on malformed ids ------------------------------------------------------------------------------

MALFORMED = [("POST", "/api/people/users/not-a-uuid/disable"), ("POST", "/api/people/users/not-a-uuid/role"),
             ("POST", "/api/people/invites/not-a-uuid/revoke")]


@pytest.mark.parametrize("role,status", [("anonymous", 401), ("user", 404), ("contributor", 404)])
def test_non_admins_get_the_gate_answer_not_422_on_malformed_ids_and_bodies(monkeypatch, role, status):
    caller = ANONYMOUS_CALLER if role == "anonymous" else Caller(
        user_id=uuid.uuid4(), role=Role[role.upper()], display_name="x", session_id=uuid.uuid4(), via="cookie")
    client = make_client(monkeypatch, FakeRepo(), caller)
    for method, path in MALFORMED:
        assert client.request(method, path, json={"role": 5}).status_code == status, path
    assert client.post("/api/people/invites", json={"nope": 1}).status_code == status


def test_dev_refusal_comes_before_validation(monkeypatch):
    client = make_client(monkeypatch, FakeRepo(), ANONYMOUS_CALLER, stage="dev")
    for method, path in MALFORMED:
        response = client.request(method, path, json={"role": 5})
        assert response.status_code == 409 and response.json() == {"detail": "people_are_managed_on_prod"}, path
    assert client.post("/api/people/invites", json={"nope": 1}).status_code == 409
