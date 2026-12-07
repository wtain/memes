"""Contribution routes (auth A4): a contributor suggests a note replacement or a flag on prod and follows their own suggestions.
Every route is CONTRIBUTOR (a contributor or an admin) on prod.

- `POST /api/contributions/notes {imageId, text}` -> 201 `Contribution`; `POST /api/contributions/flags {imageId, reason, comment?,
  duplicateOf?}` -> 201; `POST /api/contributions/{id}/withdraw` -> the withdrawn `Contribution`.
- `GET /api/contributions/mine?kind=&cursor=&limit=` -> `{items, nextCursor}` (each item carries the owner's `decision` when one matches the row's payload hash); `GET /api/contributions/context/{imageId}` ->
  `{note, pendingNote, pendingFlag}` (the live note and the caller's own pending suggestions).
Writes are POST only (the edge refuses PUT, PATCH and DELETE under /api/*). Every answer, errors included, is `Cache-Control: no-store`.
A refusal is `{"detail": <code>}`: 404 not_found; 409 no_change, not_pending (also a withdraw of a row the owner already decided), conflict; 422 bad_reason, bad_duplicate, comment_required,
bad_text, too_long, bad_cursor; 429 daily_cap (the per-client rate limit answers 429 with a Retry-After instead).
On dev the three POSTs answer 409 `contributions_are_made_on_prod` (before validation), `mine` is an empty page (the synthetic admin
has no user id; pulled rows of others are for the A5 review) and `context` answers the live note with no pendings.
Privacy (docs/observability.md): the caller is the actor and only their own rows are ever returned; no note text, comment, id or
name reaches a log line or a metric label. Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller
from Backend.app.repositories.contribution_repository import ContributionRepository
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services import abuse
from Backend.app.services.contribution_service import ContributionError, ContributionService
from Backend.app.stage_policy import current_caller, make_router
from Backend.app.types.generated.contribution import Decision, Schema as Contribution
from Backend.app.types.generated.contribution_context import Schema as ContributionContext
from Backend.app.types.generated.contribution_flag_request import Schema as ContributionFlagRequest
from Backend.app.types.generated.contribution_note_request import Schema as ContributionNoteRequest
from Backend.app.types.generated.contribution_page import Schema as ContributionPage
from config.stage import is_prod
from Storage.db import get_async_db

router = make_router(prefix="/contributions", tags=["contributions"])

NO_STORE = {"Cache-Control": "no-store"}
STATUS_BY_CODE = {"not_found": 404, "no_change": 409, "not_pending": 409, "conflict": 409, "bad_reason": 422, "bad_duplicate": 422,
                  "comment_required": 422, "bad_text": 422, "too_long": 422, "bad_cursor": 422, "daily_cap": 429}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _service(db: AsyncSession) -> ContributionService:
    return ContributionService(ContributionRepository(db), ImageRepository(db))


def _writable() -> None:
    """Dev refuses every write: contributions are made on prod. A route dependency, so it answers before the path and body are validated."""
    if not is_prod():
        raise HTTPException(status_code=409, detail="contributions_are_made_on_prod", headers=NO_STORE)


def _rate_limit(request: Request) -> None:
    """The per-client abuse bucket of the three POSTs (after `_writable`, so a refused dev write charges nothing)."""
    try:
        abuse.enforce("contributions", request)
    except HTTPException as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail, headers={**(error.headers or {}), **NO_STORE}) from None


def _refuse(error: ContributionError) -> HTTPException:
    return HTTPException(status_code=STATUS_BY_CODE.get(error.code, 409), detail=error.code, headers=NO_STORE)


def _contribution(row, decision=None) -> Contribution:
    """`decision` is the owner's decision matched to this row by the repository (id and payload hash), or None."""
    return Contribution(id=row.id, kind=row.kind, imageId=row.image_id,
                        imageUrl=f"/api/images/{row.image_id}" if row.image_id is not None else None,
                        payload=dict(row.payload), status=row.status, createdAt=row.created_at,
                        statusChangedAt=row.status_changed_at,
                        decision=None if decision is None else Decision(result=decision.decision, comment=decision.comment,
                                                                        decidedAt=decision.decided_at))


WRITE = dict(dependencies=[Depends(_writable), Depends(_rate_limit)], response_model=Contribution)


@router.post("/notes", status_code=201, **WRITE)
async def submit_note(body: ContributionNoteRequest, response: Response, db: AsyncSession = Depends(get_async_db),
                      caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    try:
        row = await _service(db).submit_note(caller, _now(), body.imageId, body.text)
    except ContributionError as error:
        raise _refuse(error) from None
    return _contribution(row)


@router.post("/flags", status_code=201, **WRITE)
async def submit_flag(body: ContributionFlagRequest, response: Response, db: AsyncSession = Depends(get_async_db),
                      caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    try:
        row = await _service(db).submit_flag(caller, _now(), body.imageId, body.reason, body.comment, body.duplicateOf)
    except ContributionError as error:
        raise _refuse(error) from None
    return _contribution(row)


@router.post("/{contribution_id}/withdraw", **WRITE)
async def withdraw(contribution_id: uuid.UUID, response: Response, db: AsyncSession = Depends(get_async_db),
                   caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    try:
        row = await _service(db).withdraw(caller, _now(), contribution_id)
    except ContributionError as error:
        raise _refuse(error) from None
    return _contribution(row)


@router.get("/mine", response_model=ContributionPage)
async def list_mine(response: Response, kind: Literal["note", "flag", "upload"] | None = None, cursor: str | None = None,
                    limit: int = Query(50, ge=1, le=100), db: AsyncSession = Depends(get_async_db),
                    caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    if caller.user_id is None:   # the synthetic dev admin has no user id and no suggestions
        return ContributionPage(items=[], nextCursor=None)
    try:
        page = await _service(db).list_mine(caller, _now(), kind, cursor, limit)
    except ContributionError as error:
        raise _refuse(error) from None
    return ContributionPage(items=[_contribution(r, d) for r, d in page.items], nextCursor=page.next_cursor)


@router.get("/context/{image_id}", response_model=ContributionContext)
async def context(image_id: uuid.UUID, response: Response, db: AsyncSession = Depends(get_async_db),
                  caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    if caller.user_id is None:   # dev: the live note only
        images = ImageRepository(db)
        if await images.get_status(str(image_id)) != "active":
            raise _refuse(ContributionError("not_found"))
        return ContributionContext(note=await images.get_description_note(str(image_id)), pendingNote=None, pendingFlag=None)
    try:
        found = await _service(db).context(caller, _now(), image_id)
    except ContributionError as error:
        raise _refuse(error) from None
    return ContributionContext(note=found.note,
                               pendingNote=_contribution(found.pending_note, found.pending_note_decision) if found.pending_note is not None else None,
                               pendingFlag=_contribution(found.pending_flag, found.pending_flag_decision) if found.pending_flag is not None else None)
