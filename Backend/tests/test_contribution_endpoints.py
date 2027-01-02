"""Contribution routes (auth A4, Task 3): /api/contributions/* through a mini app with APP_STAGE=prod (or dev), over the in-memory
repository of test_contribution_service.py. No database, no network. The role matrix over the real prod app is in test_route_roles.py.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md (section 7).
"""
import json
import logging
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import config.stage
from Backend.app import observability, stage_policy
from Backend.app.api import contributions as contributions_api
from Backend.app.auth.roles import ANONYMOUS_CALLER, Caller, Role
from Backend.app.error_handlers import validation_error_handler
from Backend.app.services import abuse
from Backend.app.stage_policy import CONTRIBUTOR, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .test_contribution_service import FakeImages, FakeRepo
from .test_people_endpoints import FakeDb

SCHEMAS = Path(__file__).resolve().parents[2] / "shared" / "schemas"
ROUTES = {
    ("POST", "/api/contributions/notes"), ("POST", "/api/contributions/flags"),
    ("POST", "/api/contributions/{contribution_id}/withdraw"), ("GET", "/api/contributions/mine"),
    ("GET", "/api/contributions/context/{image_id}"), ("POST", "/api/contributions/uploads"),   # the last: auth A6
}


def caller_of(role, user_id=None):
    return Caller(user_id=user_id or uuid.uuid4(), role=role, display_name="Reader", session_id=uuid.uuid4(), via="cookie")


def check_schema(value, file):
    """Structural check against shared/schemas (no jsonschema dependency): required, no extras, types, enums, nested $refs."""
    schema = json.loads((SCHEMAS / file).read_text(encoding="utf-8"))
    assert isinstance(value, dict), (value, file)
    assert set(schema["required"]) <= set(value) <= set(schema["properties"]), (value, file)
    for key, item in value.items():
        prop = schema["properties"][key]
        options = prop["oneOf"] if "oneOf" in prop else [prop]
        if item is None:
            assert any(o.get("type") == "null" or "null" in (o.get("type") if isinstance(o.get("type"), list) else []) for o in options), (key, file)
            continue
        ref = next((o["$ref"] for o in options if "$ref" in o), None)
        prop = next((o for o in options if o.get("type") != "null"), prop)
        types = prop["type"] if isinstance(prop.get("type"), list) else [prop.get("type")]
        if ref:
            check_schema(item, ref.lstrip("./"))
        elif prop.get("type") == "array":
            assert isinstance(item, list)
            for element in item:
                check_schema(element, prop["items"]["$ref"].lstrip("./"))
        elif "object" in types:
            assert isinstance(item, dict)
            if "properties" in prop:
                assert set(item) <= set(prop["properties"])
            else:
                assert all(isinstance(v, str) for v in item.values())
        else:
            assert isinstance(item, str) and ("enum" not in prop or item in prop["enum"]), (key, item, file)


def make_client(monkeypatch, repo, images, caller, stage="prod"):
    monkeypatch.setattr(contributions_api, "HiddenImagesRepository", lambda _db: _Hidden())
    monkeypatch.setattr(config.stage, "STAGE", stage)

    async def resolver(_request):
        return caller

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)
    monkeypatch.setattr(contributions_api, "ContributionRepository", lambda _db: repo)
    monkeypatch.setattr(contributions_api, "ImageRepository", lambda _db: images)
    clear_policy_cache()
    abuse.reset_limiters()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(contributions_api.router, prefix="/api")
    db = FakeDb()
    app.dependency_overrides[get_async_db] = lambda: db
    return TestClient(app, base_url="https://testserver")


class _Hidden:
    def __init__(self, ids=()):
        self.ids = set(ids)

    async def hidden_among(self, ids):
        return self.ids & set(ids)


@pytest.fixture(autouse=True)
def _fresh_state():
    clear_policy_cache()
    abuse.reset_limiters()
    yield
    clear_policy_cache()
    abuse.reset_limiters()


@pytest.fixture
def world(monkeypatch):
    repo, images = FakeRepo(), FakeImages()
    who = caller_of(Role.CONTRIBUTOR)
    return repo, images, who, make_client(monkeypatch, repo, images, who)


def test_policy_has_six_contributor_lines():
    mine = {key: verdict for key, verdict in ROUTE_POLICY.items() if key[1].startswith("/api/contributions/")}
    assert set(mine) == ROUTES and set(mine.values()) == {CONTRIBUTOR}
    assert {m for m, _p in mine} == {"GET", "POST"}   # the edge refuses PUT, PATCH and DELETE under /api/*


# --- notes ----------------------------------------------------------------------------------------------------------------------

def test_post_note_201_matches_the_schema(world):
    repo, images, who, client = world
    img = images.add()
    response = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "  a better note "})
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    check_schema(body, "contribution.schema.json")
    assert body["kind"] == "note" and body["status"] == "pending" and body["payload"] == {"text": "a better note"}
    assert body["imageId"] == str(img) and body["imageUrl"] == f"/api/images/{img}" and body["decision"] is None
    assert body["createdAt"] and body["statusChangedAt"]
    assert "userId" not in body and "user_id" not in body and "payloadSha256" not in body


def test_note_errors(world):
    repo, images, who, client = world
    img = images.add(note="live")
    post = lambda **b: client.post("/api/contributions/notes", json=b)
    assert post(imageId=str(uuid.uuid4()), text="x").json() == {"detail": "not_found"}
    assert post(imageId=str(uuid.uuid4()), text="x").status_code == 404
    same = post(imageId=str(img), text="live")
    assert same.status_code == 409 and same.json() == {"detail": "no_change"}
    for text, code in (("   ", "bad_text"), ("a\x00b", "bad_text"), ("x" * 1001, "too_long")):
        r = post(imageId=str(img), text=text)
        assert r.status_code == 422 and r.json() == {"detail": code}, text
    assert post(imageId="not-a-uuid", text="x").status_code == 422
    assert post(imageId=str(img)).status_code == 422
    assert client.post("/api/contributions/notes", json={"imageId": str(img), "text": 5}).status_code == 422
    assert all(r.headers["cache-control"] == "no-store" for r in (same, post(imageId=str(img), text="x" * 1001)))


def test_resubmitting_a_note_supersedes_the_old_one(world):
    repo, images, who, client = world
    img = images.add()
    first = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "one"}).json()
    again = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "one"})
    assert again.status_code == 409 and again.json() == {"detail": "no_change"}
    second = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "two"}).json()
    mine = client.get("/api/contributions/mine").json()["items"]
    states = {i["id"]: i["status"] for i in mine}
    assert states == {first["id"]: "superseded", second["id"]: "pending"}
    assert next(i for i in mine if i["id"] == first["id"])["payload"] == {"text": "one"}   # immutable


# --- flags ----------------------------------------------------------------------------------------------------------------------

def test_post_flag_201_and_errors(world):
    repo, images, who, client = world
    img, other = images.add(), images.add()
    ok = client.post("/api/contributions/flags", json={"imageId": str(img), "reason": "duplicate", "duplicateOf": str(other), "comment": " same "})
    assert ok.status_code == 201, ok.text
    check_schema(ok.json(), "contribution.schema.json")
    assert ok.json()["payload"] == {"reason": "duplicate", "comment": "same", "duplicateOf": str(other)}
    assert ok.headers["cache-control"] == "no-store"
    post = lambda **b: client.post("/api/contributions/flags", json={"imageId": str(img), **b})
    assert (post(reason="nope").status_code, post(reason="nope").json()) == (422, {"detail": "bad_reason"})
    assert post(reason="offensive", duplicateOf=str(other)).json() == {"detail": "bad_duplicate"}
    assert post(reason="duplicate").json() == {"detail": "bad_duplicate"}
    assert post(reason="duplicate", duplicateOf=str(uuid.uuid4())).json() == {"detail": "bad_duplicate"}
    assert post(reason="other").json() == {"detail": "comment_required"}
    assert post(reason="offensive", comment="y" * 301).json() == {"detail": "too_long"}
    assert post(reason="offensive", comment="a\x00b").json() == {"detail": "bad_text"}
    missing = client.post("/api/contributions/flags", json={"imageId": str(uuid.uuid4()), "reason": "offensive"})
    assert missing.status_code == 404 and missing.json() == {"detail": "not_found"}
    again = post(reason="duplicate", duplicateOf=str(other), comment="same")
    assert again.status_code == 409 and again.json() == {"detail": "no_change"}
    assert client.post("/api/contributions/flags", json={"imageId": str(img)}).status_code == 422


# --- withdraw -------------------------------------------------------------------------------------------------------------------

def test_withdraw(world):
    repo, images, who, client = world
    img = images.add()
    made = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "x"}).json()
    done = client.post(f"/api/contributions/{made['id']}/withdraw")
    assert done.status_code == 200, done.text
    check_schema(done.json(), "contribution.schema.json")
    assert done.json()["status"] == "withdrawn" and done.headers["cache-control"] == "no-store"
    again = client.post(f"/api/contributions/{made['id']}/withdraw")
    assert again.status_code == 409 and again.json() == {"detail": "not_pending"}
    missing = client.post(f"/api/contributions/{uuid.uuid4()}/withdraw")
    assert missing.status_code == 404 and missing.json() == {"detail": "not_found"}
    assert client.post("/api/contributions/not-a-uuid/withdraw").status_code == 422


def test_cannot_withdraw_someone_elses(monkeypatch):
    repo, images = FakeRepo(), FakeImages()
    img = images.add()
    alice = make_client(monkeypatch, repo, images, caller_of(Role.CONTRIBUTOR))
    made = alice.post("/api/contributions/notes", json={"imageId": str(img), "text": "alice"}).json()
    bob = make_client(monkeypatch, repo, images, caller_of(Role.CONTRIBUTOR))
    refused = bob.post(f"/api/contributions/{made['id']}/withdraw")
    assert refused.status_code == 404 and refused.json() == {"detail": "not_found"}
    assert next(r for r in repo.rows if str(r.id) == made["id"]).status == "pending"


# --- mine and context -----------------------------------------------------------------------------------------------------------

def test_mine_pages_filters_and_validates(world):
    repo, images, who, client = world
    for i in range(3):
        client.post("/api/contributions/notes", json={"imageId": str(images.add()), "text": f"n{i}"})
    client.post("/api/contributions/flags", json={"imageId": str(images.add()), "reason": "offensive"})
    page = client.get("/api/contributions/mine", params={"limit": 3})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    body = page.json()
    check_schema(body, "contribution-page.schema.json")
    assert len(body["items"]) == 3 and body["nextCursor"]
    rest = client.get("/api/contributions/mine", params={"limit": 3, "cursor": body["nextCursor"]}).json()
    assert len(rest["items"]) == 1 and rest["nextCursor"] is None
    flags = client.get("/api/contributions/mine", params={"kind": "flag"}).json()
    assert [i["kind"] for i in flags["items"]] == ["flag"]
    assert len(client.get("/api/contributions/mine").json()["items"]) == 4
    for query in ({"limit": 0}, {"limit": 101}, {"kind": "bogus"}, {"limit": "x"}):
        assert client.get("/api/contributions/mine", params=query).status_code == 422, query
    bad = client.get("/api/contributions/mine", params={"cursor": "###"})
    assert bad.status_code == 422 and bad.json() == {"detail": "bad_cursor"}


def test_context(world):
    repo, images, who, client = world
    img = images.add(note="live note")
    empty = client.get(f"/api/contributions/context/{img}")
    assert empty.status_code == 200 and empty.headers["cache-control"] == "no-store"
    assert empty.json() == {"note": "live note", "pendingNote": None, "pendingFlag": None}
    client.post("/api/contributions/notes", json={"imageId": str(img), "text": "mine"})
    client.post("/api/contributions/flags", json={"imageId": str(img), "reason": "offensive"})
    full = client.get(f"/api/contributions/context/{img}").json()
    check_schema(full, "contribution-context.schema.json")
    assert full["pendingNote"]["payload"] == {"text": "mine"} and full["pendingFlag"]["payload"] == {"reason": "offensive"}
    missing = client.get(f"/api/contributions/context/{uuid.uuid4()}")
    assert missing.status_code == 404 and missing.json() == {"detail": "not_found"}
    assert client.get("/api/contributions/context/not-a-uuid").status_code == 422


def test_mine_withdraw_and_context_show_the_owners_decision(world):
    repo, images, who, client = world
    img = images.add()
    decided = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "zq-note"}).json()
    flag = client.post("/api/contributions/flags", json={"imageId": str(img), "reason": "other", "comment": "why"}).json()
    row = next(r for r in repo.rows if str(r.id) == decided["id"])
    repo.decide(row, "rejected", "not this time")
    repo.decide(next(r for r in repo.rows if str(r.id) == flag["id"]), "accepted", None, sha="0" * 64)   # wrong hash: ignored
    page = client.get("/api/contributions/mine").json()
    check_schema(page, "contribution-page.schema.json")
    by_id = {i["id"]: i for i in page["items"]}
    got = by_id[decided["id"]]["decision"]
    assert {k: got[k] for k in ("result", "comment")} == {"result": "rejected", "comment": "not this time"} and got["decidedAt"]
    assert by_id[flag["id"]]["decision"] is None
    ctx = client.get(f"/api/contributions/context/{img}").json()
    assert ctx["pendingNote"]["decision"]["result"] == "rejected" and ctx["pendingFlag"]["decision"] is None
    refused = client.post(f"/api/contributions/{decided['id']}/withdraw")
    assert refused.status_code == 409 and refused.json() == {"detail": "not_pending"}


def test_two_users_never_see_each_others_rows(monkeypatch):
    repo, images = FakeRepo(), FakeImages()
    img = images.add()
    alice_caller, bob_caller = caller_of(Role.CONTRIBUTOR), caller_of(Role.ADMIN)
    client = make_client(monkeypatch, repo, images, alice_caller)
    current = {"who": alice_caller}

    async def resolver(_request):
        return current["who"]

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)

    def as_(who):
        current["who"] = who
        return client

    alice, bob = lambda: as_(alice_caller), lambda: as_(bob_caller)
    alice().post("/api/contributions/notes", json={"imageId": str(img), "text": "alice-secret"})
    alice().post("/api/contributions/flags", json={"imageId": str(img), "reason": "offensive"})
    assert bob().get("/api/contributions/mine").json() == {"items": [], "nextCursor": None}
    assert bob().get(f"/api/contributions/context/{img}").json() == {"note": None, "pendingNote": None, "pendingFlag": None}
    bob().post("/api/contributions/notes", json={"imageId": str(img), "text": "bob-note"})
    assert [i["payload"]["text"] for i in bob().get("/api/contributions/mine").json()["items"]] == ["bob-note"]
    assert "alice-secret" not in bob().get(f"/api/contributions/context/{img}").text
    assert len(alice().get("/api/contributions/mine").json()["items"]) == 2
    assert "bob-note" not in alice().get("/api/contributions/mine").text


def test_daily_cap_answers_429_daily_cap(world, monkeypatch):
    repo, images, who, client = world
    monkeypatch.setattr("Backend.app.services.contribution_service.daily_cap", lambda: 2)
    for i in range(2):
        assert client.post("/api/contributions/notes", json={"imageId": str(images.add()), "text": "x"}).status_code == 201
    capped = client.post("/api/contributions/notes", json={"imageId": str(images.add()), "text": "x"})
    assert capped.status_code == 429 and capped.json() == {"detail": "daily_cap"}
    assert "retry-after" not in capped.headers and capped.headers["cache-control"] == "no-store"


def test_the_31st_post_in_a_minute_is_rate_limited(world):
    repo, images, who, client = world
    assert abuse._number("abuse.contributions_per_min", 0) == 30
    img = images.add()
    statuses = [client.post("/api/contributions/notes", json={"imageId": str(img), "text": f"t{i}"}).status_code for i in range(31)]
    assert statuses[:30] == [201] * 30 and statuses[30] == 429
    limited = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "again"})
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60" and limited.headers["cache-control"] == "no-store"
    assert client.get("/api/contributions/mine").status_code == 200   # reads are not limited


# --- dev --------------------------------------------------------------------------------------------------------------------------

def test_dev_posts_answer_409_and_reads_are_empty_or_live(monkeypatch):
    repo, images = FakeRepo(), FakeImages()
    img = images.add(note="live")
    client = make_client(monkeypatch, repo, images, ANONYMOUS_CALLER, stage="dev")
    posts = [("/api/contributions/notes", {"imageId": str(img), "text": "x"}),
             ("/api/contributions/flags", {"imageId": str(img), "reason": "offensive"}),
             (f"/api/contributions/{uuid.uuid4()}/withdraw", None)]
    for path, body in posts:
        response = client.post(path, json=body) if body else client.post(path)
        assert response.status_code == 409 and response.json() == {"detail": "contributions_are_made_on_prod"}, path
    assert repo.rows == []
    mine = client.get("/api/contributions/mine")
    assert mine.status_code == 200 and mine.json() == {"items": [], "nextCursor": None}
    assert mine.headers["cache-control"] == "no-store"
    ctx = client.get(f"/api/contributions/context/{img}")
    assert ctx.json() == {"note": "live", "pendingNote": None, "pendingFlag": None}
    assert client.get(f"/api/contributions/context/{uuid.uuid4()}").status_code == 404


def test_dev_refusal_comes_before_validation_and_the_rate_limit(monkeypatch):
    client = make_client(monkeypatch, FakeRepo(), FakeImages(), ANONYMOUS_CALLER, stage="dev")
    for path in ("/api/contributions/notes", "/api/contributions/flags", "/api/contributions/not-a-uuid/withdraw"):
        r = client.post(path, json={"nope": 1})
        assert r.status_code == 409 and r.json() == {"detail": "contributions_are_made_on_prod"}, path
    assert abuse.limiter("contributions")._buckets == {}   # nothing was charged


# --- roles ----------------------------------------------------------------------------------------------------------------------

def _roles_client(monkeypatch, role):
    caller = ANONYMOUS_CALLER if role == "anonymous" else caller_of(Role[role.upper()])
    return make_client(monkeypatch, FakeRepo(), FakeImages(), caller)


def _paths():
    return [(m, t.replace("{contribution_id}", str(uuid.uuid4())).replace("{image_id}", str(uuid.uuid4()))) for m, t in sorted(ROUTES)]


@pytest.mark.parametrize("role,status", [("anonymous", 401), ("user", 404)])
def test_below_contributor_is_refused_on_all_five_routes(monkeypatch, role, status):
    client = _roles_client(monkeypatch, role)
    for method, path in _paths():
        response = client.request(method, path, json={"imageId": str(uuid.uuid4()), "text": "x", "reason": "other"} if method == "POST" else None)
        assert response.status_code == status, (role, method, path, response.status_code)
        assert response.json() == ({"detail": "Not authenticated"} if status == 401 else {"detail": "Not Found"})


@pytest.mark.parametrize("role", ["contributor", "admin"])
def test_contributor_and_admin_are_served(monkeypatch, role):
    client = _roles_client(monkeypatch, role)
    assert client.get("/api/contributions/mine").status_code == 200
    img = FakeImages()
    assert client.get(f"/api/contributions/context/{uuid.uuid4()}").status_code == 404   # served (not gated): the image is unknown


@pytest.mark.parametrize("role,status", [("anonymous", 401), ("user", 404)])
def test_non_contributors_get_the_gate_answer_not_422_on_malformed_input(monkeypatch, role, status):
    client = _roles_client(monkeypatch, role)
    assert client.post("/api/contributions/notes", json={"nope": 1}).status_code == status
    assert client.post("/api/contributions/flags", json={"imageId": 5}).status_code == status
    assert client.post("/api/contributions/not-a-uuid/withdraw").status_code == status
    assert client.get("/api/contributions/context/not-a-uuid").status_code == status
    assert client.get("/api/contributions/mine", params={"kind": "bogus", "limit": 0}).status_code == status


# --- privacy --------------------------------------------------------------------------------------------------------------------

def test_a_422_never_echoes_the_text(world):
    repo, images, who, client = world
    r = client.post("/api/contributions/notes", json={"imageId": "zq-not-a-uuid", "text": "zq-echo-text"})
    assert r.status_code == 422 and "zq-echo-text" not in r.text and "zq-not-a-uuid" not in r.text
    r = client.post("/api/contributions/flags", json={"imageId": str(images.add()), "reason": ["zq-echo-reason"], "comment": "zq-echo-comment"})
    assert r.status_code == 422 and "zq-echo" not in r.text


def test_contribution_text_never_in_logs_or_metrics(world, monkeypatch, caplog):
    from prometheus_client import REGISTRY, generate_latest

    from Backend.app.observability import metrics

    monkeypatch.setattr(observability, "enabled", lambda: True)
    metrics.CONTRIBUTIONS_COUNTER   # created lazily on first access
    repo, images, who, client = world
    caplog.set_level(logging.DEBUG)
    img = images.add()
    note, comment = "zq-private-note-text", "zq-private-comment-text"
    assert client.post("/api/contributions/notes", json={"imageId": str(img), "text": note}).status_code == 201
    client.post("/api/contributions/notes", json={"imageId": str(img), "text": note})                 # refusal
    client.post("/api/contributions/notes", json={"imageId": str(img), "text": note + "\x00"})        # hostile
    client.post("/api/contributions/notes", json={"imageId": str(img), "text": 5})                    # malformed
    flag = client.post("/api/contributions/flags", json={"imageId": str(img), "reason": "other", "comment": comment}).json()
    client.post("/api/contributions/flags", json={"imageId": str(img), "reason": "bogus", "comment": comment})
    client.get("/api/contributions/mine")
    client.get(f"/api/contributions/context/{img}")
    client.post(f"/api/contributions/{flag['id']}/withdraw")
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    exposition = generate_latest(REGISTRY).decode()
    for secret in (note, comment, "zq-private", str(who.user_id), flag["id"], "Reader"):
        assert secret not in logs, secret
        assert secret not in exposition, secret
    assert 'contributions_total{kind="note",outcome="created"}' in exposition


def test_mine_and_withdraw_give_no_picture_of_a_hidden_image(world, monkeypatch):
    repo, images, who, client = world
    shown, gone = images.add(), images.add()
    made = {}
    for img in (shown, gone):
        made[img] = client.post("/api/contributions/notes", json={"imageId": str(img), "text": "x"}).json()
    monkeypatch.setattr(contributions_api, "HiddenImagesRepository", lambda _db: _Hidden({gone}))
    rows = {i["imageId"]: i["imageUrl"] for i in client.get("/api/contributions/mine").json()["items"]}
    assert rows == {str(shown): f"/api/images/{shown}", str(gone): None}
    done = client.post(f"/api/contributions/{made[gone]['id']}/withdraw").json()
    assert done["imageId"] == str(gone) and done["imageUrl"] is None
