"""The owner's review of pulled contributions (auth A5). Dev only: main.py neither imports nor mounts this router on prod, and its
three routes carry DEV_ONLY verdicts. The caller is the synthetic dev admin.

- `GET /api/admin/contributions?kind=note|flag|upload&user=&state=pending|decided|all&cursor=&limit=` -> `ContributionReviewPage`
  (undecided pending rows first, then the rest, oldest first). An upload item (auth A6) has `imageId` and `imageUrl` null.
- `GET /api/admin/contributions/contributors` -> `ContributionContributor[]` (display names from the pulled users, never emails).
- `POST /api/admin/contributions/{contribution_id}/decide {decision, comment?, finalText?, duplicateOf?}` -> `ContributionReviewItem`.
A refusal is `{"detail": <code>}`: 404 not_found; 409 not_pending, already_decided, image_gone, bad_payload, duplicate_gone,
apply_failed; 422 bad_final_text, too_long, bad_duplicate, bad_comment, bad_cursor. Every answer is `Cache-Control: no-store`.
Privacy: notes, comments and names are untrusted text pulled from prod; they are returned, never logged, and a 422 never echoes the
body (PRIVATE_PREFIXES in Backend/app/error_handlers.py). No metric (D16).
"""
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator, Literal

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.services.contribution_review_service import (
    ContributionReviewError, ContributionReviewService, ReviewEntry, review_service_for,
)
from Backend.app.stage_policy import make_router
from Backend.app.types.generated.contribution_contributor import Schema as ContributionContributor
from Backend.app.types.generated.contribution_decide_request import Schema as ContributionDecideRequest
from Backend.app.types.generated.contribution_review_item import Decision, EarlierDecision, Schema as ContributionReviewItem
from Backend.app.types.generated.contribution_review_page import Schema as ContributionReviewPage
from Storage.db import get_async_db

router = make_router(prefix="/admin/contributions", tags=["admin"])

NO_STORE = {"Cache-Control": "no-store"}
STATUS_BY_CODE = {"not_found": 404, "not_pending": 409, "already_decided": 409, "image_gone": 409, "bad_payload": 409,
                  "duplicate_gone": 409, "apply_failed": 409, "bad_final_text": 422, "too_long": 422, "bad_duplicate": 422,
                  "bad_comment": 422, "bad_cursor": 422}


async def get_review_service(db: AsyncSession = Depends(get_async_db)) -> AsyncGenerator[ContributionReviewService, None]:
    yield review_service_for(db)


def _refuse(error: ContributionReviewError) -> HTTPException:
    return HTTPException(status_code=STATUS_BY_CODE.get(error.code, 409), detail=error.code, headers=NO_STORE)


def _item(entry: ReviewEntry, already_flagged: bool = False) -> ContributionReviewItem:
    row = entry.row
    return ContributionReviewItem(
        id=row.id, kind=row.kind, contributorId=row.user_id, contributorName=row.contributor_name,
        contributorDisabled=row.contributor_status == "disabled", imageId=row.image_id,
        imageUrl=None if row.image_id is None else f"/api/images/{row.image_id}",
        payload=dict(entry.payload) if entry.payload is not None else None, payloadProblem=entry.payload_problem, status=row.status,
        createdAt=row.created_at,
        decision=None if row.decision is None else Decision(result=row.decision, comment=row.decision_comment, decidedAt=row.decided_at),
        earlierDecision=None if row.earlier_result is None else EarlierDecision(result=row.earlier_result,
                                                                                decidedAt=row.earlier_decided_at),
        imageStatus=row.image_status, currentNote=row.current_note, currentlyFlagged=bool(row.currently_flagged),
        alreadyFlagged=already_flagged)


@router.get("", response_model=ContributionReviewPage)
async def list_contributions(response: Response, kind: Literal["note", "flag", "upload"] | None = None, user: uuid.UUID | None = None,
                             state: Literal["pending", "decided", "all"] = "pending", cursor: str | None = None,
                             limit: int = Query(50, ge=1, le=100),
                             service: ContributionReviewService = Depends(get_review_service)):
    response.headers.update(NO_STORE)
    try:
        page = await service.queue(kind, user, state, cursor, limit)
    except ContributionReviewError as error:
        raise _refuse(error) from None
    return ContributionReviewPage(items=[_item(e) for e in page.items], nextCursor=page.next_cursor)


@router.get("/contributors", response_model=list[ContributionContributor])
async def list_contributors(response: Response, service: ContributionReviewService = Depends(get_review_service)):
    response.headers.update(NO_STORE)
    return [ContributionContributor(userId=p.user_id, displayName=p.display_name, disabled=p.disabled, pending=p.pending)
            for p in await service.contributors()]


@router.post("/{contribution_id}/decide", response_model=ContributionReviewItem)
async def decide(contribution_id: uuid.UUID, body: ContributionDecideRequest, response: Response,
                 service: ContributionReviewService = Depends(get_review_service)):
    response.headers.update(NO_STORE)
    try:
        result = await service.decide(contribution_id, body.decision.value, body.comment, body.finalText, body.duplicateOf,
                                      datetime.now(timezone.utc))
    except ContributionReviewError as error:
        raise _refuse(error) from None
    return _item(result.item, result.already_flagged)
