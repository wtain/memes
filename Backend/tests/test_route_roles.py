"""Minimum-role route policy (auth A1, Task 2): the role matrix through the full prod app, and the dev behaviour.

The matrix runs the real application with APP_STAGE=prod in a child process (prod_app_probe.py with PROBE_ROLES=1): for
each caller role the probe patches `stage_policy.caller_resolver` and calls every (method, path) of ROUTE_POLICY with a
database session that always fails, so a request the gate lets through ends in the handler (500, 422, 503, ...) and
never in the gate's 401 or 404. No database, no network.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import config.stage
from Backend.app import stage_policy
from Backend.app.auth.roles import ANONYMOUS_CALLER, DEV_CALLER, Caller, Role
from Backend.app.stage_policy import (
    ADMIN, ANON, ANONYMOUS_ACCESS_MODES, CONTRIBUTOR, DEV_ONLY, GUEST, MIN_ROLE, ROUTE_POLICY, USER, clear_policy_cache,
    current_caller, effective_verdict, make_router,
)

from .test_prod_stage import _probe, _run

NOT_FOUND = {"detail": "Not Found"}
NOT_AUTHENTICATED = {"detail": "Not authenticated"}
ROLES = ("anonymous", "user", "contributor", "admin")
ROLE_OF = {"anonymous": Role.ANONYMOUS, "user": Role.USER, "contributor": Role.CONTRIBUTOR, "admin": Role.ADMIN}

# Global Constraints: the ANON routes in closed mode (ruling R3: Task 5 added the five auth routes)
CLOSED_MODE_ANON = {
    ("GET", "/health"), ("GET", "/api/diagnostics/health"), ("GET", "/api/diagnostics/capabilities"),
    ("GET", "/api/share/{image_id}"), ("GET", "/api/images/{image_id}"),
    ("GET", "/api/auth/login/google"), ("GET", "/api/auth/callback/google"), ("POST", "/api/auth/token/google"),
    ("POST", "/api/auth/logout"), ("GET", "/api/auth/me"), ("GET", "/api/auth/nonce"),   # the nonce: auth A7a
}


@pytest.fixture(scope="module")
def closed(tmp_path_factory):
    # the mode is set explicitly: the shipped prod overlays say guest
    return _probe("general", tmp_path_factory.mktemp("roles-closed"),
                  {"PROBE_ROLES": "1", "AUTH__ANONYMOUS_ACCESS": "closed"})


@pytest.fixture(scope="module")
def guest(tmp_path_factory):
    return _probe("general", tmp_path_factory.mktemp("roles-guest"),
                  {"PROBE_ROLES": "1", "AUTH__ANONYMOUS_ACCESS": "guest"})


def _assert_matrix(out, expected_verdict):
    matrix, verdicts = out["roles"]["matrix"], out["roles"]["verdicts"]
    assert set(verdicts) == {f"{m} {p}" for m, p in ROUTE_POLICY}
    for (method, path), base in ROUTE_POLICY.items():
        key = f"{method} {path}"
        verdict = expected_verdict(base)
        assert verdicts[key] == verdict, key
        for role in ROLES:
            result = matrix[role][key]
            if verdict == DEV_ONLY:
                assert result["status"] == 404 and result["body"] == NOT_FOUND and result["allow"] is None, (role, key)
            elif ROLE_OF[role] >= MIN_ROLE[verdict]:
                # served: the handler answered, not the gate (a handler's own 404 carries its own detail)
                assert result["status"] != 401 and result["body"] not in (NOT_FOUND, NOT_AUTHENTICATED),                     (role, key, result)
            elif role == "anonymous":
                assert result["status"] == 401 and result["body"] == NOT_AUTHENTICATED, (role, key, result)
            else:
                assert result["status"] == 404 and result["body"] == NOT_FOUND, (role, key, result)


def test_role_matrix_in_closed_mode(closed):
    _assert_matrix(closed, lambda verdict: USER if verdict == GUEST else verdict)
    # the matrix is not vacuous: anonymous callers are refused somewhere and served somewhere
    statuses = {r["status"] for r in closed["roles"]["matrix"]["anonymous"].values()}
    assert 401 in statuses and statuses - {401, 404}


def test_guest_mode_opens_the_guest_routes_and_nothing_else(guest, closed):
    _assert_matrix(guest, lambda verdict: ANON if verdict == GUEST else verdict)
    before, after = closed["roles"]["matrix"], guest["roles"]["matrix"]
    opened = {key for key, result in before["anonymous"].items()
              if result["status"] == 401 and after["anonymous"][key]["status"] != 401}
    assert opened == {f"{m} {p}" for (m, p), verdict in ROUTE_POLICY.items() if verdict == GUEST}
    # reading the save count is open, saving is not; nor is any other write or a contributor's route
    for key in ("POST /api/images/meme/{image_id}/saves", "POST /api/bug-reports", "POST /api/history/{search_id}/not-found",
                "POST /api/meme-from-text/search", "POST /api/contributions/uploads"):
        assert after["anonymous"][key]["status"] == 401, key
    # a signed-in caller sees no difference
    for role in ("user", "contributor", "admin"):
        assert {k: r["status"] for k, r in after[role].items()} == {k: r["status"] for k, r in before[role].items()}, role


def test_guest_mode_wrong_methods_answer_as_in_closed_mode(guest, closed):
    assert guest["extra_calls"]["anonymous_wrong_method_user_path"] == {
        **closed["extra_calls"]["anonymous_wrong_method_user_path"]}
    assert guest["extra_calls"]["anonymous_wrong_method_user_path"]["status"] == 401
    for name in ("dev_only_calls", "dev_only_any_method_calls"):
        assert guest[name] == closed[name], name


def test_guest_mode_capabilities_answer(guest, closed):
    for out, served in ((guest, True), (closed, False)):
        assert out["capabilities"]["status"] == 200
        body = out["capabilities"]["body"]
        assert body["auth"]["anonymousAccess"] == "closed" and body["auth"]["guestAccess"] is served
        assert body["features"]["concepts"] is served


@pytest.mark.parametrize("mode", ["browse", "open"])
def test_an_unknown_mode_stops_the_prod_start(tmp_path, mode):
    result = _run("general", tmp_path, {"AUTH__ANONYMOUS_ACCESS": mode})
    assert result.returncode != 0
    assert "auth.anonymous_access must be one of closed, guest" in result.stderr


def test_policy_has_no_reader_verdict():
    assert not hasattr(stage_policy, "READER") and not hasattr(stage_policy, "READER_PATHS")
    assert set(ROUTE_POLICY.values()) <= {ANON, GUEST, USER, CONTRIBUTOR, ADMIN, DEV_ONLY}
    assert MIN_ROLE == {ANON: Role.ANONYMOUS, USER: Role.USER, CONTRIBUTOR: Role.CONTRIBUTOR, ADMIN: Role.ADMIN}


def test_closed_mode_anon_list_is_exact():
    assert {key for key, verdict in ROUTE_POLICY.items() if verdict == ANON} == CLOSED_MODE_ANON


def test_effective_verdict_modes(monkeypatch):
    assert ANONYMOUS_ACCESS_MODES == ("closed", "guest")
    assert effective_verdict(GUEST) == USER                     # settings.yaml default: closed
    assert effective_verdict(GUEST, mode="closed") == USER
    assert effective_verdict(GUEST, mode="guest") == ANON
    for verdict in (ANON, USER, CONTRIBUTOR, ADMIN, DEV_ONLY):
        for mode in ANONYMOUS_ACCESS_MODES:
            assert effective_verdict(verdict, mode=mode) == verdict
    for mode in ("browse", "open"):
        with pytest.raises(RuntimeError, match="anonymous_access"):
            effective_verdict(USER, mode=mode)


def test_roles_and_callers():
    assert Role.ANONYMOUS < Role.USER < Role.CONTRIBUTOR < Role.ADMIN
    assert ANONYMOUS_CALLER == Caller(user_id=None, role=Role.ANONYMOUS, display_name=None)
    assert ANONYMOUS_CALLER.via == "none" and ANONYMOUS_CALLER.session_id is None
    assert DEV_CALLER == Caller(user_id=None, role=Role.ADMIN, display_name="dev", via="dev")


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _fresh_policy_cache():
    clear_policy_cache()
    yield
    clear_policy_cache()


def _caller(role: str) -> Caller:
    if role == "anonymous":
        return ANONYMOUS_CALLER
    return Caller(user_id=uuid.uuid4(), role=ROLE_OF[role], display_name="someone", session_id=uuid.uuid4(),
                  via="cookie")


def _as(monkeypatch, caller: Caller):
    async def resolver(_request):
        return caller

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)


def _mini_app(monkeypatch, stage: str):
    monkeypatch.setattr(config.stage, "STAGE", stage)
    for path, verdict in (("/anon", ANON), ("/user", USER), ("/contributor", CONTRIBUTOR), ("/admin", ADMIN),
                          ("/dev", DEV_ONLY)):
        monkeypatch.setitem(ROUTE_POLICY, ("GET", "/api/roles-test" + path), verdict)
    clear_policy_cache()
    router = make_router(prefix="/roles-test")

    def who(caller: Caller = Depends(current_caller)):
        return {"role": caller.role.name, "via": caller.via, "display_name": caller.display_name}

    for path in ("/anon", "/user", "/contributor", "/admin", "/dev"):
        router.get(path)(who)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return app


def test_dev_serves_everything_as_admin(monkeypatch):
    async def must_not_run(_request):
        raise AssertionError("the resolver runs on prod only")

    monkeypatch.setattr(stage_policy, "caller_resolver", must_not_run)
    client = TestClient(_mini_app(monkeypatch, "dev"))
    for path in ("/anon", "/user", "/contributor", "/admin", "/dev"):
        response = client.get("/api/roles-test" + path)
        assert response.status_code == 200, path
        assert response.json() == {"role": "ADMIN", "via": "dev", "display_name": "dev"}, path


@pytest.mark.parametrize("role", ROLES)
def test_prod_gate_per_role_in_process(monkeypatch, role):
    """CONTRIBUTOR and ADMIN have no production route yet, so their rows of the matrix are checked on a mini app."""
    caller = _caller(role)
    _as(monkeypatch, caller)
    client = TestClient(_mini_app(monkeypatch, "prod"))
    for path, verdict in (("/anon", ANON), ("/user", USER), ("/contributor", CONTRIBUTOR), ("/admin", ADMIN),
                          ("/dev", DEV_ONLY)):
        response = client.get("/api/roles-test" + path)
        if verdict == DEV_ONLY:
            assert response.status_code == 404 and response.json() == NOT_FOUND, path
        elif caller.role >= MIN_ROLE[verdict]:
            assert response.status_code == 200, path
            assert response.json() == {"role": caller.role.name, "via": caller.via,
                                       "display_name": caller.display_name}, path
        elif caller.role == Role.ANONYMOUS:
            assert response.status_code == 401 and response.json() == NOT_AUTHENTICATED, path
        else:
            assert response.status_code == 404 and response.json() == NOT_FOUND, path


@pytest.mark.parametrize("role, path, status, allow", [
    ("user", "/admin", 404, None),                 # a wrong method does not reveal an ADMIN path to a lower role
    ("contributor", "/admin", 404, None),
    ("user", "/contributor", 404, None),
    ("admin", "/admin", 405, "GET"),               # enough role: the router's own 405 + Allow
    ("anonymous", "/user", 401, None),             # anonymous below the path's role: the gate's 401
    ("anonymous", "/admin", 401, None),
    ("user", "/user", 405, "GET"),
    ("anonymous", "/anon", 405, "GET"),            # ANON paths keep the router's answer
    ("admin", "/dev", 404, None),                  # DEV_ONLY paths: 404 for every method
])
def test_wrong_method_answers_like_the_gate_below_the_paths_role(monkeypatch, role, path, status, allow):
    _as(monkeypatch, _caller(role))
    client = TestClient(_mini_app(monkeypatch, "prod"))
    response = client.post("/api/roles-test" + path)
    assert response.status_code == status, response.text
    assert response.headers.get("allow") == allow
    if status == 404:
        assert response.json() == NOT_FOUND
    elif status == 401:
        assert response.json() == NOT_AUTHENTICATED


def test_verdicts_are_computed_once_not_per_request(monkeypatch):
    _as(monkeypatch, _caller("admin"))
    client = TestClient(_mini_app(monkeypatch, "prod"))
    assert client.get("/api/roles-test/user").status_code == 200       # warms the memo
    assert client.post("/api/roles-test/user").status_code == 405
    calls = []
    real = stage_policy.effective_verdict
    monkeypatch.setattr(stage_policy, "effective_verdict", lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(3):
        assert client.get("/api/roles-test/user").status_code == 200
        assert client.post("/api/roles-test/user").status_code == 405
    assert calls == []


def test_anonymous_access_is_a_known_mode_in_every_overlay(monkeypatch):
    """A typo in any overlay shows on dev: the merged value per environment, and every file that sets the key."""
    from config.settings import _build

    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.delenv("AUTH__ANONYMOUS_ACCESS", raising=False)
    for env in ("metal", "general", "it"):
        assert _build(env).get("auth.anonymous_access") in ANONYMOUS_ACCESS_MODES, env
    files = sorted((REPO_ROOT / "environments").glob("settings*.yaml"))
    assert len(files) >= 4
    for file in files:
        data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
        auth = data.get("auth") or {}
        if "anonymous_access" in auth:
            assert auth["anonymous_access"] in ANONYMOUS_ACCESS_MODES, file.name
