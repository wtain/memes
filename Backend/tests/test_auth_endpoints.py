"""Auth routes (auth A1, Task 5): Google web sign-in, Android token exchange, me and logout.

Runs the auth router in a mini app with APP_STAGE=prod. Google is never called: ID tokens come from a fake identity provider
(Backend/tests/auth_fakes.py) whose key set replaces the process JWKS client, and the web flow's code exchange
(`web_flow.exchange_code`) is patched. The database is an in-memory repository shared by the routes and the session resolver.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md (6.3, 6.4, 6.5).
"""
import base64
import hashlib
import json
import logging
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError

import config.stage
from Backend.app import observability
from Backend.app.api import auth as auth_api
from Backend.app.error_handlers import validation_error_handler
from Backend.app.auth import caller as caller_module
from Backend.app.auth import google, web_flow
from Backend.app.auth import sessions as sessions_module
from Backend.app.auth.android_nonce import issue_nonce
from Backend.app.auth.google import TokenInvalid
from Backend.app.auth.sessions import SESSION_COOKIE
from Backend.app.auth.tokens import hash_token, new_token
from Backend.app.observability import metrics
from Backend.app.services import abuse
from Backend.app.stage_policy import ANON, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .auth_fakes import FakeIdp
from .test_auth_claim import FakeAuthRepository

OWN_ORIGIN = "https://general.example.invalid"
STATE_SECRET = "test-state-secret-" + "s" * 32
CLIENT_SECRET = "test-client-secret"
REFUSAL = "/signin?error=not_invited"
REFUSED_REDIRECT = "/signin?error=refused"
NOT_INVITED = {"detail": "This account is not invited.", "code": "not_invited"}
REFUSED = {"detail": "Sign-in was refused.", "code": "refused"}
SCHEMAS = Path(__file__).resolve().parents[2] / "shared" / "schemas"
AUTH_ROUTES = {
    ("GET", "/api/auth/login/google"), ("GET", "/api/auth/callback/google"), ("POST", "/api/auth/token/google"),
    ("POST", "/api/auth/logout"), ("GET", "/api/auth/me"), ("GET", "/api/auth/nonce"),
}


class SessionStore(FakeAuthRepository):
    """FakeAuthRepository plus the session methods, so the routes and the caller resolver share one store."""

    def __init__(self):
        super().__init__()
        self.sessions: list[SimpleNamespace] = []
        self.fail_create_user: Exception | None = None

    async def create_user(self, email, display_name, role):
        if self.fail_create_user is not None:
            raise self.fail_create_user
        return await super().create_user(email, display_name, role)

    async def create_session(self, user_id, client, expires_at):
        token = new_token()
        row = SimpleNamespace(id=uuid.uuid4(), token_hash=hash_token(token), user_id=user_id, client=client,
                              expires_at=expires_at, last_seen_at=expires_at, revoked_at=None)
        self.sessions.append(row)
        return row, token

    async def find_active_session(self, token_hash, now):
        for row in self.sessions:
            user = self._user(row.user_id)
            if row.token_hash == token_hash and row.revoked_at is None and row.expires_at > now \
                    and user.status == "active":
                return row, user
        return None

    async def touch_session(self, session_id, now, new_expires_at=None):
        pass

    async def revoke_session(self, session_id, now):
        for row in self.sessions:
            if row.id == session_id and row.revoked_at is None:
                row.revoked_at = now


class FakeDb:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def idp(monkeypatch):
    idp = FakeIdp()
    monkeypatch.setattr(google, "_JWKS_CLIENT", idp.jwks_client())
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", idp.client_id)
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("AUTH_STATE_SECRET", STATE_SECRET)
    return idp


@pytest.fixture
def store(monkeypatch):
    store = SessionStore()
    db = FakeDb()
    store.db = db
    monkeypatch.setattr(auth_api, "AuthRepository", lambda _db: store)
    monkeypatch.setattr(caller_module, "AsyncSessionLocal", lambda: db)
    monkeypatch.setattr(caller_module, "AuthRepository", lambda _db: store)
    monkeypatch.setattr(sessions_module, "_own_origins", lambda: {OWN_ORIGIN})
    monkeypatch.setattr(web_flow, "own_origin", lambda: OWN_ORIGIN)
    return store


@pytest.fixture(autouse=True)
def _limits():
    abuse.reset_limiters()
    yield
    abuse.reset_limiters()


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(observability, "enabled", lambda: True)


@pytest.fixture
def client(monkeypatch, idp, store):
    monkeypatch.setattr(config.stage, "STAGE", "prod")
    clear_policy_cache()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(auth_api.router, prefix="/api")
    app.dependency_overrides[get_async_db] = lambda: store.db
    yield TestClient(app, base_url="https://testserver", follow_redirects=False)
    clear_policy_cache()


def signin_count(outcome: str) -> float:
    return sum(s.value for f in metrics.AUTH_SIGNIN.collect() for s in f.samples
               if s.name == "auth_signin_total" and s.labels.get("outcome") == outcome)


def rate_limited_count(scope: str) -> float:
    return sum(s.value for f in metrics.RATE_LIMITED.collect() for s in f.samples
               if s.name == "rate_limited_total" and s.labels.get("scope") == scope)


def set_cookies(response) -> dict[str, str]:
    return {header.split("=", 1)[0]: header for header in response.headers.get_list("set-cookie")}


def start_login(client, next_value="/memes/abc"):
    response = client.get("/api/auth/login/google", params={"next": next_value} if next_value is not None else None)
    assert response.status_code == 302, response.text
    cookie_header = set_cookies(response)[web_flow.FLOW_COOKIE]
    value = cookie_header.split(";", 1)[0].split("=", 1)[1]
    return response, web_flow.unpack_state(value), value


def patch_exchange(monkeypatch, idp, seen=None, _nonce=None, **claims):
    async def fake_exchange(code, verifier, redirect_uri):
        if seen is not None:
            seen.append((code, verifier, redirect_uri))
        return idp.mint(nonce=_nonce, **claims)

    monkeypatch.setattr(web_flow, "exchange_code", fake_exchange)


def web_sign_in(client, monkeypatch, idp, next_value="/memes/abc", code="the-code", **claims):
    _response, flow, _value = start_login(client, next_value)
    seen = []
    patch_exchange(monkeypatch, idp, seen, _nonce=flow.nonce, **claims)
    response = client.get("/api/auth/callback/google", params={"code": code, "state": flow.state})
    return response, flow, seen


# --- web flow -------------------------------------------------------------------------------------------------------------------

def test_login_redirects_to_google_with_pkce_and_sets_the_flow_cookie(client, idp):
    response, flow, _value = start_login(client, "/memes/abc")
    location = urlsplit(response.headers["location"])
    assert (location.scheme, location.netloc, location.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert query["response_type"] == "code"
    assert query["scope"] == "openid email profile"
    assert query["client_id"] == idp.client_id
    assert query["redirect_uri"] == OWN_ORIGIN + "/api/auth/callback/google"
    assert query["code_challenge_method"] == "S256"
    assert query["state"] == flow.state and query["nonce"] == flow.nonce
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).rstrip(b"=").decode()
    assert query["code_challenge"] == challenge
    assert flow.next == "/memes/abc"
    assert 43 <= len(flow.verifier) <= 128
    cookie = set_cookies(response)[web_flow.FLOW_COOKIE]
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert attributes == {"httponly", "max-age=600", "path=/", "samesite=lax", "secure"}
    assert response.headers["cache-control"] == "no-store"


def test_full_web_round_trip(client, monkeypatch, idp, store, on):
    store.add_invite("friend@gmail.com", role="contributor")
    ok = signin_count("ok")
    response, flow, seen = web_sign_in(client, monkeypatch, idp, "/memes/abc")
    assert response.status_code == 302 and response.headers["location"] == "/memes/abc"
    assert seen == [("the-code", flow.verifier, OWN_ORIGIN + "/api/auth/callback/google")]
    cookies = set_cookies(response)
    session_header = cookies[SESSION_COOKIE]
    token = session_header.split(";", 1)[0].split("=", 1)[1]
    attributes = {part.strip().lower() for part in session_header.split(";")[1:]}
    assert attributes == {"httponly", "max-age=2592000", "path=/", "samesite=lax", "secure"}
    flow_header = cookies[web_flow.FLOW_COOKIE].lower()
    assert "max-age=0" in flow_header and "path=/" in flow_header and "secure" in flow_header
    assert [row.client for row in store.sessions] == ["web"]
    assert store.sessions[0].token_hash == hash_token(token)
    assert store.db.commits >= 1
    assert signin_count("ok") == ok + 1
    me = client.get("/api/auth/me")       # the client now carries the session cookie
    assert me.json() == {"user": {"displayName": "Friend Person", "role": "contributor"}}


def test_tampered_state_cookie_is_refused(client, monkeypatch, idp, store, on):
    store.add_invite("friend@gmail.com")
    _response, flow, value = start_login(client)
    payload, mac = value.split(".")
    forged = web_flow.FlowState(state=flow.state, nonce=flow.nonce, verifier=flow.verifier, next="//evil.example",
                                issued_at=flow.issued_at)
    forged_payload = base64.urlsafe_b64encode(json.dumps(
        {"s": forged.state, "n": forged.nonce, "v": forged.verifier, "x": forged.next, "t": forged.issued_at}
    ).encode()).rstrip(b"=").decode()
    client.cookies.clear()
    client.cookies.set(web_flow.FLOW_COOKIE, forged_payload + "." + mac)
    patch_exchange(monkeypatch, idp, _nonce=flow.nonce)
    before = signin_count("invalid_token")
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": flow.state})
    assert response.status_code == 302 and response.headers["location"] == REFUSED_REDIRECT
    assert SESSION_COOKIE not in set_cookies(response) and store.sessions == []
    assert "max-age=0" in set_cookies(response)[web_flow.FLOW_COOKIE].lower()
    assert signin_count("invalid_token") == before + 1


def test_state_parameter_must_match_the_cookie(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    _response, flow, _value = start_login(client)
    patch_exchange(monkeypatch, idp, _nonce=flow.nonce)
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": "other-state"})
    assert response.headers["location"] == REFUSED_REDIRECT and store.sessions == []


def test_missing_flow_cookie_or_code_is_refused(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": "s"})
    assert response.status_code == 302 and response.headers["location"] == REFUSED_REDIRECT
    _response, flow, _value = start_login(client)
    response = client.get("/api/auth/callback/google", params={"error": "access_denied", "state": flow.state})
    assert response.headers["location"] == REFUSED_REDIRECT and store.sessions == []


def test_state_older_than_600_seconds_is_refused(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    clock = {"now": 1_800_000_000.0}
    monkeypatch.setattr(web_flow, "_time", lambda: clock["now"])
    _response, flow, _value = start_login(client)
    patch_exchange(monkeypatch, idp, _nonce=flow.nonce)
    clock["now"] += 601
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": flow.state})
    assert response.headers["location"] == REFUSED_REDIRECT and store.sessions == []


def test_unpack_state_checks_mac_and_age(monkeypatch):
    monkeypatch.setenv("AUTH_STATE_SECRET", STATE_SECRET)
    value = web_flow.pack_state("st", "no", "ve", "/x", now=1000)
    assert web_flow.unpack_state(value, now=1600) == web_flow.FlowState("st", "no", "ve", "/x", 1000)
    for bad in (value + "x", "x" + value, value.replace(".", ""), "", "a.b", value.split(".")[0] + ".AAAA"):
        with pytest.raises(TokenInvalid):
            web_flow.unpack_state(bad, now=1000)
    with pytest.raises(TokenInvalid):
        web_flow.unpack_state(value, now=1601)
    with pytest.raises(TokenInvalid):
        web_flow.unpack_state(value, now=900)          # issued in the future
    monkeypatch.setenv("AUTH_STATE_SECRET", "another-secret-" + "z" * 32)
    with pytest.raises(TokenInvalid):
        web_flow.unpack_state(value, now=1000)


@pytest.mark.parametrize("hostile", [
    "//evil.example", "/\\evil.example", "https://evil.example", "javascript:alert(1)", "", None, "/" + "a" * 512,
    "evil.example", "/\t/evil.example", "/\n/evil.example", "\\\\evil.example",
])
def test_next_is_same_origin_relative_only(hostile):
    assert web_flow.safe_next(hostile) == "/"


@pytest.mark.parametrize("value", ["/", "/memes/abc", "/search?q=cat&page=2", "/reply#x", "/" + "a" * 511])
def test_next_keeps_a_same_origin_path(value):
    assert web_flow.safe_next(value) == value


def test_login_with_hostile_next_redirects_home_after_sign_in(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    response, _flow, _seen = web_sign_in(client, monkeypatch, idp, next_value="//evil.example")
    assert response.headers["location"] == "/"


def test_web_refusals_tell_only_the_account_cases_apart(client, monkeypatch, idp, store, on):
    # not invited
    before = signin_count("not_invited")
    response, _flow, _seen = web_sign_in(client, monkeypatch, idp)
    assert response.headers["location"] == REFUSAL and signin_count("not_invited") == before + 1
    # unverified email
    store.add_invite("friend@gmail.com")
    before = signin_count("unverified_email")
    response, _flow, _seen = web_sign_in(client, monkeypatch, idp, email_verified=False)
    assert response.headers["location"] == REFUSED_REDIRECT and signin_count("unverified_email") == before + 1
    # disabled
    user = store.add_user("friend@gmail.com", status="disabled")
    store.identities[("google", "1000000000000000001")] = user.id
    before = signin_count("disabled")
    response, _flow, _seen = web_sign_in(client, monkeypatch, idp)
    assert response.headers["location"] == REFUSAL and signin_count("disabled") == before + 1
    assert store.sessions == []


def test_failed_code_exchange_is_refused(client, monkeypatch, idp, store):
    _response, flow, _value = start_login(client)

    async def failing(code, verifier, redirect_uri):
        raise web_flow.ExchangeUnavailable("URLError")

    monkeypatch.setattr(web_flow, "exchange_code", failing)
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": flow.state})
    assert response.headers["location"] == REFUSED_REDIRECT


def test_login_without_configuration_is_refused(client, monkeypatch, store):
    monkeypatch.setattr(web_flow, "own_origin", lambda: None)
    response = client.get("/api/auth/login/google")
    assert response.status_code == 302 and response.headers["location"] == REFUSED_REDIRECT
    assert "max-age=0" in set_cookies(response)[web_flow.FLOW_COOKIE].lower()   # only cleared, never set


def test_own_origin_is_the_first_configured_origin(monkeypatch):
    monkeypatch.setattr(web_flow, "settings", SimpleNamespace(
        get=lambda key, default=None: {"cors.origins": ["https://a.example/", "https://b.example"]}.get(key, default)))
    assert web_flow.own_origin() == "https://a.example"
    monkeypatch.setattr(web_flow, "settings", SimpleNamespace(get=lambda key, default=None: []))
    assert web_flow.own_origin() is None


def test_exchange_code_posts_the_pkce_verifier(monkeypatch, idp):
    sent = {}

    class FakeResponse:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, _limit=-1):
            return self.body

    def fake_urlopen(request, timeout):
        sent["url"], sent["timeout"] = request.full_url, timeout
        sent["form"] = {k: v[0] for k, v in parse_qs(request.data.decode()).items()}
        return FakeResponse(json.dumps({"id_token": "the-id-token", "access_token": "x"}).encode())

    monkeypatch.setattr(web_flow.urllib.request, "urlopen", fake_urlopen)
    import asyncio
    result = asyncio.run(web_flow.exchange_code("the-code", "the-verifier", OWN_ORIGIN + "/cb"))
    assert result == "the-id-token"
    assert sent["url"] == "https://oauth2.googleapis.com/token" and sent["timeout"] <= 10
    assert sent["form"] == {"code": "the-code", "code_verifier": "the-verifier", "client_id": idp.client_id,
                            "client_secret": CLIENT_SECRET, "redirect_uri": OWN_ORIGIN + "/cb",
                            "grant_type": "authorization_code"}

    def no_token(request, timeout):
        return FakeResponse(b'{"error": "invalid_grant"}')

    monkeypatch.setattr(web_flow.urllib.request, "urlopen", no_token)
    with pytest.raises(TokenInvalid):
        asyncio.run(web_flow.exchange_code("c", "v", "r"))


# --- Android token exchange -----------------------------------------------------------------------------------------------------

def _check_against_schema(value, schema_file):
    """A small structural check against shared/schemas (no jsonschema dependency): required keys, no extra keys, types, enums."""
    schema = json.loads((SCHEMAS / schema_file).read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    assert set(schema["required"]) <= set(value) <= set(schema["properties"]), (value, schema_file)
    for key, item in value.items():
        prop = schema["properties"][key]
        options = prop.get("oneOf", [prop])
        ok = False
        for option in options:
            if option.get("type") == "null" and item is None:
                ok = True
            elif "$ref" in option and isinstance(item, dict):
                _check_against_schema(item, option["$ref"].lstrip("./"))
                ok = True
            elif option.get("type") == "string" and isinstance(item, str):
                ok = "enum" not in option or item in option["enum"]
        assert ok, (key, item, schema_file)


def android_token(idp, **claims) -> str:
    """An ID token as the app gets it: minted with a fresh server nonce (GET /api/auth/nonce) unless `nonce` is given."""
    claims.setdefault("nonce", issue_nonce(STATE_SECRET, time.time()))
    return idp.mint(**claims)


def test_token_route_returns_a_bearer_session(client, idp, store, on):
    store.add_invite("friend@gmail.com", role="user")
    ok = signin_count("ok")
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp)})
    assert response.status_code == 200, response.text
    body = response.json()
    _check_against_schema(body, "auth-token.schema.json")
    assert body["user"] == {"displayName": "Friend Person", "role": "user"}
    assert [row.client for row in store.sessions] == ["android"]
    assert store.sessions[0].token_hash == hash_token(body["sessionToken"])
    assert body["expiresAt"] == store.sessions[0].expires_at.isoformat().replace("+00:00", "Z")
    assert "set-cookie" not in response.headers and response.headers["cache-control"] == "no-store"
    assert signin_count("ok") == ok + 1
    me = client.get("/api/auth/me", headers={"Authorization": "Bearer " + body["sessionToken"]})
    assert me.json() == {"user": {"displayName": "Friend Person", "role": "user"}}


@pytest.mark.parametrize("case, outcome", [
    ("not_invited", "not_invited"), ("bad_signature", "invalid_token"), ("wrong_audience", "invalid_token"),
    ("unverified", "unverified_email"), ("disabled", "disabled"),
])
def test_token_route_refusal_is_401_with_a_coarse_code(client, idp, store, on, case, outcome):
    claims = {}
    token = None
    if case == "bad_signature":
        token = FakeIdp(kid=idp.kid).mint()
    elif case == "wrong_audience":
        store.add_invite("friend@gmail.com")
        claims = {"aud": "someone-else"}
    elif case == "unverified":
        store.add_invite("friend@gmail.com")
        claims = {"email_verified": False}
    elif case == "disabled":
        user = store.add_user("friend@gmail.com", status="disabled")
        store.identities[("google", "1000000000000000001")] = user.id
    before = signin_count(outcome)
    response = client.post("/api/auth/token/google", json={"idToken": token or android_token(idp, **claims)})
    assert response.status_code == 401
    assert response.json() == (NOT_INVITED if case in ("not_invited", "disabled") else REFUSED)
    assert store.sessions == []
    assert signin_count(outcome) == before + 1


def test_integrity_error_during_sign_in_is_a_refusal_not_a_500(client, idp, store, on):
    store.add_invite("friend@gmail.com")
    store.fail_create_user = IntegrityError("INSERT", {}, Exception("uq_users_email"))
    before = signin_count("other")
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp)})
    assert response.status_code == 401 and response.json() == REFUSED
    assert store.db.rollbacks >= 1 and store.sessions == []
    assert signin_count("other") == before + 1


def test_database_failure_is_503_and_its_parameters_are_not_logged(client, idp, store, on, caplog):
    caplog.set_level(logging.DEBUG)
    store.add_invite("zq-db-mail@example.com")
    store.fail_create_user = OperationalError("INSERT INTO users", {"email": "zq-db-mail@example.com"}, Exception("down"))
    before = signin_count("other")
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, email="zq-db-mail@example.com")})
    assert response.status_code == 503 and response.json() == {"detail": "Service unavailable"}
    assert signin_count("other") == before + 1
    assert store.db.rollbacks >= 1
    assert "zq-db-mail" not in caplog.text


def test_token_route_rejects_a_missing_or_oversized_token_without_echoing_it(client):
    assert client.post("/api/auth/token/google", json={}).status_code == 422
    response = client.post("/api/auth/token/google", json={"idToken": "zq-echo-" + "x" * 9000})
    assert response.status_code == 422 and "zq-echo-" not in response.text


# --- the refusal reason in the log ------------------------------------------------------------------------------------------------

def _refusal_lines(caplog):
    return [record.getMessage() for record in caplog.records if record.getMessage().startswith("sign-in refused")]


def test_token_refusal_logs_its_fixed_reason_and_no_claim(client, monkeypatch, idp, store, on, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", "1-release.apps.googleusercontent.com")
    token = android_token(idp, azp="zq-private-azp", email="zq-private-mail@example.com")
    client.post("/api/auth/token/google", json={"idToken": token})
    assert _refusal_lines(caplog) == ["sign-in refused client=android outcome=invalid_token reason=unknown azp"]
    assert "zq-private" not in caplog.text and token not in caplog.text


def test_account_refusal_logs_its_outcome(client, monkeypatch, idp, store, on, caplog):
    caplog.set_level(logging.INFO)
    client.post("/api/auth/token/google", json={"idToken": android_token(idp)})
    web_sign_in(client, monkeypatch, idp)
    assert _refusal_lines(caplog) == ["sign-in refused client=android outcome=not_invited reason=not_invited",
                                      "sign-in refused client=web outcome=not_invited reason=not_invited"]


# --- GOOGLE_OAUTH_ANDROID_CLIENT_IDS shape ------------------------------------------------------------------------------------

GOOD_ID = "123456789012-abc123def.apps.googleusercontent.com"


@pytest.mark.parametrize("value, positions", [
    (None, []), ("", []), (" , ", []), (web_flow.GOOGLE_PLACEHOLDER, []),
    (GOOD_ID, []), (f" {GOOD_ID} , {GOOD_ID}", []),
    ("=" + GOOD_ID, [1]), (f'{GOOD_ID},"{GOOD_ID}"', [2]), (f"{GOOD_ID};{GOOD_ID}", [1]),
    ("abc.apps.googleusercontent.com", [1]), (f"{GOOD_ID},zq-nonsense", [2]),
])
def test_malformed_android_client_ids_are_reported_by_position(monkeypatch, value, positions):
    if value is None:
        monkeypatch.delenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", raising=False)
    else:
        monkeypatch.setenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", value)
    assert web_flow.malformed_android_client_ids() == positions


def test_a_malformed_client_id_warns_without_its_value_and_keeps_azp_checked(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", "=zq-typo")
    web_flow.warn_malformed_android_client_ids()
    assert "GOOGLE_OAUTH_ANDROID_CLIENT_IDS" in caplog.text and "zq-typo" not in caplog.text
    assert web_flow.android_client_ids() == frozenset({"=zq-typo"})   # never an empty list: that would skip the check


# --- Android server nonce and azp (auth A7a) ------------------------------------------------------------------------------------

def test_nonce_route_returns_no_store_nonce(client):
    from Backend.app.auth.android_nonce import nonce_valid
    response = client.get("/api/auth/nonce")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    _check_against_schema(body, "auth-nonce.schema.json")
    assert nonce_valid(body["nonce"], STATE_SECRET, time.time())
    assert client.get("/api/auth/nonce").json()["nonce"] != body["nonce"]


def test_nonce_route_without_a_state_secret_is_503(client, monkeypatch):
    monkeypatch.delenv("AUTH_STATE_SECRET")
    response = client.get("/api/auth/nonce")
    assert response.status_code == 503 and response.headers["cache-control"] == "no-store"


def test_token_route_refuses_missing_nonce(client, idp, store, on):
    store.add_invite("friend@gmail.com")
    before = signin_count("invalid_token")
    response = client.post("/api/auth/token/google", json={"idToken": idp.mint()})
    assert response.status_code == 401 and response.json() == REFUSED
    assert store.sessions == [] and signin_count("invalid_token") == before + 1


@pytest.mark.parametrize("nonce", ["not-a-nonce", "forged"])
def test_token_route_refuses_a_nonce_it_did_not_issue(client, idp, store, on, nonce):
    store.add_invite("friend@gmail.com")
    if nonce == "forged":
        nonce = issue_nonce("another-secret-" + "z" * 32, time.time())
    before = signin_count("invalid_token")
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, nonce=nonce)})
    assert response.status_code == 401 and response.json() == REFUSED
    assert store.sessions == [] and signin_count("invalid_token") == before + 1


def test_token_route_refuses_expired_nonce(client, idp, store, on):
    store.add_invite("friend@gmail.com")
    before = signin_count("invalid_token")
    stale = issue_nonce(STATE_SECRET, time.time() - 601)
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, nonce=stale)})
    assert response.status_code == 401 and response.json() == REFUSED
    assert store.sessions == [] and signin_count("invalid_token") == before + 1


def test_token_route_accepts_valid_nonce(client, idp, store, on):
    store.add_invite("friend@gmail.com")
    ok = signin_count("ok")
    nonce = client.get("/api/auth/nonce").json()["nonce"]
    response = client.post("/api/auth/token/google", json={"idToken": idp.mint(nonce=nonce)})
    assert response.status_code == 200, response.text
    assert [row.client for row in store.sessions] == ["android"] and signin_count("ok") == ok + 1


def test_token_route_refuses_unknown_azp_when_list_set(client, monkeypatch, idp, store, on):
    store.add_invite("friend@gmail.com")
    monkeypatch.setenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", " debug-android.apps.example , release-android.apps.example ")
    before = signin_count("invalid_token")
    for azp in ("someone-else.apps.example", None):
        response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, azp=azp)})
        assert response.status_code == 401 and response.json() == REFUSED
    assert store.sessions == [] and signin_count("invalid_token") == before + 2
    response = client.post("/api/auth/token/google",
                           json={"idToken": android_token(idp, azp="release-android.apps.example")})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("value", [None, "", " , "])
def test_token_route_ignores_azp_when_list_empty(client, monkeypatch, idp, store, value):
    store.add_invite("friend@gmail.com")
    if value is None:
        monkeypatch.delenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", raising=False)
    else:
        monkeypatch.setenv("GOOGLE_OAUTH_ANDROID_CLIENT_IDS", value)
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, azp="anything.apps.example")})
    assert response.status_code == 200, response.text


def test_nonce_route_is_rate_limited(client, on):
    scoped, limited = rate_limited_count("auth"), signin_count("rate_limited")
    for _ in range(10):
        assert client.get("/api/auth/nonce").status_code == 200
    response = client.get("/api/auth/nonce")
    assert response.status_code == 429 and response.headers["retry-after"] == "60"
    assert rate_limited_count("auth") == scoped + 1
    assert signin_count("rate_limited") == limited      # a nonce is not a sign-in attempt
    # the sign-in routes share the bucket
    assert client.post("/api/auth/token/google", json={"idToken": "not-a-jwt"}).status_code == 429


def test_nonce_is_not_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    nonce = client.get("/api/auth/nonce").json()["nonce"]
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    assert nonce not in logs


# --- logout and me --------------------------------------------------------------------------------------------------------------

def _bearer_session(client, idp, store, role="user", sub="sub-x", email="friend@gmail.com", name="Friend Person"):
    store.add_invite(email, role=role)
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, sub=sub, email=email, name=name)})
    assert response.status_code == 200, response.text
    return response.json()["sessionToken"]


def test_logout_revokes_a_bearer_session(client, idp, store):
    token = _bearer_session(client, idp, store)
    headers = {"Authorization": "Bearer " + token}
    response = client.post("/api/auth/logout", headers=headers)
    assert response.status_code == 204
    assert store.sessions[0].revoked_at is not None
    assert client.get("/api/auth/me", headers=headers).json() == {"user": None}


def test_logout_revokes_the_cookie_session_and_clears_the_cookie(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    web_sign_in(client, monkeypatch, idp)
    assert client.get("/api/auth/me").json()["user"] is not None
    response = client.post("/api/auth/logout", headers={"Origin": OWN_ORIGIN})
    assert response.status_code == 204
    cleared = set_cookies(response)[SESSION_COOKIE].lower()
    assert "max-age=0" in cleared and "path=/" in cleared and "secure" in cleared
    assert store.sessions[0].revoked_at is not None
    assert client.get("/api/auth/me").json() == {"user": None}


def test_logout_without_a_session_is_204(client):
    response = client.post("/api/auth/logout")
    assert response.status_code == 204 and SESSION_COOKIE in set_cookies(response)


@pytest.mark.parametrize("role", ["user", "contributor", "admin"])
def test_me_for_each_role_never_carries_the_email(client, idp, store, role):
    token = _bearer_session(client, idp, store, role=role, sub="sub-" + role, email=f"{role}@gmail.com",
                            name=f"{role.title()} Person")
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer " + token})
    assert response.status_code == 200
    assert response.json() == {"user": {"displayName": f"{role.title()} Person", "role": role}}
    _check_against_schema(response.json(), "auth-me.schema.json")
    assert "@" not in response.text and response.headers["cache-control"] == "no-store"


def test_me_anonymous_is_null(client):
    response = client.get("/api/auth/me")
    assert response.status_code == 200 and response.json() == {"user": None}
    _check_against_schema(response.json(), "auth-me.schema.json")


def test_me_on_dev_is_the_dev_admin(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    assert TestClient(app).get("/api/auth/me").json() == {"user": {"displayName": "dev", "role": "admin"}}


# --- rate limit, policy, privacy ------------------------------------------------------------------------------------------------

def test_auth_rate_limit_answers_429_on_the_eleventh_call(client, idp, store, on):
    from config.settings import settings
    assert settings.get("abuse.auth_per_min") == 10
    limited, scoped = signin_count("rate_limited"), rate_limited_count("auth")
    for _ in range(10):
        assert client.post("/api/auth/token/google", json={"idToken": "not-a-jwt"}).status_code == 401
    response = client.post("/api/auth/token/google", json={"idToken": "not-a-jwt"})
    assert response.status_code == 429 and response.headers["retry-after"] == "60"
    assert signin_count("rate_limited") == limited + 1
    assert rate_limited_count("auth") == scoped + 1
    # the web routes share the bucket
    assert client.get("/api/auth/login/google").status_code == 429
    assert client.get("/api/auth/callback/google").status_code == 429
    # me and logout are not limited
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204


def test_signin_outcomes_are_bounded():
    assert metrics.SIGNIN_OUTCOMES == {"ok", "not_invited", "disabled", "invalid_token", "unverified_email", "rate_limited",
                                       "other"}
    assert "auth" in metrics.RATE_LIMITED_SCOPES


def test_unknown_outcome_is_counted_as_other(on):
    before = signin_count("other")
    metrics.record_signin("friend@gmail.com")
    assert signin_count("other") == before + 1


def test_auth_routes_are_anon_in_the_policy():
    for key in AUTH_ROUTES:
        assert ROUTE_POLICY[key] == ANON, key
    served = {(method, route.path) for route in auth_api.router.routes for method in route.methods}
    assert {(m, "/api" + p) for m, p in served} == AUTH_ROUTES


def test_signin_logs_and_metrics_carry_no_identity(client, monkeypatch, idp, store, on, caplog):
    from prometheus_client import REGISTRY, generate_latest

    email, name, sub = "zq-private-mail@example.com", "Zq Private Name", "zq-private-subject"
    code = "zq-private-code"
    caplog.set_level(logging.DEBUG)
    store.add_invite(email)
    response, flow, _seen = web_sign_in(client, monkeypatch, idp, code=code, email=email, name=name, sub=sub)
    assert response.headers["location"] == "/memes/abc"
    session_token = set_cookies(response)[SESSION_COOKIE].split(";", 1)[0].split("=", 1)[1]
    # a refusal and an Android exchange with the same identity
    client.cookies.clear()
    web_sign_in(client, monkeypatch, idp, code=code, email="zq-other@example.com", name=name, sub="zq-other-sub")
    id_token = android_token(idp, email=email, name=name, sub=sub)
    android = client.post("/api/auth/token/google", json={"idToken": id_token}).json()["sessionToken"]
    client.post("/api/auth/logout", headers={"Authorization": "Bearer " + android})

    # the test client's own request lines (httpx) print the URL it sent; the server's records are what matters
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    exposition = generate_latest(REGISTRY).decode()
    assert "auth_signin_total" in exposition
    for secret in (email, "zq-other@example.com", name, sub, code, flow.state, flow.nonce, flow.verifier, session_token,
                   android, id_token, STATE_SECRET, CLIENT_SECRET):
        assert secret not in logs, secret
        assert secret not in exposition, secret


# --- hardening carried from the Task 5 review -----------------------------------------------------------------------------------

class _TruncatedResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _limit=-1):
        import http.client
        raise http.client.IncompleteRead(b"partial")


def test_http_client_errors_in_the_code_exchange_are_exchange_unavailable(monkeypatch, idp):
    import asyncio
    import http.client

    monkeypatch.setattr(web_flow.urllib.request, "urlopen", lambda request, timeout: _TruncatedResponse())
    with pytest.raises(web_flow.ExchangeUnavailable):
        asyncio.run(web_flow.exchange_code("c", "v", "r"))

    def bad_status(request, timeout):
        raise http.client.BadStatusLine("garbage")

    monkeypatch.setattr(web_flow.urllib.request, "urlopen", bad_status)
    with pytest.raises(web_flow.ExchangeUnavailable):
        asyncio.run(web_flow.exchange_code("c", "v", "r"))


def test_incomplete_read_at_the_callback_is_a_refusal_counted_as_other(client, monkeypatch, idp, store, on):
    _response, flow, _value = start_login(client)
    monkeypatch.setattr(web_flow.urllib.request, "urlopen", lambda request, timeout: _TruncatedResponse())
    other = signin_count("other")
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": flow.state})
    assert response.status_code == 302 and response.headers["location"] == REFUSED_REDIRECT
    assert signin_count("other") == other + 1


def test_web_sign_in_revokes_the_session_cookie_the_browser_already_carried(client, monkeypatch, idp, store):
    store.add_invite("first@gmail.com")
    store.add_invite("second@gmail.com")
    web_sign_in(client, monkeypatch, idp, email="first@gmail.com", sub="sub-first")
    assert client.get("/api/auth/me").json()["user"] is not None
    web_sign_in(client, monkeypatch, idp, email="second@gmail.com", sub="sub-second", name="Second Person")
    assert [row.revoked_at is None for row in store.sessions] == [False, True]
    assert client.get("/api/auth/me").json()["user"]["displayName"] == "Second Person"


def test_token_route_revokes_the_bearer_session_the_request_carried(client, idp, store):
    old = _bearer_session(client, idp, store, sub="sub-a", email="a@gmail.com")
    store.add_invite("b@gmail.com")
    response = client.post("/api/auth/token/google", json={"idToken": android_token(idp, sub="sub-b", email="b@gmail.com")},
                           headers={"Authorization": "Bearer " + old})
    assert response.status_code == 200
    assert [row.revoked_at is None for row in store.sessions] == [False, True]
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer " + old}).json() == {"user": None}


def test_refused_sign_in_keeps_the_carried_session(client, monkeypatch, idp, store):
    store.add_invite("first@gmail.com")
    web_sign_in(client, monkeypatch, idp, email="first@gmail.com", sub="sub-first")
    response, _flow, _seen = web_sign_in(client, monkeypatch, idp, email="stranger@gmail.com", sub="sub-stranger")
    assert response.headers["location"] == REFUSAL
    assert store.sessions[0].revoked_at is None


def test_logout_with_bearer_and_cookie_revokes_both(client, monkeypatch, idp, store):
    store.add_invite("web@gmail.com")
    web_sign_in(client, monkeypatch, idp, email="web@gmail.com", sub="sub-web")
    cookie = client.cookies.get(SESSION_COOKIE)
    client.cookies.clear()
    bearer = _bearer_session(client, idp, store, sub="sub-app", email="app@gmail.com")
    assert [row.revoked_at is None for row in store.sessions] == [True, True]
    response = client.post("/api/auth/logout", headers={"Authorization": "Bearer " + bearer, "Origin": OWN_ORIGIN,
                                                        "Cookie": f"{SESSION_COOKIE}={cookie}"})
    assert response.status_code == 204
    assert [row.revoked_at is None for row in store.sessions] == [False, False]


def test_logout_on_dev_touches_no_session(monkeypatch, store):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    app.dependency_overrides[get_async_db] = lambda: store.db
    response = TestClient(app).post("/api/auth/logout", headers={"Authorization": "Bearer whatever"})
    assert response.status_code == 204 and store.db.commits == 0


@pytest.mark.parametrize("key", ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"])
def test_staging_placeholder_login_is_the_clean_refusal_not_a_google_error(client, monkeypatch, store, on, key):
    """`not-configured` (staging init) counts as unset: no redirect to Google with client_id=not-configured."""
    monkeypatch.setenv(key, web_flow.GOOGLE_PLACEHOLDER)
    other = signin_count("other")
    response = client.get("/api/auth/login/google")
    assert response.status_code == 302 and response.headers["location"] == REFUSED_REDIRECT   # never to accounts.google.com
    assert "max-age=0" in set_cookies(response)[web_flow.FLOW_COOKIE].lower()   # only cleared, never set
    assert signin_count("other") == other + 1


def test_staging_placeholder_secret_also_refuses_at_the_code_exchange(monkeypatch, idp):
    import asyncio
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", web_flow.GOOGLE_PLACEHOLDER)
    monkeypatch.setattr(web_flow.urllib.request, "urlopen", lambda *a, **k: pytest.fail("Google must not be called"))
    with pytest.raises(web_flow.FlowNotConfigured):
        asyncio.run(web_flow.exchange_code("c", "v", "r"))


def test_staging_placeholder_client_id_token_route_is_401(client, monkeypatch, idp, store, on):
    store.add_invite("friend@gmail.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", web_flow.GOOGLE_PLACEHOLDER)
    other = signin_count("other")
    response = client.post("/api/auth/token/google", json={"idToken": idp.mint(aud=web_flow.GOOGLE_PLACEHOLDER)})
    assert response.status_code == 401 and response.json() == REFUSED
    assert store.sessions == [] and signin_count("other") == other + 1


def test_placeholder_matches_what_staging_init_writes():
    from tools import staging_steps
    assert web_flow.GOOGLE_PLACEHOLDER == staging_steps.GOOGLE_PLACEHOLDER


def test_placeholder_is_unset_for_client_id():
    import os
    old = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
    try:
        os.environ["GOOGLE_OAUTH_CLIENT_ID"] = " not-configured "
        assert web_flow.client_id() == ""
    finally:
        if old is None:
            os.environ.pop("GOOGLE_OAUTH_CLIENT_ID", None)
        else:
            os.environ["GOOGLE_OAUTH_CLIENT_ID"] = old


def test_callback_reapplies_safe_next_to_the_flow_state(client, monkeypatch, idp, store):
    store.add_invite("friend@gmail.com")
    flow = web_flow.new_flow("/memes/abc")
    cookie = web_flow.pack_state(flow.state, flow.nonce, flow.verifier, "//evil.example", now=flow.issued_at)
    client.cookies.set(web_flow.FLOW_COOKIE, cookie)
    patch_exchange(monkeypatch, idp, _nonce=flow.nonce)
    response = client.get("/api/auth/callback/google", params={"code": "c", "state": flow.state})
    assert response.status_code == 302 and response.headers["location"] == "/"
