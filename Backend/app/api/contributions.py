"""Contribution routes (auth A4): a contributor suggests a note replacement or a flag on prod and follows their own suggestions.
Every route is CONTRIBUTOR (a contributor or an admin) on prod.

- `POST /api/contributions/notes {imageId, text}` -> 201 `Contribution`; `POST /api/contributions/flags {imageId, reason, comment?,
  duplicateOf?}` -> 201; `POST /api/contributions/{id}/withdraw` -> the withdrawn `Contribution`.
- `GET /api/contributions/mine?kind=&cursor=&limit=` -> `{items, nextCursor}` (each item carries the owner's `decision` when one matches the row's payload hash); `GET /api/contributions/context/{imageId}` ->
  `{note, pendingNote, pendingFlag}` (the live note and the caller's own pending suggestions).
Writes are POST only (the edge refuses PUT, PATCH and DELETE under /api/*). Every answer, errors included, is `Cache-Control: no-store`.
A refusal is `{"detail": <code>}`: 404 not_found; 409 no_change, not_pending (also a withdraw of a row the owner already decided), conflict; 422 bad_reason, bad_duplicate, comment_required,
bad_text, too_long, bad_cursor; 429 daily_cap (the per-client rate limit answers 429 with a Retry-After instead).
- `POST /api/contributions/uploads` (multipart `files`, auth A6) -> the `UploadResponse` of POST /api/uploads; files go to the prod
  contributions inbox (services/contribution_upload_service.py); request-level refusals 409 not_withdrawable (withdraw of an upload),
  413 too_large (body middleware), 422 too_many_files, 429 daily_cap, 503 inbox_unavailable / duplicate_check_unavailable, 507 inbox_full,
  500 inbox_write_failed. The shared validation lives in services/upload_validation.py: the dev-only uploads router is never imported.
On dev the four POSTs answer 409 `contributions_are_made_on_prod` (before validation), `mine` is an empty page (the synthetic admin
has no user id; pulled rows of others are for the A5 review) and `context` answers the live note with no pendings.
Privacy (docs/observability.md): the caller is the actor and only their own rows are ever returned; no note text, comment, id or
name reaches a log line or a metric label. Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller
from Backend.app.contributions import constants
from Backend.app.repositories.contribution_repository import ContributionRepository
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services import abuse
from Backend.app.services.contribution_service import ContributionError, ContributionService
from Backend.app.services.contribution_upload_service import (  # noqa: F401 (count_upload_body_refusal: main.py's body limit)
    ContributionUploadService, count_upload_body_refusal, count_upload_refusal)
from Backend.app.services.upload_validation import UploadedFile, UploadResponse, check_files
from Backend.app.stage_policy import current_caller, make_router
from Backend.app.types.generated.contribution import Decision, Schema as Contribution
from Backend.app.types.generated.contribution_context import Schema as ContributionContext
from Backend.app.types.generated.contribution_flag_request import Schema as ContributionFlagRequest
from Backend.app.types.generated.contribution_note_request import Schema as ContributionNoteRequest
from Backend.app.types.generated.contribution_page import Schema as ContributionPage
from config.stage import is_prod
from repository.hidden_images import HiddenImagesRepository
from Storage.db import get_async_db

router = make_router(prefix="/contributions", tags=["contributions"])

NO_STORE = {"Cache-Control": "no-store"}
STATUS_BY_CODE = {"not_found": 404, "no_change": 409, "not_pending": 409, "conflict": 409, "bad_reason": 422, "bad_duplicate": 422,
                  "comment_required": 422, "bad_text": 422, "too_long": 422, "bad_cursor": 422, "daily_cap": 429,
                  # auth A6: a withdraw of an upload, and the request-level refusals of POST /uploads (never failed[] entries, plan D1)
                  "not_withdrawable": 409, "too_many_files": 422, "inbox_unavailable": 503, "duplicate_check_unavailable": 503,
                  "inbox_full": 507, "inbox_write_failed": 500}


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


def _contribution(row, decision=None, hidden=frozenset()) -> Contribution:
    """`decision` is the owner's decision matched to this row by the repository (id and payload hash), or None. An image
    in `hidden` (#343) keeps its id and gets no picture link."""
    return Contribution(id=row.id, kind=row.kind, imageId=row.image_id,
                        imageUrl=f"/api/images/{row.image_id}" if row.image_id is not None and row.image_id not in hidden else None,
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
    hidden = await HiddenImagesRepository(db).hidden_among([row.image_id] if row.image_id is not None else [])
    return _contribution(row, hidden=hidden)


def _upload_service(db: AsyncSession) -> ContributionUploadService:
    repo, images = ContributionRepository(db), ImageRepository(db)
    return ContributionUploadService(ContributionService(repo, images), repo, images)


@router.post("/uploads", dependencies=[Depends(_writable), Depends(_rate_limit)], response_model=UploadResponse,
             response_model_exclude_none=True)
async def upload_files(response: Response, files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_async_db),
                       caller: Caller = Depends(current_caller)):
    """Auth A6: the answer of POST /api/uploads (`uploaded[]` accepted|duplicate with `contribution_id` on accepted, `failed[]` for a
    permanent problem of one file); every transient refusal is a request-level code (STATUS_BY_CODE)."""
    response.headers.update(NO_STORE)
    if len(files) > constants.upload_max_files():
        count_upload_refusal()
        raise _refuse(ContributionError("too_many_files"))
    candidates, content_types, failed = await check_files(files)
    count_upload_refusal(len(failed))
    try:
        stored = await _upload_service(db).store(caller, _now(), candidates)
    except ContributionError as error:
        raise _refuse(error) from None
    uploaded = [UploadedFile(index=item.candidate.index, original_filename=item.candidate.original_filename, saved_as=item.saved_as,
                             size_bytes=len(item.candidate.data), content_type=content_type, status=item.status,
                             contribution_id=str(item.contribution_id) if item.contribution_id is not None else None)
                for item, content_type in zip(stored, content_types)]
    return UploadResponse(uploaded=uploaded, failed=failed, total_accepted=len(uploaded), total_failed=len(failed))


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
    hidden = await HiddenImagesRepository(db).hidden_among([r.image_id for r, _ in page.items if r.image_id is not None])
    return ContributionPage(items=[_contribution(r, d, hidden) for r, d in page.items], nextCursor=page.next_cursor)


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
