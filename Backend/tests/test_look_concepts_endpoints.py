"""Routing, validation, error mapping and the feature switch of /api/look-concepts (the logic is in tests/integration)."""
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Backend.app.api import look_concepts as api
from Backend.app.services.look_concept_service import LookConceptError

IID = str(uuid.uuid4())
LOOK = {"id": 7, "sureMax": None, "possibleMax": 0.12, "approvedCount": 1}
DETAIL = {"id": 3, "kind": "subject", "name": "cats", "approved": 1, "sure": 0, "possible": 2, "looks": [LOOK],
          "rejectedIds": []}
METHODS = ("suggestions", "suggestion", "dismiss", "list", "detail", "create", "add_look", "candidates", "apply",
           "rename", "delete", "delete_look")


@pytest.fixture
def client_and_service(monkeypatch):
    service = type("S", (), {})()
    for name in METHODS:
        setattr(service, name, AsyncMock(return_value=DETAIL))
    service.suggestions.return_value = {"items": [], "hasMore": False}
    service.list.return_value = {"items": []}
    for name in ("dismiss", "delete", "delete_look"):
        getattr(service, name).return_value = None
    monkeypatch.setattr(api, "looks_enabled", lambda: True)
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[api.get_look_concept_service] = lambda: service
    return TestClient(app), service


def test_create_passes_parsed_ids(client_and_service):
    client, service = client_and_service
    body = {"kind": "subject", "name": "cats", "suggestionId": 5, "approvedIds": [IID], "rejectedIds": []}
    response = client.post("/api/look-concepts", json=body)
    assert response.status_code == 201 and response.json() == DETAIL
    service.create.assert_awaited_once_with("subject", "cats", 5, [uuid.UUID(IID)], [])


@pytest.mark.parametrize("change", [{"kind": "theme"}, {"approvedIds": ["nope"]}, {"suggestionId": None}])
def test_bad_create_bodies_are_422(client_and_service, change):
    client, service = client_and_service
    body = {"kind": "subject", "name": "cats", "suggestionId": 5, "approvedIds": [IID], "rejectedIds": []}
    assert client.post("/api/look-concepts", json={**body, **change}).status_code == 422
    service.create.assert_not_awaited()


def test_apply_passes_thresholds(client_and_service):
    client, service = client_and_service
    response = client.post("/api/look-concepts/3/looks/7/apply",
                           json={"approvedIds": [], "rejectedIds": [IID], "sureMax": None, "possibleMax": 0.2})
    assert response.status_code == 200
    service.apply.assert_awaited_once_with(3, 7, [], [uuid.UUID(IID)], None, 0.2)


def test_service_errors_keep_their_status_and_code(client_and_service):
    client, service = client_and_service
    service.rename.side_effect = LookConceptError(409, "name_taken")
    response = client.patch("/api/look-concepts/3", json={"name": "cats"})
    assert response.status_code == 409 and response.json() == {"detail": {"code": "name_taken"}}


def test_suggestions_route_is_not_taken_for_a_concept_id(client_and_service):
    client, service = client_and_service
    assert client.get("/api/look-concepts/suggestions").status_code == 200
    service.suggestions.assert_awaited_once_with(0, 20)
    service.detail.assert_not_awaited()


def test_deletes_answer_204(client_and_service):
    client, service = client_and_service
    assert client.delete("/api/look-concepts/3").status_code == 204
    assert client.delete("/api/look-concepts/3/looks/7").status_code == 204
    assert client.post("/api/look-concepts/suggestions/5/dismiss").status_code == 204


@pytest.mark.parametrize("method, path", [("get", "/api/look-concepts"), ("get", "/api/look-concepts/suggestions"),
                                          ("delete", "/api/look-concepts/3")])
def test_everything_is_404_where_the_feature_is_off(client_and_service, monkeypatch, method, path):
    client, service = client_and_service
    monkeypatch.setattr(api, "looks_enabled", lambda: False)
    assert getattr(client, method)(path).status_code == 404
    service.list.assert_not_awaited()
