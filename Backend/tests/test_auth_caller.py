"""Caller resolution on prod (auth A1, Task 3): session lookup, CSRF origin rule, throttled touch, sliding renewal.

Runs a mini app with APP_STAGE=prod in process. The resolver's database session and repository are replaced by fakes
that keep the session rows in memory, so no database is used. The real SQL is covered by
tests/integration/test_auth_repository.py.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Depends, FastAPI, Response
from fastapi.testclient import TestClient

import config.stage
from Backend.app import observability, stage_policy
from Backend.app.api import images as images_api
from Backend.app.auth import caller as caller_module
from Backend.app.auth import sessions as sessions_module
from Backend.app.auth.roles import Caller
from Backend.app.auth.sessions import SESSION_COOKIE, clear_session_cookie
from Backend.app.middleware import ClientContextMiddleware
from Backend.app.observability import metrics
from Backend.app.services import abuse, history_recorder, impression_recorder
from Backend.app.services import image_service as image_service_module
from Backend.app.services.image_service import ImageService
from Backend.app.stage_policy import ANON, GUEST, ROUTE_POLICY, USER, clear_policy_cache, current_caller, make_router

OWN_ORIGIN = "https://general.example.invalid"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
DAYS_30 = timedelta(days=30)


@dataclass
class FakeUser:
    role: str = "user"
    status: str = "active"
    display_name: str = "Someone"
    id: uuid.UUID = field(default_factory=uuid.uuid4)


@dataclass
class FakeSession:
    token_hash: str
    user: FakeUser
    expires_at: datetime
    last_seen_at: datetime
    revoked_at: datetime | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)


class Store:
    def __init__(self):
        self.rows: list[FakeSession] = []
        self.lookups: list[str] = []
        self.touches: list[tuple] = []
        self.commits = 0
        self.fail_with: Exception | None = None

    def add(self, token: str, **kwargs) -> FakeSession:
        defaults = dict(user=FakeUser(), expires_at=NOW + DAYS_30, last_seen_at=NOW)
        defaults.update(kwargs)
        row = FakeSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), **defaults)
        self.rows.append(row)
        return row


class FakeRepository:
    """Mirrors AuthRepository's contract (not revoked, not expired, user active)."""

    def __init__(self, store: Store):
        self.store = store

    async def find_active_session(self, token_hash, now):
        self.store.lookups.append(token_hash)
        if self.store.fail_with is not None:
            raise self.store.fail_with
        for row in self.store.rows:
            if (row.token_hash == token_hash and row.revoked_at is None and row.expires_at > now
                    and row.user.status == "active"):
                return row, row.user
        return None

    async def touch_session(self, session_id, now, new_expires_at=None):
        self.store.touches.append((session_id, now, new_expires_at))
        for row in self.store.rows:
            if row.id == session_id:
                row.last_seen_at = now
                if new_expires_at is not None:
                    row.expires_at = new_expires_at


class FakeDb:
    def __init__(self, store):
        self.store = store

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def commit(self):
        self.store.commits += 1


@pytest.fixture
def store(monkeypatch):
    store = Store()
    clock = {"now": NOW}
    store.clock = clock
    monkeypatch.setattr(caller_module, "AsyncSessionLocal", lambda: FakeDb(store))
    monkeypatch.setattr(caller_module, "AuthRepository", lambda _db: FakeRepository(store))
    monkeypatch.setattr(caller_module, "_now", lambda: clock["now"])
    monkeypatch.setattr(sessions_module, "_own_origins", lambda: {OWN_ORIGIN})
    return store


@pytest.fixture
def client(monkeypatch, store):
    monkeypatch.setattr(config.stage, "STAGE", "prod")
    for method, path, verdict in (("GET", "/user", USER), ("POST", "/user", USER), ("GET", "/anon", ANON),
                                  ("POST", "/logout", ANON), ("GET", "/anon-plain", ANON),
                                  ("POST", "/anon-plain", ANON)):
        monkeypatch.setitem(ROUTE_POLICY, (method, "/api/auth-test" + path), verdict)
    clear_policy_cache()
    router = make_router(prefix="/auth-test")

    def who(caller: Caller = Depends(current_caller)):
        return {"role": caller.role.name, "via": caller.via, "session": str(caller.session_id)}

    router.get("/user")(who)
    router.post("/user")(who)
    router.get("/anon")(who)

    def plain():   # an ANON handler that never asks who the caller is (like the image bytes route)
        return {"ok": True}

    router.get("/anon-plain")(plain)
    router.post("/anon-plain")(plain)

    @router.post("/logout")
    def logout(response: Response):
        clear_session_cookie(response)
        return {}

    app = FastAPI()
    app.include_router(router, prefix="/api")
    yield TestClient(app, base_url="https://testserver")
    clear_policy_cache()


def test_the_session_resolver_is_the_installed_default():
    # installed in stage_policy itself, so a prod process cannot skip it; tests replace it with monkeypatch
    assert stage_policy.caller_resolver is stage_policy._session_resolver


def test_no_token_is_anonymous_without_a_lookup(client, store):
    assert client.get("/api/auth-test/user").status_code == 401
    assert client.get("/api/auth-test/anon").json()["role"] == "ANONYMOUS"
    assert store.lookups == []


def test_valid_cookie_and_bearer_resolve_the_user(client, store):
    row = store.add("tok", user=FakeUser(role="contributor"))
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/user").json() == {"role": "CONTRIBUTOR", "via": "cookie", "session": str(row.id)}
    client.cookies.clear()
    response = client.get("/api/auth-test/user", headers={"Authorization": "Bearer tok"})
    assert response.json() == {"role": "CONTRIBUTOR", "via": "bearer", "session": str(row.id)}
    # the repository only ever sees the hash
    assert store.lookups == [hashlib.sha256(b"tok").hexdigest()] * 2


def test_bearer_wins_over_cookie(client, store):
    store.add("cookie-tok", user=FakeUser(role="user"))
    store.add("bearer-tok", user=FakeUser(role="admin"))
    client.cookies.set(SESSION_COOKIE, "cookie-tok")
    response = client.get("/api/auth-test/user", headers={"Authorization": "Bearer bearer-tok"})
    assert response.json()["role"] == "ADMIN" and response.json()["via"] == "bearer"


@pytest.mark.parametrize("kwargs", [
    {"expires_at": NOW - timedelta(seconds=1)},
    {"revoked_at": NOW - timedelta(minutes=5)},
], ids=["expired", "revoked"])
def test_expired_or_revoked_session_is_anonymous(client, store, kwargs):
    store.add("tok", **kwargs)
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.get("/api/auth-test/user")
    assert response.status_code == 401 and response.json() == {"detail": "Not authenticated"}
    assert client.get("/api/auth-test/anon").json()["role"] == "ANONYMOUS"


def test_disabled_user_is_anonymous_immediately(client, store):
    row = store.add("tok")
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/user").status_code == 200
    row.user.status = "disabled"
    response = client.get("/api/auth-test/user")
    assert response.status_code == 401 and response.json() == {"detail": "Not authenticated"}   # not 404, not served


@pytest.mark.parametrize("headers, status", [
    ({}, 403),
    ({"Origin": "null"}, 403),
    ({"Origin": "https://evil.example"}, 403),
    ({"Origin": OWN_ORIGIN + ".evil.example"}, 403),
    ({"Origin": OWN_ORIGIN}, 200),
], ids=["no-origin", "null", "foreign", "suffix", "own"])
def test_cookie_write_needs_own_origin(client, store, headers, status):
    store.add("tok")
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.post("/api/auth-test/user", headers=headers)
    assert response.status_code == status, response.text
    if status == 403:
        assert response.json() == {"detail": "Bad origin"}
        assert store.lookups == [], "refused before the session lookup and the handler"


def test_cookie_write_check_also_applies_to_an_unknown_cookie(client, store):
    client.cookies.set(SESSION_COOKIE, "not-a-session")
    assert client.post("/api/auth-test/user").json() == {"detail": "Bad origin"}


def test_bearer_write_without_origin_and_cookie_read_without_origin_pass(client, store):
    store.add("tok")
    assert client.post("/api/auth-test/user", headers={"Authorization": "Bearer tok"}).status_code == 200
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/user").status_code == 200
    assert client.head("/api/auth-test/user").status_code in (200, 405)   # HEAD is a read: never 403
    assert client.head("/api/auth-test/user").status_code != 403


def test_last_seen_written_at_most_hourly(client, store):
    store.add("tok", last_seen_at=NOW - timedelta(hours=2), expires_at=NOW + DAYS_30 - timedelta(hours=1))
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/user").status_code == 200
    store.clock["now"] = NOW + timedelta(minutes=10)
    assert client.get("/api/auth-test/user").status_code == 200
    assert len(store.touches) == 1 and store.touches[0][1] == NOW and store.touches[0][2] is None
    assert store.commits == 1
    store.clock["now"] = NOW + timedelta(minutes=61)
    client.get("/api/auth-test/user")
    assert len(store.touches) == 2


def test_sliding_renewal_after_24h(client, store):
    # issued 25 hours ago: expires 30 days after issue
    store.add("tok", expires_at=NOW + DAYS_30 - timedelta(hours=25), last_seen_at=NOW - timedelta(minutes=5))
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.get("/api/auth-test/user")
    assert response.status_code == 200
    assert store.touches == [(store.rows[0].id, NOW, NOW + DAYS_30)]
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=tok;") and "Max-Age=2592000" in cookie
    # renewed: the next request within 24 hours neither writes nor re-sets the cookie
    store.clock["now"] = NOW + timedelta(minutes=10)
    response = client.get("/api/auth-test/user")
    assert "set-cookie" not in response.headers and len(store.touches) == 1


def test_recent_session_is_not_renewed(client, store):
    store.add("tok", expires_at=NOW + DAYS_30 - timedelta(hours=23))
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.get("/api/auth-test/user")
    assert "set-cookie" not in response.headers and store.touches == []


def test_bearer_session_slides_without_a_cookie(client, store):
    store.add("tok", expires_at=NOW + DAYS_30 - timedelta(hours=25))
    response = client.get("/api/auth-test/user", headers={"Authorization": "Bearer tok"})
    assert response.status_code == 200 and "set-cookie" not in response.headers
    assert store.touches[0][2] == NOW + DAYS_30


def test_renewal_never_overrides_a_cookie_the_handler_set(client, store):
    store.add("tok", expires_at=NOW + DAYS_30 - timedelta(hours=25))
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.post("/api/auth-test/logout", headers={"Origin": OWN_ORIGIN})
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 1 and "Max-Age=0" in cookies[0]


def test_resolver_failure_is_503_without_details(client, store, caplog):
    store.add("tok")
    store.fail_with = RuntimeError("connection to secret-host refused")
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.get("/api/auth-test/user")
    assert response.status_code == 503 and response.json() == {"detail": "Service unavailable"}
    assert "secret-host" not in caplog.text and "tok" not in response.text
    # an ANON route that asks for the caller is refused the same way (the lazy lookup fails) ...
    assert client.get("/api/auth-test/anon").status_code == 503
    # ... while one that never asks is served: the gate does not look the session up on ANON routes (R9)
    assert client.get("/api/auth-test/anon-plain").json() == {"ok": True}


def test_resolver_logs_no_private_value(client, store, caplog):
    row = store.add("tok", last_seen_at=NOW - timedelta(hours=2), expires_at=NOW + DAYS_30 - timedelta(hours=25))
    client.cookies.set(SESSION_COOKIE, "tok")
    caplog.set_level("DEBUG")
    client.get("/api/auth-test/user")
    client.post("/api/auth-test/user")
    for private in ("tok", str(row.id), str(row.user.id), row.user.display_name, row.token_hash):
        assert private not in caplog.text


def test_dev_never_resolves(monkeypatch, store):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    router = make_router(prefix="/auth-dev")

    @router.post("/x")
    def x(caller: Caller = Depends(current_caller)):
        return {"role": caller.role.name}

    monkeypatch.setitem(ROUTE_POLICY, ("POST", "/api/auth-dev/x"), USER)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.post("/api/auth-dev/x").json() == {"role": "ADMIN"}
    assert store.lookups == []


# ruling R9: no session lookup in the gate on ANON routes; `current_caller` resolves lazily, once


def test_anon_route_without_current_caller_performs_no_lookup(client, store):
    store.add("tok")
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/anon-plain").json() == {"ok": True}
    assert client.get("/api/auth-test/anon-plain", headers={"Authorization": "Bearer tok"}).status_code == 200
    assert store.lookups == []


def test_anon_route_with_current_caller_resolves_once(client, store):
    store.add("tok", user=FakeUser(role="admin"))
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/anon").json()["role"] == "ADMIN"
    assert len(store.lookups) == 1


def test_user_route_resolves_once_in_the_gate_and_reuses_it(client, store):
    store.add("tok")
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get("/api/auth-test/user").status_code == 200   # the handler depends on current_caller too
    assert len(store.lookups) == 1


def test_csrf_is_enforced_on_anon_cookie_writes(client, store):
    client.cookies.set(SESSION_COOKIE, "tok")
    for path in ("/api/auth-test/anon-plain", "/api/auth-test/logout"):
        response = client.post(path, headers={"Origin": "https://evil.example"})
        assert response.status_code == 403 and response.json() == {"detail": "Bad origin"}, path
        assert client.post(path).status_code == 403, path
        assert client.post(path, headers={"Origin": OWN_ORIGIN}).status_code == 200, path
    assert store.lookups == []
    # no cookie, no rule: an anonymous cross-site POST to an ANON route is not a cookie write
    client.cookies.clear()
    assert client.post("/api/auth-test/anon-plain", headers={"Origin": "https://evil.example"}).status_code == 200


def test_renewal_also_happens_on_a_lazy_lookup(client, store):
    store.add("tok", expires_at=NOW + DAYS_30 - timedelta(hours=25))
    client.cookies.set(SESSION_COOKIE, "tok")
    response = client.get("/api/auth-test/anon")
    assert response.headers["set-cookie"].startswith(f"{SESSION_COOKIE}=tok;")
    assert store.touches[0][2] == NOW + DAYS_30


REAL_OWN_ORIGINS = sessions_module._own_origins


class _Settings:
    def __init__(self, origins):
        self.origins = origins

    def get(self, key, default=None):
        assert key == "cors.origins"
        return self.origins


@pytest.mark.parametrize("origins, own_passes", [
    ([], False), (None, False), ([""], False), ([OWN_ORIGIN], True),
], ids=["empty", "unset", "blank", "configured"])
def test_real_origins_setting_empty_refuses_every_cookie_write(client, store, monkeypatch, origins, own_passes):
    monkeypatch.setattr(sessions_module, "_own_origins", REAL_OWN_ORIGINS)
    monkeypatch.setattr(sessions_module, "settings", _Settings(origins))
    store.add("tok")
    client.cookies.set(SESSION_COOKIE, "tok")
    for headers in ({}, {"Origin": "null"}, {"Origin": "https://evil.example"}):
        assert client.post("/api/auth-test/user", headers=headers).status_code == 403
    response = client.post("/api/auth-test/user", headers={"Origin": OWN_ORIGIN})
    assert response.status_code == (200 if own_passes else 403)
    assert client.get("/api/auth-test/user").status_code == 200   # reads are never refused


# guest access (#342): a GUEST route always resolves the caller; an anonymous one is served under the guest limit in guest mode

GUEST_URL = "/api/guest-test/read"


@pytest.fixture
def guest_app(monkeypatch, store):
    """Client factory: `guest_app(mode)` is a prod app with one GUEST route (GET and POST) and prod's 90 guest reads a minute."""
    class Values:
        def __init__(self, values):
            self.values = values

        def get(self, key, default=None):
            return self.values.get(key, default)

    def build(mode):
        monkeypatch.setattr(config.stage, "STAGE", "prod")
        monkeypatch.setattr(stage_policy, "settings", Values({"auth.anonymous_access": mode}))
        monkeypatch.setattr(abuse, "settings", Values({"abuse.guest_reads_per_min": 90}))
        for method in ("GET", "POST"):
            monkeypatch.setitem(ROUTE_POLICY, (method, GUEST_URL), GUEST)
        clear_policy_cache()
        router = make_router(prefix="/guest-test")

        def read(caller: Caller = Depends(current_caller)):   # a sync handler: runs in a worker thread with a copied context
            return {"role": caller.role.name, "via": caller.via, "guest": abuse.current_guest.get()}

        router.get("/read")(read)
        router.post("/read")(read)
        app = FastAPI()
        app.add_middleware(ClientContextMiddleware)
        app.include_router(router, prefix="/api")
        return TestClient(app, base_url="https://testserver")

    # a frozen clock, so that the bucket does not refill while a test counts to 90
    monkeypatch.setattr(abuse.limiter("guest_read"), "_clock", lambda: 1000.0)
    abuse.reset_limiters()
    yield build
    abuse.reset_limiters()
    clear_policy_cache()


def test_the_91st_guest_read_is_429_and_signed_in_callers_are_unaffected(guest_app, store):
    client = guest_app("guest")
    store.add("tok")
    # signed-in reads first: they spend nothing of the address's guest budget
    for _ in range(100):
        assert client.get(GUEST_URL, headers={"Authorization": "Bearer tok"}).status_code == 200
    assert len(abuse.limiter("guest_read")) == 0
    guests = [client.get(GUEST_URL) for _ in range(91)]
    assert [r.status_code for r in guests] == [200] * 90 + [429]
    assert guests[0].json() == {"role": "ANONYMOUS", "via": "none", "guest": True}
    assert guests[-1].headers["retry-after"] == "60"
    # and the same address still reads when signed in, by bearer and by cookie, unmarked
    assert client.get(GUEST_URL, headers={"Authorization": "Bearer tok"}).json() == {"role": "USER", "via": "bearer", "guest": False}
    client.cookies.set(SESSION_COOKIE, "tok")
    assert client.get(GUEST_URL).json() == {"role": "USER", "via": "cookie", "guest": False}


@pytest.mark.parametrize("kwargs", [
    None, {"expires_at": NOW - timedelta(seconds=1)}, {"revoked_at": NOW}, {"user": FakeUser(status="disabled")},
], ids=["forged", "expired", "revoked", "disabled"])
@pytest.mark.parametrize("via", ["cookie", "bearer"])
def test_a_token_without_a_session_is_served_and_charged_as_a_guest(guest_app, store, via, kwargs):
    client = guest_app("guest")
    if kwargs is not None:
        store.add("stale", **kwargs)
    headers = {"Authorization": "Bearer stale"} if via == "bearer" else {"Cookie": f"{SESSION_COOKIE}=stale"}
    responses = [client.get(GUEST_URL, headers=headers) for _ in range(91)]
    assert [r.status_code for r in responses] == [200] * 90 + [429]
    assert responses[0].json() == {"role": "ANONYMOUS", "via": "none", "guest": True}
    assert len(store.lookups) == 91


def test_a_guest_without_a_token_costs_no_lookup(guest_app, store):
    assert guest_app("guest").get(GUEST_URL).status_code == 200
    assert store.lookups == []


def test_closed_mode_refuses_anonymous_callers_and_charges_nobody(guest_app, store):
    client = guest_app("closed")
    store.add("tok")
    for headers in ({}, {"Authorization": "Bearer forged"}):
        response = client.get(GUEST_URL, headers=headers)
        assert response.status_code == 401 and response.json() == {"detail": "Not authenticated"}
    assert client.get(GUEST_URL, headers={"Authorization": "Bearer tok"}).json()["guest"] is False
    assert len(abuse.limiter("guest_read")) == 0


@pytest.mark.parametrize("mode", ["closed", "guest"])
def test_a_failed_lookup_on_a_guest_route_is_503_not_a_guest(guest_app, store, mode):
    client = guest_app(mode)
    store.fail_with = RuntimeError("db down")
    assert client.get(GUEST_URL, headers={"Authorization": "Bearer tok"}).status_code == 503
    assert len(abuse.limiter("guest_read")) == 0


def test_a_cross_site_cookie_write_is_still_403_in_guest_mode(guest_app, store):
    client = guest_app("guest")
    assert client.post(GUEST_URL).status_code == 200
    response = client.post(GUEST_URL, headers={"Cookie": f"{SESSION_COOKIE}=stale", "Origin": "https://evil.example"})
    assert response.status_code == 403 and response.json() == {"detail": "Bad origin"}


def test_guest_mode_wrong_method_is_the_closed_answer_and_uncharged(guest_app, store):
    client = guest_app("guest")
    response = client.delete(GUEST_URL)
    assert response.status_code == 401 and response.headers.get("allow") is None
    assert len(abuse.limiter("guest_read")) == 0


# the guest mark in the recorded rows (#342): the real GET /api/images and /similar handlers behind the real gate

@pytest.fixture
def recording_app(monkeypatch, store):
    """A prod app with the two recording GUEST routes; returns (client, history rows, impression rows) as they would be inserted."""
    history, impressions = [], []

    class Values:
        def __init__(self, values):
            self.values = values

        def get(self, key, default=None):
            return self.values.get(key, default)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def begin(self):
            return self

        def begin_nested(self):
            return self

        def add(self, record):
            history.append(record)

        async def execute(self, statement, rows):
            impressions.extend(rows)

        async def flush(self):
            pass

        async def commit(self):
            pass

    monkeypatch.setattr(config.stage, "STAGE", "prod")
    monkeypatch.setattr(stage_policy, "settings", Values({"auth.anonymous_access": "guest"}))
    monkeypatch.setattr(abuse, "settings", Values({}))
    monkeypatch.setattr(history_recorder, "AsyncSessionLocal", Session)
    monkeypatch.setattr(impression_recorder, "impressions_enabled", lambda: True)
    monkeypatch.setattr(image_service_module, "outcomes_enabled", lambda: False)
    monkeypatch.setattr(ImageService, "_fill_texts_and_tags", AsyncMock())
    image = SimpleNamespace(id=uuid.uuid4(), filename="a.jpg", flagged=False, created_at=datetime(2026, 1, 1), score=None)
    repo = AsyncMock()
    repo.session = Session()
    repo.search.return_value = ([image], {})
    repo.get_embedding.return_value = [0.0]
    repo.get_similar.return_value = [(image.id, 0.1, image.filename, False)]
    clear_policy_cache()
    router = make_router(prefix="/images")
    router.get("")(images_api.get_images)
    router.get("/{image_id}/similar")(images_api.get_similar_images)
    router.get("/meme/{image_id}")(images_api.get_meme)
    app = FastAPI()
    app.add_middleware(ClientContextMiddleware)
    app.include_router(router, prefix="/api")
    app.dependency_overrides[images_api.get_image_service] = lambda: ImageService(repo, AsyncMock(), AsyncMock())
    abuse.reset_limiters()
    yield TestClient(app, base_url="https://testserver"), history, impressions, repo
    abuse.reset_limiters()
    clear_policy_cache()


def test_a_guest_search_and_similar_view_are_marked_and_signed_in_ones_are_not(recording_app, store):
    client, history, impressions, _ = recording_app
    store.add("tok")
    signed_in = {"Authorization": "Bearer tok"}
    for headers in ({}, signed_in, {}):     # the same app: the mark of one request does not reach the next
        assert client.get("/api/images", params={"q": "cat"}, headers=headers).status_code == 200
        assert client.get(f"/api/images/{uuid.uuid4()}/similar", headers=headers).status_code == 200
    assert [row.guest for row in history] == [True, False, True]
    assert [(row["surface"], row["guest"]) for row in impressions] == [
        ("search", True), ("similar", True), ("search", False), ("similar", False), ("search", True), ("similar", True)]


def test_a_guest_over_the_recording_budget_is_served_but_not_recorded(recording_app, store, monkeypatch):
    client, history, impressions, _ = recording_app
    store.add("tok")
    monkeypatch.setattr(abuse.settings, "values", {"abuse.guest_recording_per_min": 2, "abuse.recording_per_min": 100})

    def search(headers=None):
        response = client.get("/api/images", params={"q": "cat"}, headers=headers or {})
        assert response.status_code == 200 and len(response.json()["items"]) == 1

    for _ in range(3):
        search()
    assert (len(history), len(impressions)) == (1, 1)     # one history row and one impression row spent the two tokens
    for _ in range(3):
        search({"Authorization": "Bearer tok"})
    assert [row.guest for row in history] == [True, False, False, False]
    assert [row["guest"] for row in impressions] == [True, False, False, False]


# the guest request metric (#342): only guest requests that passed both limits count

def guest_counts() -> tuple[float, float]:
    """(read, search) of guest_requests_total."""
    values = {s.labels["kind"]: s.value for f in metrics.GUEST_REQUESTS.collect() for s in f.samples
              if s.name.endswith("_total")}
    return values.get("read", 0.0), values.get("search", 0.0)


def counted(action) -> tuple[float, float]:
    before = guest_counts()
    action()
    after = guest_counts()
    return after[0] - before[0], after[1] - before[1]


@pytest.fixture
def metrics_on(monkeypatch):
    monkeypatch.setattr(observability, "enabled", lambda: True)


def test_served_guest_reads_are_counted_refused_and_signed_in_ones_are_not(metrics_on, guest_app, store):
    client = guest_app("guest")
    store.add("tok")
    assert counted(lambda: [client.get(GUEST_URL) for _ in range(91)]) == (90, 0)
    assert counted(lambda: client.get(GUEST_URL, headers={"Authorization": "Bearer tok"})) == (0, 0)
    assert counted(lambda: guest_app("closed").get(GUEST_URL)) == (0, 0)


def test_a_served_guest_search_counts_as_read_and_search(metrics_on, recording_app, store, monkeypatch):
    client = recording_app[0]
    store.add("tok")
    monkeypatch.setattr(abuse.settings, "values", {"abuse.guest_search_per_min": 1, "abuse.max_q_chars": 5})

    def get(**kwargs):
        return lambda: client.get("/api/images", **kwargs)

    assert counted(get()) == (1, 0)                                          # the browse feed is no search
    assert counted(get(params={"q": "cat"})) == (1, 1)
    assert counted(get(params={"q": "cat"})) == (0, 0)                        # 429 by the search limit: neither
    assert counted(get(params={"q": "too long"})) == (0, 0)                   # 422: not served
    assert counted(get()) == (1, 0)                                          # no search mark left over
    assert counted(get(params={"q": "cat"}, headers={"Authorization": "Bearer tok"})) == (0, 0)


@pytest.mark.parametrize("source", ["description", "description_note", "description_all"])
def test_a_guest_description_similar_view_draws_on_the_search_limit(recording_app, store, monkeypatch, source):
    client = recording_app[0]
    store.add("tok")
    monkeypatch.setattr(abuse.settings, "values", {"abuse.guest_search_per_min": 1})
    for name in ("get_similar_by_description", "get_similar_by_note", "get_similar_by_description_all"):
        getattr(recording_app[3], name).return_value = []
    url = f"/api/images/{uuid.uuid4()}/similar"
    assert [client.get(url, params={"source": source}).status_code for _ in range(2)] == [200, 429]
    assert [client.get(url).status_code for _ in range(3)] == [200] * 3     # the image source is an indexed cheap read
    signed_in = {"Authorization": "Bearer tok"}
    assert [client.get(url, params={"source": source}, headers=signed_in).status_code for _ in range(3)] == [200] * 3


# the guest limits are per client address (#342)

FIRST_ADDRESS, SECOND_ADDRESS = ("203.0.113.1", 50000), ("203.0.113.2", 50000)
SPOOFED = {"X-Forwarded-For": "198.51.100.9"}


def client_at(client, address):
    return TestClient(client.app, base_url="https://testserver", client=address)


def test_the_guest_read_limit_is_per_client_address(guest_app, store):
    client = guest_app("guest")
    first, second = client_at(client, FIRST_ADDRESS), client_at(client, SECOND_ADDRESS)
    assert [first.get(GUEST_URL).status_code for _ in range(91)] == [200] * 90 + [429]
    assert first.get(GUEST_URL, headers=SPOOFED).status_code == 429     # the header is not what names a client
    assert second.get(GUEST_URL).status_code == 200


def test_the_guest_search_limit_is_per_client_address(recording_app, store, monkeypatch):
    client = recording_app[0]
    monkeypatch.setattr(abuse.settings, "values", {"abuse.guest_search_per_min": 1})
    first, second = client_at(client, FIRST_ADDRESS), client_at(client, SECOND_ADDRESS)
    search = {"url": "/api/images", "params": {"q": "cat"}}
    assert [first.get(**search).status_code for _ in range(2)] == [200, 429]
    assert first.get(**search, headers=SPOOFED).status_code == 429
    assert second.get(**search).status_code == 200


def test_an_anonymous_visitor_opens_a_meme_through_the_gate_and_is_not_shown_its_note_or_file_name(recording_app, store):
    client, repo = recording_app[0], recording_app[3]
    repo.get_meme_data.return_value = ("a.jpg", ["text"], [])
    repo.get_is_flagged.return_value = False
    repo.get_description_note.return_value = "the owner's note"
    store.add("tok")
    url = f"/api/images/meme/{uuid.uuid4()}"

    response = client.get(url)

    assert response.status_code == 200
    assert response.json()["originalFileName"] is None and response.json()["descriptionNote"] is None
    signed_in = client.get(url, headers={"Authorization": "Bearer tok"}).json()
    assert signed_in["originalFileName"] == "a.jpg" and signed_in["descriptionNote"] == "the owner's note"
