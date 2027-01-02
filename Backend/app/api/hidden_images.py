"""The takedown switch (#343): hide a published meme, unhide it, and list what is hidden. Every route is ADMIN.

- `POST /api/images/meme/{id}/hide {note?}` -> 204; 404 for an image this database does not have. Hiding a hidden one keeps
  the first row. `POST .../unhide` -> 204, also when it was not hidden.
- `GET /api/hidden-images?cursor=&limit=` -> the hidden memes, newest first.
- `GET /api/hidden-images/{id}/image` -> the file of a hidden meme; the only place prod still serves it.
Writes are POST only (the edge refuses PUT, PATCH and DELETE under /api/*). On dev both answer 409
`memes_are_hidden_on_prod`; the list shows the rows pulled from prod. The note is private: never logged.
Design: docs/superpowers/specs/2026-12-30-hide-meme-design.md.
"""
import base64
import json
import mimetypes
import uuid
from datetime import datetime
from typing import Optional

from fastapi import Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller
from Backend.app.services.cursors import cursor_payload, invalid_cursor
from Backend.app.services.image_store import get_image_path, image_exists
from Backend.app.stage_policy import current_caller, make_router
from Backend.app.types.generated.hidden_image import Schema as HiddenImage
from Backend.app.types.generated.hidden_image_page import Schema as HiddenImagePage
from Backend.app.types.generated.hide_image_request import Schema as HideImageRequest
from config.stage import is_prod
from repository.hidden_images import HiddenImagesRepository
from Storage.db import get_async_db

router = make_router(tags=["hidden-images"])

PRIVATE = {"Cache-Control": "private, no-store"}


def _writable() -> None:
    """Dev refuses both writes: memes are hidden on prod. A route dependency, so it answers before anything is validated."""
    if not is_prod():
        raise HTTPException(status_code=409, detail="memes_are_hidden_on_prod")


def _encode_cursor(row) -> str:
    return base64.urlsafe_b64encode(json.dumps({"at": row.hidden_at.isoformat(), "id": str(row.id)}).encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    payload = cursor_payload(cursor)
    try:
        at, ident = datetime.fromisoformat(payload["at"]), uuid.UUID(payload["id"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise invalid_cursor() from None
    if at.tzinfo is None:
        raise invalid_cursor()
    return at, ident


@router.post("/images/meme/{image_id}/hide", dependencies=[Depends(_writable)], status_code=204)
async def hide_image(image_id: uuid.UUID, body: HideImageRequest, db: AsyncSession = Depends(get_async_db),
                     caller: Caller = Depends(current_caller)):
    note = (body.note or "").strip() or None
    if note is not None and "\x00" in note:  # PostgreSQL text cannot hold it
        raise HTTPException(status_code=422, detail="bad_note")
    repo = HiddenImagesRepository(db)
    if not await repo.image_known(image_id):
        raise HTTPException(status_code=404, detail="Image not found")
    await repo.hide(image_id, caller.user_id, note)
    return Response(status_code=204)


@router.post("/images/meme/{image_id}/unhide", dependencies=[Depends(_writable)], status_code=204)
async def unhide_image(image_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                       caller: Caller = Depends(current_caller)):
    await HiddenImagesRepository(db).unhide(image_id, caller.user_id)
    return Response(status_code=204)


@router.get("/hidden-images", response_model=HiddenImagePage)
async def list_hidden(response: Response, cursor: Optional[str] = None, limit: int = Query(50, ge=1, le=100),
                      db: AsyncSession = Depends(get_async_db)):
    response.headers.update(PRIVATE)
    after = _decode_cursor(cursor) if cursor else None
    rows = await HiddenImagesRepository(db).list_hidden(after, limit + 1)
    page = rows[:limit]
    items = [HiddenImage(imageId=row.image_id,
                         imageUrl=f"/api/hidden-images/{row.image_id}/image" if row.filename is not None else None,
                         note=row.note, hiddenAt=row.hidden_at, hiddenBy=row.hidden_by_name) for row in page]
    return HiddenImagePage(items=items, nextCursor=_encode_cursor(page[-1]) if len(rows) > limit else None)


@router.get("/hidden-images/{image_id}/image")
async def hidden_image_file(image_id: uuid.UUID,
                            db: AsyncSession = Depends(get_async_db, scope="function")):
    filename = await HiddenImagesRepository(db).filename_of_hidden(image_id)
    if not filename or not image_exists(filename):
        raise HTTPException(status_code=404, detail="Image not found")
    mime_type, _ = mimetypes.guess_type(filename)
    return FileResponse(get_image_path(filename), headers=dict(PRIVATE), media_type=mime_type)
