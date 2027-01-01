"""Route policy of the backend (P5a-T1): completeness guard, and proof that dev behaviour is unchanged.

Everything here runs with APP_STAGE unset (dev). Prod behaviour is tested in test_prod_stage.py.
"""
import importlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import Backend.app.main as main
import config.stage
from Backend.app import stage_policy
from Backend.app.stage_policy import (
    ADMIN, ANON, API_PREFIX, CONTRIBUTOR, DEV_ONLY, DEV_ONLY_ROUTER_MODULES, GUEST, ROUTE_POLICY, USER, StageRoute, make_router,
)

ROUTER_MODULES = [
    "admin", "admin_contributions", "admin_discovery", "admin_profiles", "auth", "bug_reports", "comics", "concepts", "contributions", "diagnostics", "history", "look_concepts",
    "hidden_images", "images", "ingestion", "meme_from_text", "meme_profiles", "meme_text_ratings", "people", "recommendations", "recut", "share",
    "telemetry",
    "trends", "uploads",
]
SNAPSHOT = Path(__file__).parent / "data" / "dev_route_snapshot.json"
ADDED_BY_P5A = {   # the second one by observability O4a, the third by the shareable meme page, then ingestion bulks, then auth A1, then people A2, then contributions A4, then the A5 review
    ("GET", "/api/diagnostics/capabilities"), ("POST", "/api/telemetry/pageview"), ("GET", "/api/share/{image_id}"),
    ("GET", "/api/ingestion/bulks"), ("POST", "/api/ingestion/bulks"),
    ("GET", "/api/ingestion/bulks/{bulk_id}"), ("POST", "/api/ingestion/bulks/{bulk_id}/merge"),
    ("GET", "/api/auth/login/google"), ("GET", "/api/auth/callback/google"), ("POST", "/api/auth/token/google"),
    ("POST", "/api/auth/logout"), ("GET", "/api/auth/me"), ("GET", "/api/auth/nonce"),
    ("GET", "/api/people/users"), ("GET", "/api/people/invites"), ("POST", "/api/people/invites"),
    ("POST", "/api/people/invites/{invite_id}/revoke"), ("POST", "/api/people/users/{user_id}/role"),
    ("POST", "/api/people/users/{user_id}/disable"), ("POST", "/api/people/users/{user_id}/enable"),
    ("POST", "/api/people/users/{user_id}/revoke-sessions"),
    ("POST", "/api/contributions/notes"), ("POST", "/api/contributions/flags"),
    ("POST", "/api/contributions/{contribution_id}/withdraw"), ("GET", "/api/contributions/mine"),
    ("GET", "/api/contributions/context/{image_id}"), ("POST", "/api/contributions/uploads"),   # the last: auth A6
    ("GET", "/api/admin/contributions"), ("GET", "/api/admin/contributions/contributors"),
    ("POST", "/api/admin/contributions/{contribution_id}/decide"),
    ("GET", "/api/hidden-images"), ("GET", "/api/hidden-images/{image_id}/image"),   # takedown switch (#343)
    ("POST", "/api/images/meme/{image_id}/hide"), ("POST", "/api/images/meme/{image_id}/unhide"),
    ("GET", "/api/look-concepts"),
    ("POST", "/api/look-concepts"),
    ("GET", "/api/look-concepts/suggestions"),
    ("GET", "/api/look-concepts/suggestions/{suggestion_id}"),
    ("POST", "/api/look-concepts/suggestions/{suggestion_id}/dismiss"),
    ("GET", "/api/look-concepts/{concept_id}"),
    ("PATCH", "/api/look-concepts/{concept_id}"),
    ("DELETE", "/api/look-concepts/{concept_id}"),
    ("POST", "/api/look-concepts/{concept_id}/looks"),
    ("DELETE", "/api/look-concepts/{concept_id}/looks/{look_id}"),
    ("GET", "/api/look-concepts/{concept_id}/looks/{look_id}/candidates"),
    ("POST", "/api/look-concepts/{concept_id}/looks/{look_id}/apply")
}


def _routers():
    found = {name: importlib.import_module(f"Backend.app.api.{name}").router for name in ROUTER_MODULES}
    found["main"] = main.root_router
    return found


def _declared_routes():
    declared = {}
    for name, router in _routers().items():
        for route in router.routes:
            for method in route.methods:
                declared.setdefault((method, route.mount_prefix + route.path), []).append(name)
    return declared


def _served_routes(app):
    rows = set()
    for route in app.routes:
        if hasattr(route, "methods") and route.methods:
            rows |= {(m, route.path) for m in route.methods}
        else:
            prefix = route.include_context.prefix
            for inner in route.original_router.routes:
                rows |= {(m, prefix + inner.path) for m in inner.methods}
    return rows


def test_every_route_has_a_verdict_and_every_verdict_a_route():
    declared = _declared_routes()
    assert set(declared) == set(ROUTE_POLICY), {
        "no verdict": sorted(set(declared) - set(ROUTE_POLICY)),
        "no route": sorted(set(ROUTE_POLICY) - set(declared)),
    }
    assert all(len(owners) == 1 for owners in declared.values()), "a (method, path) is declared twice"


# Opening a route to signed-out visitors (auth.anonymous_access: guest, #342) must show up as a change of this list.
GUEST_ROUTES = {
    ("GET", "/api/images"), ("GET", "/api/images/trending"), ("GET", "/api/images/meme/{image_id}"),
    ("GET", "/api/images/meme/{image_id}/popularity"), ("GET", "/api/images/meme/{image_id}/saves"),
    ("GET", "/api/images/meme/{image_id}/impressions"), ("GET", "/api/images/{image_id}/similar"),
    ("GET", "/api/images/{image_id}/descriptions"), ("GET", "/api/concepts"), ("GET", "/api/concepts/for-image"),
    ("GET", "/api/concepts/top-images"), ("GET", "/api/concepts/{concept_id}"), ("GET", "/api/recommendations"),
    ("POST", "/api/telemetry/pageview"),
}


def test_guest_route_list_is_exact():
    assert {key for key, verdict in ROUTE_POLICY.items() if verdict == GUEST} == GUEST_ROUTES


def test_verdict_counts_are_11_anon_14_guest_5_user_6_contributor_12_admin_and_88_dev_only_of_136():
    # the 24 former READER routes: 5 ANON, 19 USER (14 of them GUEST since #342); plus the 5 ANON sign-in routes of auth A1 and the
    # Android sign-in nonce of auth A7a; plus the 8 ADMIN people routes of auth A2;
    # plus the 5 CONTRIBUTOR contribution routes of auth A4 and the upload route of auth A6; plus the 3 DEV_ONLY review routes of auth A5;
    # plus the 4 ADMIN takedown routes of #343
    counts = {verdict: sum(1 for v in ROUTE_POLICY.values() if v == verdict) for verdict in (ANON, GUEST, USER, CONTRIBUTOR, ADMIN, DEV_ONLY)}
    assert counts == {ANON: 11, GUEST: 14, USER: 5, CONTRIBUTOR: 6, ADMIN: 12, DEV_ONLY: 88}
    assert len(ROUTE_POLICY) == 136


def test_every_router_is_made_by_make_router_and_every_route_is_a_stage_route():
    for name, router in _routers().items():
        assert router.routes, name
        for route in router.routes:
            assert isinstance(route, StageRoute), (name, route.path)


def test_routers_are_mounted_under_the_prefix_their_routes_assume():
    for route in main.app.routes:
        if hasattr(route, "include_context"):
            inner = route.original_router.routes
            assert {r.mount_prefix for r in inner} == {route.include_context.prefix}, route.include_context.prefix
    assert API_PREFIX == "/api"


def test_fully_dev_only_routers_carry_only_dev_only_verdicts_and_mixed_ones_do_not():
    declared = _declared_routes()
    by_module = {}
    for key, owners in declared.items():
        by_module.setdefault(owners[0], []).append(ROUTE_POLICY[key])
    for module in DEV_ONLY_ROUTER_MODULES:
        assert set(by_module[module]) == {DEV_ONLY}, module
    for module in ("images", "history", "diagnostics", "meme_from_text"):
        assert module not in DEV_ONLY_ROUTER_MODULES
        assert set(by_module[module]) - {DEV_ONLY}, module
    assert sum(len(by_module[m]) for m in DEV_ONLY_ROUTER_MODULES) == 70   # 51 by the P5a design, the 4 ingestion bulk routes, the 3 A5 review routes, 12 look-concept routes


def test_dev_route_set_is_exactly_what_it_was_before_the_stage_mechanism():
    """Snapshot taken before P5a: the (method, path) set of the app on dev, docs routes included."""
    before = {tuple(row) for row in json.loads(SNAPSHOT.read_text(encoding="utf-8"))}
    assert len(before) == 98
    now = _served_routes(main.app)
    assert now - before == ADDED_BY_P5A
    assert before - now == set()


def test_dev_stage_serves_dev_only_routes_and_docs():
    assert not config.stage.is_prod()
    served = _served_routes(main.app)
    assert ("GET", "/api/images/flagged") in served and ("GET", "/docs") in served
    assert main.app.docs_url == "/docs" and main.app.openapi_url == "/openapi.json"
    assert main.app.router.redirect_slashes is True


def _mini_app(monkeypatch, stage: str):
    monkeypatch.setattr(config.stage, "STAGE", stage)
    router = make_router(prefix="/images", tags=["images"])

    @router.get("/flagged")
    async def flagged():
        return {"literal": True}

    @router.get("/{image_id}")
    async def image(image_id: str):
        return {"image_id": image_id}

    app = FastAPI()
    app.include_router(router, prefix="/api")
    return app


def test_dev_handler_is_the_stock_handler(monkeypatch):
    client = TestClient(_mini_app(monkeypatch, "dev"))
    assert client.get("/api/images/flagged").json() == {"literal": True}
    assert client.get("/api/images/abc").json() == {"image_id": "abc"}


def test_tombstone_wins_over_the_parameter_route_on_prod(monkeypatch):
    client = TestClient(_mini_app(monkeypatch, "prod"))
    for path in ("/api/images/flagged", "/api/images/%66lagged"):
        response = client.get(path)
        assert response.status_code == 404 and response.json() == {"detail": "Not Found"}, path
    assert client.get("/api/images/abc").json() == {"image_id": "abc"}


def test_a_route_without_a_verdict_makes_the_prod_import_fail(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "prod")
    router = make_router(prefix="/not-in-the-policy")
    with pytest.raises(RuntimeError, match="no verdict"):
        @router.get("/x")
        async def x():
            return {}


def test_the_same_route_on_dev_needs_no_verdict(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    router = make_router(prefix="/not-in-the-policy")

    @router.get("/x")
    async def x():
        return {}

    assert router.routes


def test_make_router_refuses_a_route_class():
    with pytest.raises(TypeError):
        make_router(route_class=object)


def test_verdict_lookup_is_exact_and_case_sensitive():
    assert stage_policy.verdict_for("get", "/api/images/trending") == GUEST
    assert stage_policy.verdict_for("GET", "/API/images/trending") is None
    assert stage_policy.verdict_for("GET", "/api/images/trending/") is None


def test_capabilities_on_dev_lists_every_group_as_served():
    client = TestClient(main.app)
    response = client.get("/api/diagnostics/capabilities")
    assert response.status_code == 200
    body = response.json()
    assert body["stage"] == "dev" and body["environment"] == "general"
    assert set(body) == {"stage", "environment", "features", "auth", "role"}
    assert body["role"] == "admin"
    assert body["auth"] == {"googleWebClientId": None, "anonymousAccess": "browse", "guestAccess": False}
    features = body["features"]
    assert set(features) == {"memeFromText", "concepts", "trends", "comics", "ratings", "statistics", "uploads",
                             "history", "admin", "contribute", "managePeople", "hiddenMemes"}
    assert all(isinstance(value, bool) for value in features.values())
    assert all(features[name] for name in ("concepts", "trends", "comics", "ratings", "statistics", "uploads",
                                           "history", "admin", "contribute", "managePeople", "hiddenMemes"))
