"""Concepts built from reviewed image groups (dev only). 404 where settings concepts.looks.enabled is false."""
import uuid
from typing import AsyncGenerator

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.services.look_concept_service import LookConceptError, LookConceptService
from Backend.app.stage_policy import make_router
from Backend.app.types.generated.conceptlookcreaterequest import Schema as LookCreateRequest
from Backend.app.types.generated.lookapplyrequest import Schema as ApplyRequest
from Backend.app.types.generated.lookcandidatepage import Schema as CandidatePageSchema
from Backend.app.types.generated.lookconcept import Schema as ConceptSchema
from Backend.app.types.generated.lookconceptcreaterequest import Schema as CreateRequest
from Backend.app.types.generated.lookconceptlist import Schema as ConceptListSchema
from Backend.app.types.generated.lookconceptrenamerequest import Schema as RenameRequest
from Backend.app.types.generated.looksuggestiondetail import Schema as SuggestionDetailSchema
from Backend.app.types.generated.looksuggestionpage import Schema as SuggestionPageSchema
from config.settings import settings
from Storage.db import get_async_db


def looks_enabled() -> bool:
    return bool((settings.get("CONCEPTS.LOOKS") or {}).get("enabled"))


def require_looks() -> None:
    if not looks_enabled():
        raise HTTPException(status_code=404, detail="Not Found")


router = make_router(prefix="/look-concepts", tags=["look-concepts"], dependencies=[Depends(require_looks)])


async def get_look_concept_service(db: AsyncSession = Depends(get_async_db)) -> AsyncGenerator[LookConceptService, None]:
    yield LookConceptService(db)


async def _run(call, *args):
    # Raising after the service wrote anything is safe: get_async_db rolls the whole request back.
    try:
        return await call(*args)
    except LookConceptError as error:
        raise HTTPException(status_code=error.status, detail={"code": error.code}) from None


def _ids(values: list[str]) -> list[uuid.UUID]:
    try:
        return [uuid.UUID(value) for value in values]
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid id") from None


# Static paths come before /{concept_id}.
@router.get("/suggestions", response_model=SuggestionPageSchema)
async def list_suggestions(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
                           service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.suggestions, offset, limit)


@router.get("/suggestions/{suggestion_id}", response_model=SuggestionDetailSchema)
async def get_suggestion(suggestion_id: int, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200),
                         service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.suggestion, suggestion_id, offset, limit)


@router.post("/suggestions/{suggestion_id}/dismiss", status_code=204)
async def dismiss_suggestion(suggestion_id: int, service: LookConceptService = Depends(get_look_concept_service)):
    await _run(service.dismiss, suggestion_id)
    return Response(status_code=204)


@router.get("", response_model=ConceptListSchema)
async def list_concepts(service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.list)


@router.post("", response_model=ConceptSchema, status_code=201)
async def create_concept(body: CreateRequest, service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.create, body.kind, body.name, body.suggestionId, _ids(body.approvedIds),
                      _ids(body.rejectedIds))


@router.get("/{concept_id}", response_model=ConceptSchema)
async def get_concept(concept_id: int, service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.detail, concept_id)


@router.patch("/{concept_id}", response_model=ConceptSchema)
async def rename_concept(concept_id: int, body: RenameRequest,
                         service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.rename, concept_id, body.name)


@router.delete("/{concept_id}", status_code=204)
async def delete_concept(concept_id: int, service: LookConceptService = Depends(get_look_concept_service)):
    await _run(service.delete, concept_id)
    return Response(status_code=204)


@router.post("/{concept_id}/looks", response_model=ConceptSchema, status_code=201)
async def add_look(concept_id: int, body: LookCreateRequest,
                   service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.add_look, concept_id, body.suggestionId, _ids(body.approvedIds), _ids(body.rejectedIds))


@router.delete("/{concept_id}/looks/{look_id}", status_code=204)
async def delete_look(concept_id: int, look_id: int,
                      service: LookConceptService = Depends(get_look_concept_service)):
    await _run(service.delete_look, concept_id, look_id)
    return Response(status_code=204)


@router.get("/{concept_id}/looks/{look_id}/candidates", response_model=CandidatePageSchema)
async def list_candidates(concept_id: int, look_id: int, offset: int = Query(0, ge=0),
                          limit: int = Query(100, ge=1, le=200),
                          service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.candidates, concept_id, look_id, offset, limit)


@router.post("/{concept_id}/looks/{look_id}/apply", response_model=ConceptSchema)
async def apply_review(concept_id: int, look_id: int, body: ApplyRequest,
                       service: LookConceptService = Depends(get_look_concept_service)):
    return await _run(service.apply, concept_id, look_id, _ids(body.approvedIds), _ids(body.rejectedIds),
                      body.sureMax, body.possibleMax)
