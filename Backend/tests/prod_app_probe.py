"""Runs the real application with APP_STAGE=prod in a child process and prints what it observed as JSON.

`APP_STAGE` is read once at import time (config/stage.py) and the route gate is built when the routers are
imported, so prod behaviour cannot be tested by flipping a flag inside the pytest process. test_prod_stage.py starts
this script with a prepared environment (dummy DATABASE_URL, a temporary BASE_PATH, APP_ENV, APP_STAGE=prod) and
asserts on its output. No database, no network: sessions are fakes.

Usage: python Backend/tests/prod_app_probe.py   (from the repo root; environment prepared by the caller)
"""
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import Backend.app.main as main  # noqa: E402
from Backend.app import stage_policy  # noqa: E402
from Backend.app.auth.roles import ANONYMOUS_CALLER, Caller, Role  # noqa: E402
from Backend.app.stage_policy import DEV_ONLY, ROUTE_POLICY  # noqa: E402
from Storage.db import get_async_db  # noqa: E402

app = main.app
out: dict = {"stage_env": {"APP_STAGE": os.environ.get("APP_STAGE"), "APP_ENV": os.environ.get("APP_ENV")}}


def mounted_routes():
    rows = []
    for route in app.routes:
        if hasattr(route, "methods") and route.methods:
            rows += [[m, route.path] for m in sorted(route.methods)]
        else:
            prefix = route.include_context.prefix
            for inner in route.original_router.routes:
                rows += [[m, prefix + inner.path] for m in sorted(inner.methods)]
    return sorted(rows)


out["mounted_routes"] = mounted_routes()
out["dev_only_modules_imported"] = sorted(
    name for name in sys.modules
    if re.fullmatch(r"Backend\.app\.api\.(admin|admin_contributions|admin_discovery|admin_profiles|ingestion|recut|comics|look_concepts|meme_profiles"
                    r"|trends|uploads|meme_text_ratings)", name)
)
out["docs_urls"] = [app.docs_url, app.redoc_url, app.openapi_url]
out["redirect_slashes"] = app.router.redirect_slashes


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class FakeSession:
    def __init__(self, marker=None, fail=False):
        self.marker, self.fail = marker, fail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _statement):
        if self.fail:
            raise RuntimeError("password authentication failed for user 'secret_user' at 10.1.2.3")
        return _Result(self.marker)


def fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


client = TestClient(app, raise_server_exceptions=False)


def call(method: str, path: str, **kwargs):
    response = client.request(method, path, **kwargs)
    try:
        body = response.json()
    except ValueError:
        body = response.text
    return {"status": response.status_code, "body": body, "allow": response.headers.get("allow"),
            "acao": response.headers.get("access-control-allow-origin"),
            "acac": response.headers.get("access-control-allow-credentials")}


def signed_in(role: Role) -> Caller:
    return Caller(user_id=uuid.uuid4(), role=role, display_name="probe", session_id=uuid.uuid4(), via="cookie")


def as_caller(caller: Caller):
    """Patch the resolver hook of the route gate so every request is made by `caller`."""
    async def resolver(_request):
        return caller

    return patch.object(stage_policy, "caller_resolver", resolver)


# every dev_only (method, path) answers 404 {"detail": "Not Found"}; the served routes are not probed here
out["dev_only_calls"] = {
    f"{method} {path}": call(method, fill(path))
    for (method, path), verdict in sorted(ROUTE_POLICY.items()) if verdict == DEV_ONLY
}
# every method on a path that has only dev_only verdicts answers 404 too, including the methods the path never had (no 405 + Allow)
_dev_paths = sorted({path for (_m, path), v in ROUTE_POLICY.items() if v == DEV_ONLY and path not in stage_policy.SERVED_PATHS})
out["dev_only_any_method_calls"] = {
    f"{method} {path}": call(method, fill(path))
    for path in _dev_paths for method in ("GET", "POST", "PUT", "PATCH", "DELETE")
}

extra = {}
for name, (method, path) in {
    "docs": ("GET", "/docs"), "redoc": ("GET", "/redoc"), "openapi": ("GET", "/openapi.json"),
    "slash_literal": ("GET", "/api/images/flagged/"), "slash_reader": ("GET", "/api/images/trending/"),
    "encoded_literal": ("GET", "/api/images/%66lagged"), "upper": ("GET", "/API/images/flagged"),
    "double_slash": ("GET", "//api/images/flagged"), "encoded_slash": ("GET", "/api%2Fimages%2Fflagged"),
    "head_reader": ("HEAD", "/api/images/trending"), "options_plain": ("OPTIONS", "/api/images/trending"),
    "wrong_method_dev_only": ("DELETE", "/api/images/flagged"),
    "wrong_method_reader": ("DELETE", "/api/images/trending"),
    "unmounted_prefix": ("GET", "/api/admin/batches/runs"), "unmounted_post": ("POST", "/api/uploads"),
    "unmounted_comics_by_image": ("GET", "/api/comics/by-image/x"),
    "anonymous_on_user_route": ("GET", "/api/meme-from-text/taxonomy"),
}.items():
    extra[name] = call(method, path)
# a wrong method on a USER path: a signed-in user gets the router's 405 + Allow, an anonymous caller the gate's 401
with as_caller(signed_in(Role.USER)):
    for name, (method, path) in {"head_reader": ("HEAD", "/api/images/trending"),
                                 "options_plain": ("OPTIONS", "/api/images/trending"),
                                 "wrong_method_reader": ("DELETE", "/api/images/trending")}.items():
        extra[name] = call(method, path)
extra["anonymous_wrong_method_user_path"] = call("DELETE", "/api/images/trending")
out["extra_calls"] = extra

out["cors"] = {
    "allowed_origin": call("OPTIONS", "/api/images/trending", headers={
        "Origin": "https://memes.example", "Access-Control-Request-Method": "GET"}),
    "localhost": call("OPTIONS", "/api/images/trending", headers={
        "Origin": "http://localhost", "Access-Control-Request-Method": "GET"}),
    "localhost_5174": call("OPTIONS", "/api/images/trending", headers={
        "Origin": "http://localhost:5174", "Access-Control-Request-Method": "GET"}),
    "put_preflight": call("OPTIONS", "/api/images/meme/x/popularity", headers={
        "Origin": "https://memes.example", "Access-Control-Request-Method": "PUT"}),
    "simple_get": call("GET", "/api/images/flagged", headers={"Origin": "https://memes.example"}),
}

# /health: a fixed detail, never the exception text
app.dependency_overrides[get_async_db] = lambda: FakeSession(marker=1)
out["health_ok"] = call("GET", "/health")
app.dependency_overrides[get_async_db] = lambda: FakeSession(fail=True)
out["health_fail"] = call("GET", "/health")
app.dependency_overrides.clear()

out["capabilities"] = call("GET", "/api/diagnostics/capabilities")

# abuse bounds through the full prod app (P5a-T6): the refusals happen before any database access; the routes need a
# signed-in caller (USER verdicts), so a user makes these requests
with as_caller(signed_in(Role.USER)):
    out["abuse"] = {
        "oversize_q": call("GET", "/api/images", params={"q": "a" * 513}),
        "many_facets": call("GET", "/api/images", params={"facets": ",".join(f"topic:v{i}" for i in range(11))}),
        "long_facet": call("GET", "/api/images", params={"facets": "topic:" + "x" * 70}),
        "declared_body": call("POST", "/api/bug-reports", content=b"x" * (11 * 1024 * 1024 + 1),
                              headers={"Content-Type": "multipart/form-data; boundary=zz"}),
    }

# guest mode (#342, the shipped prod overlays): the real gate, limit setting and GET /api/concepts, one client, a frozen
# clock so that the bucket does not refill while the requests are made
from prometheus_client import REGISTRY  # noqa: E402

from Backend.app.services import abuse  # noqa: E402
from Backend.app.services.concept_service import ConceptService  # noqa: E402


def guest_reads_counted() -> float:
    return REGISTRY.get_sample_value("guest_requests_total", {"kind": "read"}) or 0.0


abuse.reset_limiters()
_counted = guest_reads_counted()
app.dependency_overrides[get_async_db] = lambda: FakeSession(marker=1)
with patch.object(abuse.limiter("guest_read"), "_clock", lambda: 1000.0), \
        patch.object(ConceptService, "get_all", AsyncMock(return_value=[])):
    _reads = [client.get("/api/concepts") for _ in range(91)]
app.dependency_overrides.clear()
abuse.reset_limiters()
out["guest_reads"] = {"statuses": [r.status_code for r in _reads], "retry_after": _reads[-1].headers.get("retry-after"),
                      "counted": guest_reads_counted() - _counted}

# role matrix (auth A1, test_route_roles.py): every (method, path) of the policy, once per caller role. The database
# session always fails, so a request the gate lets through ends in the handler and never in the gate's 401/404.
if os.environ.get("PROBE_ROLES"):
    _callers = {"anonymous": ANONYMOUS_CALLER, "user": signed_in(Role.USER),
                "contributor": signed_in(Role.CONTRIBUTOR), "admin": signed_in(Role.ADMIN)}
    app.dependency_overrides[get_async_db] = lambda: FakeSession(fail=True)
    _ID = str(uuid.uuid4())          # a well-formed id, so an id check in a handler does not answer 404 itself
    _matrix = {}
    for _name, _caller in _callers.items():
        with as_caller(_caller):
            # redirects are not followed: the sign-in routes answer 302 to Google or to the SPA, which this app does not serve
            _matrix[_name] = {f"{m} {p}": call(m, re.sub(r"\{[^}]+\}", _ID, p), follow_redirects=False)
                              for (m, p) in sorted(ROUTE_POLICY)}
    app.dependency_overrides.clear()
    out["roles"] = {
        "matrix": _matrix,
        "verdicts": {f"{m} {p}": stage_policy.effective_verdict(v) for (m, p), v in ROUTE_POLICY.items()},
    }


# image file containment through the full prod app: PROBE_NAMES maps an image id to the file name the (fake)
# database returns for it; an id that is not listed is returned as the file name itself (the id comes from the URL)
class FakeImageRepository:
    names = json.loads(os.environ.get("PROBE_NAMES", "{}"))

    def __init__(self, _db):
        pass

    async def get_filename(self, image_id):
        return self.names.get(image_id, image_id)


def file_call(path):
    response = client.get(path)
    return {"status": response.status_code, "body": response.text[:200]}


with patch("Backend.app.api.images.ImageRepository", FakeImageRepository):
    app.dependency_overrides[get_async_db] = lambda: FakeSession(marker=1)
    out["files_by_id"] = {image_id: file_call("/api/images/" + image_id) for image_id in FakeImageRepository.names}
    out["files_by_url"] = {
        raw: file_call("/api/images/" + raw)
        for raw in json.loads(os.environ.get("PROBE_URLS", "[]"))
    }
    app.dependency_overrides.clear()


# lifespan: no scheduler, and the environment marker decides whether the app starts
async def lifespan_probe(marker, environ_patch=None):
    calls = {"scheduler": 0, "bootstrap": []}

    async def fake_bootstrap(_factory, email, _now):
        calls["bootstrap"].append(email)
        return False

    async def fake_start():
        calls["scheduler"] += 1
        return []

    async def fake_stop(_tasks):
        return None

    with patch.object(main, "_configure_logging", lambda: None), \
            patch.object(main, "get_query_parser", lambda: None), \
            patch.object(main, "get_pipeline", lambda: None), \
            patch.object(main, "start_scheduler", fake_start), \
            patch.object(main, "stop_scheduler", fake_stop), \
            patch.object(main, "AsyncSessionLocal", lambda: FakeSession(marker=marker)), \
            patch.object(main, "bootstrap_at_startup", fake_bootstrap), \
            patch.dict(os.environ, {k: v for k, v in (environ_patch or {}).items() if v is not None}):
        for name, value in (environ_patch or {}).items():
            if value is None:
                os.environ.pop(name, None)     # patch.dict restores it on exit
        try:
            async with main.lifespan(app):
                return {"started": True, "scheduler_calls": calls["scheduler"], "bootstrap": calls["bootstrap"]}
        except RuntimeError as error:
            return {"started": False, "error": str(error), "scheduler_calls": calls["scheduler"],
                    "bootstrap": calls["bootstrap"]}


app_env = os.environ["APP_ENV"]
out["lifespan_match"] = asyncio.run(lifespan_probe(app_env))
out["lifespan_wrong_marker"] = asyncio.run(lifespan_probe("metal" if app_env != "metal" else "it"))
out["lifespan_no_marker"] = asyncio.run(lifespan_probe(None))
out["lifespan_bootstrap_email"] = asyncio.run(lifespan_probe(app_env, {"AUTH_BOOTSTRAP_ADMIN_EMAIL": "owner@example.invalid"}))
out["lifespan_no_client_id"] = asyncio.run(lifespan_probe(app_env, {"GOOGLE_OAUTH_CLIENT_ID": None}))
out["lifespan_short_state_secret"] = asyncio.run(lifespan_probe(app_env, {"AUTH_STATE_SECRET": "short"}))

from Backend.app.services.query_parser import get_query_parser  # noqa: E402
from config.settings import settings  # noqa: E402

out["parser"] = get_query_parser() is None
out["settings"] = {
    "stage": settings.get("stage"),
    "scheduler_enabled": settings.get("scheduler.enabled"),
    "parse_model": settings.get("parse.model"),
    "cors_origins": list(settings.get("cors.origins") or []),
    "cors_allow_credentials": settings.get("cors.allow_credentials"),
}

print("PROBE_JSON=" + json.dumps(out, default=str))
