"""GET /api/diagnostics/capabilities per caller (auth A3): the caller's role and role-aware feature flags."""
import asyncio

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

import config.stage
from Backend.app import stage_policy
from Backend.app.api import diagnostics as diagnostics_module
from Backend.app.auth.roles import ANONYMOUS_CALLER, DEV_CALLER, Caller, Role
from Backend.app.main import app
from Backend.app.types.generated.capabilitiesresponse import Schema as CapabilitiesResponse

CALLERS = {
    "anonymous": ANONYMOUS_CALLER,
    "user": Caller(user_id=None, role=Role.USER, display_name=None),
    "contributor": Caller(user_id=None, role=Role.CONTRIBUTOR, display_name=None),
    "admin": Caller(user_id=None, role=Role.ADMIN, display_name=None),
}


def _call(caller):
    response = Response()
    body = asyncio.run(diagnostics_module.capabilities(response, caller))
    return body, response


@pytest.fixture
def prod(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "prod")


@pytest.mark.parametrize("role", list(CALLERS))
def test_capabilities_role_per_caller(prod, role):
    body, _ = _call(CALLERS[role])
    assert body.role.value == role
    CapabilitiesResponse.model_validate(body.model_dump(mode="json"))


def test_capabilities_dev_is_admin(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    body, _ = _call(DEV_CALLER)
    assert body.role.value == "admin"
    assert body.features.contribute is True and body.features.managePeople is True


def test_capabilities_dev_route_is_admin_and_uncacheable():
    response = TestClient(app).get("/api/diagnostics/capabilities")   # no lifespan: it would reconfigure logging
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert response.headers["cache-control"] == "private, no-store"


def test_feature_flags_follow_the_callers_role(prod, monkeypatch):
    policy = dict(stage_policy.ROUTE_POLICY)
    policy[("GET", "/api/people/users")] = stage_policy.ADMIN
    policy[("POST", "/api/contributions/notes")] = stage_policy.CONTRIBUTOR
    monkeypatch.setattr(stage_policy, "ROUTE_POLICY", policy)
    expected = {
        "anonymous": (False, False), "user": (False, False), "contributor": (True, False), "admin": (True, True),
    }
    for role, (contribute, manage_people) in expected.items():
        features = _call(CALLERS[role])[0].features
        assert (features.contribute, features.managePeople) == (contribute, manage_people), role


def test_contribute_and_manage_people_follow_the_route_verdicts_on_prod(prod):
    """`contribute` is derived from POST /api/contributions/notes (CONTRIBUTOR, A4) and `managePeople` from the people routes (ADMIN, A2)."""
    features = {role: _call(CALLERS[role])[0].features for role in CALLERS}
    assert {role: (f.contribute, f.managePeople) for role, f in features.items()} == {
        "anonymous": (False, False), "user": (False, False), "contributor": (True, False), "admin": (True, True)}


def test_uploads_follows_the_contribution_upload_route_on_prod(prod):
    """Auth A6 (plan D20): `uploads` is derived from POST /api/contributions/uploads (CONTRIBUTOR), never from the dev-only /api/uploads."""
    assert diagnostics_module._FEATURE_ROUTES["uploads"] == (("POST", "/api/contributions/uploads"),)
    assert {role: _call(CALLERS[role])[0].features.uploads for role in CALLERS} == {
        "anonymous": False, "user": False, "contributor": True, "admin": True}


def test_uploads_is_on_for_the_dev_caller(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    assert _call(DEV_CALLER)[0].features.uploads is True


def test_capabilities_not_cacheable(prod):
    _, response = _call(CALLERS["user"])
    assert response.headers["cache-control"] == "private, no-store"


def test_hidden_memes_is_for_admins_on_prod(prod):
    assert {role: _call(CALLERS[role])[0].features.hiddenMemes for role in CALLERS} == {
        role: role == "admin" for role in CALLERS}
