import logging
import mimetypes
import os
import time
import uuid
from datetime import datetime
from typing import Optional, AsyncGenerator, Literal
from urllib.parse import quote

import unicodedata
from fastapi import Depends, HTTPException, Query, Request, Response
from Backend.app.observability.logfiles import log_sampled
from Backend.app.stage_policy import make_router
from pydantic import BaseModel, model_serializer

logger = logging.getLogger(__name__)
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from Storage.db import get_async_db, AsyncSessionLocal
from config.stage import is_prod
from Backend.app.repositories.duplicate_decisions_repository import DuplicateDecisionsRepository
from Backend.app.repositories.image_repository import ImageRepository
from repository.ocr_lemmas import OCRLemmasRepository
from Backend.app.services.abuse import check_search_inputs, current_guest, enforce, guest_page_limit
from Backend.app.services.cache import image_cache_headers, image_etag, no_cache_headers, not_modified
from Backend.app.services.image_ids import malformed_id_is_422
from Backend.app.services.image_service import ImageService
from Backend.app.services.image_store import get_image_path, image_exists
from Backend.app.types.generated.meme import Schema as Meme
from Backend.app.types.generated.memepopularity import Schema as MemePopularity
from Backend.app.types.generated.memepopularityupdate import Schema as MemePopularityUpdate
from Backend.app.types.generated.memeimpressions import Schema as MemeImpressions
from Backend.app.types.generated.memesaves import Schema as MemeSaves
from Backend.app.types.generated.imagedescription import Schema as ImageDescription
from Backend.app.types.generated.trendingmemeitem import Schema as TrendingMemeItem
from Backend.app.types.generated.trendingmemesresponse import Schema as TrendingMemesResponse
from Backend.app.types.generated.memesearchresponse import Schema as MemeSearchResponse
from Backend.app.types.generated.descriptionfeedbackresponse import Schema as DescriptionFeedbackResponse

router = make_router(prefix="/images", tags=["images"])


# Names without a leading underscore on purpose: they become OpenAPI schema names.
class TrendingItemWire(TrendingMemeItem):
    """Wire form of a trending item: the all-time view has no windowGain, so a None one is left out of the
    JSON instead of being sent as null (keeps the all-time response unchanged)."""

    @model_serializer(mode="wrap")
    def _drop_empty_window_gain(self, handler):
        data = handler(self)
        if data.get("windowGain") is None:
            data.pop("windowGain", None)
        return data


class TrendingPageWire(TrendingMemesResponse):
    items: list[TrendingItemWire]


class DuplicatePairModel(BaseModel):
    image_id1: str
    image_id2: str


class DuplicateDismissResponseModel(BaseModel):
    pairs: list[DuplicatePairModel]


class DuplicateUndoDismissRequest(BaseModel):
    pairs: list[DuplicatePairModel]


class DuplicateDismissRequestModel(BaseModel):
    member_ids: list[uuid.UUID] | None = None


class ClusterSimilarityCandidateModel(BaseModel):
    distance: float
    source: Literal["clip", "ocr_text"]


class ClusterSimilarityPairModel(BaseModel):
    image_id1: str
    image_id2: str
    overlap: float | None
    candidates: list[ClusterSimilarityCandidateModel]


class ClusterSimilarityResponseModel(BaseModel):
    pairs: list[ClusterSimilarityPairModel]
    capped: bool


class DescriptionNoteRequest(BaseModel):
    text: str


class DuplicateDecisionItemModel(BaseModel):
    image_id1: str
    filename1: str
    image_id2: str
    filename2: str
    decided_at: datetime


class DuplicateDecisionListResponseModel(BaseModel):
    items: list[DuplicateDecisionItemModel]
    total: int


def metrics_enabled() -> bool:
    from Backend.app.observability import enabled
    return enabled()


def _record_search_total(kind: str, started: float) -> None:
    if metrics_enabled():
        try:
            from Backend.app.observability.metrics import record_search
            record_search(kind, "total", time.perf_counter() - started)
        except Exception:
            pass


# dependencies.py
async def get_image_service(
    db: AsyncSessionLocal = Depends(get_async_db)
) -> AsyncGenerator[ImageService, None]:
    repository = ImageRepository(db)
    decision_repository = DuplicateDecisionsRepository(db)
    ocr_lemmas_repository = OCRLemmasRepository(db)
    service = ImageService(repository, decision_repository, ocr_lemmas_repository)
    try:
        yield service
    finally:
        # Optionally do cleanup if needed
        pass
        # The session will be closed by get_async_db's finally block


@router.get("", response_model=MemeSearchResponse)
async def get_images(
    request: Request,
    response: Response,
    q: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    facets: Optional[str] = None,
    cursor: Optional[str] = None,
    record: bool = True,
    service: ImageService = Depends(get_image_service),
):
    check_search_inputs(q, facets)     # abuse.max_q_chars / max_facets / max_facet_value_chars (422), off on dev
    is_search = bool((q or "").strip() or facets)     # the unfiltered browse feed is not a search
    if is_search and current_guest.get():
        enforce("guest_search", request)     # abuse.guest_search_per_min, on top of the gate's guest read
    response.headers.update(no_cache_headers())
    ua = request.headers.get("user-agent", "")
    started = time.perf_counter()
    try:
        return await service.search(
            q=q, raw_facets=facets, cursor=cursor, limit=guest_page_limit(limit), user_agent=ua, record=record)
    finally:
        if is_search:
            _record_search_total("smart", started)


@router.get("/{image_id}/similar", response_model=MemeSearchResponse)
async def get_similar_images(
    request: Request,
    image_id: str,
    response: Response,
    limit: int = Query(10, ge=1, le=100),
    source: Literal["image", "description", "description_note", "description_all"] = "image",
    record: bool = True,
    service: ImageService = Depends(get_image_service),
):
    # The description sources compare against the whole library without an index (the image source uses one), so for a
    # guest each costs as much as a search: abuse.guest_search_per_min, on top of the gate's guest read.
    if source != "image" and current_guest.get():
        enforce("guest_search", request)
    response.headers.update(no_cache_headers())
    started = time.perf_counter()
    try:
        with malformed_id_is_422(image_id):
            return await service.get_similar(image_id, limit=guest_page_limit(limit), source=source, record=record)
    finally:
        if source == "image":      # the CLIP image-embedding similarity; the description sources are not CLIP
            _record_search_total("clip", started)


@router.get("/{image_id}/descriptions", response_model=list[ImageDescription])
async def get_image_descriptions(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    with malformed_id_is_422(image_id):
        return await service.get_descriptions(image_id)


@router.put("/{image_id}/descriptions/{prompt_key}/approve", response_model=DescriptionFeedbackResponse)
async def approve_description(
    image_id: str,
    prompt_key: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    feedback = await service.approve_description_feedback(image_id, prompt_key)
    return DescriptionFeedbackResponse(feedback=feedback)


@router.put("/{image_id}/descriptions/{prompt_key}/reject", response_model=DescriptionFeedbackResponse)
async def reject_description(
    image_id: str,
    prompt_key: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    feedback = await service.reject_description_feedback(image_id, prompt_key)
    return DescriptionFeedbackResponse(feedback=feedback)


@router.put("/{image_id}/description-note")
async def set_description_note(
    image_id: str,
    body: DescriptionNoteRequest,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    await service.set_description_note(image_id, body.text)


@router.delete("/{image_id}/description-note")
async def delete_description_note(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    await service.clear_description_note(image_id)


@router.get("/meme/{image_id}", response_model=Meme)
async def get_meme(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    with malformed_id_is_422(image_id):
        return await service.get_meme(image_id)


@router.get("/meme/{image_id}/popularity", response_model=MemePopularity)
async def get_meme_popularity(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_popularity(image_id)


@router.put("/meme/{image_id}/popularity", response_model=MemePopularity)
async def set_meme_popularity(
    image_id: str,
    body: MemePopularityUpdate,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.set_popularity(image_id, body.popularity)


@router.post("/meme/{image_id}/saves", status_code=204)
async def record_meme_save(
    request: Request,
    image_id: str,
    searchId: Optional[str] = Query(None, max_length=64),
    service: ImageService = Depends(get_image_service),
):
    enforce("saves", request)          # abuse.saves_per_min: 429 over the limit, off on dev
    await service.record_save(image_id, searchId)
    return Response(status_code=204, headers=no_cache_headers())


@router.get("/meme/{image_id}/saves", response_model=MemeSaves)
async def get_meme_saves(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_saves(image_id)


@router.get("/meme/{image_id}/impressions", response_model=MemeImpressions)
async def get_meme_impressions(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_impressions(image_id)


@router.put("/meme/{image_id}/mark_flagged")
async def mark_flagged(
    image_id: str,
    response: Response,
    reason: str | None = Query(None, max_length=50),
    duplicateOf: str | None = Query(None, max_length=36),
    service: ImageService = Depends(get_image_service),
):
    await service.mark_flagged(image_id, reason, duplicateOf)


@router.put("/meme/{image_id}/unmark_flagged")
async def unmark_flagged(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    await service.unmark_flagged(image_id)

@router.get("/meme/{image_id}/get_flagged", response_model=int)
async def get_flagged(
    image_id: str,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    is_flagged = await service.get_is_flagged(image_id)
    return 1 if is_flagged else 0


# Must be before /{image_id} endpoint
@router.get("/flagged", response_model=MemeSearchResponse)
async def get_flagged_images(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = None,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_flagged(cursor=cursor, limit=limit)


# Must be before /{image_id} endpoint
@router.get("/untagged", response_model=MemeSearchResponse)
async def get_untagged_images(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = None,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_untagged(cursor=cursor, limit=limit)


# Must be before /{image_id} endpoint
@router.get("/trending", response_model=TrendingPageWire)
async def get_trending_images(
    response: Response,
    limit: int = Query(36, ge=1, le=100),
    cursor: Optional[str] = None,
    window: Literal["all", "30d"] = "all",
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_trending(cursor=cursor, limit=guest_page_limit(limit), window=window)


# Must be before /{image_id} endpoint
@router.get("/no-ocr", response_model=MemeSearchResponse)
async def get_no_ocr_images(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = None,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_no_ocr(cursor=cursor, limit=limit)


# Must be before /{image_id} endpoint
@router.get("/duplicates", response_model=MemeSearchResponse)
async def get_duplicate_images(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    threshold: float = Query(0.05, ge=0.0, le=1.0),
    cursor: Optional[str] = None,
    direction: Literal["forward", "backward"] = "forward",
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    return await service.get_duplicates_clustered(cursor=cursor, limit=limit, threshold=threshold, direction=direction)


@router.post("/duplicates/clusters/{cluster_id}/dismiss", response_model=DuplicateDismissResponseModel)
async def dismiss_duplicate_cluster(
    cluster_id: int,
    response: Response,
    body: DuplicateDismissRequestModel | None = None,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    pairs = await service.dismiss_cluster(cluster_id, body.member_ids if body else None)
    return DuplicateDismissResponseModel(
        pairs=[DuplicatePairModel(image_id1=str(a), image_id2=str(b)) for a, b in pairs]
    )


@router.get("/duplicates/clusters/{cluster_id}/similarity", response_model=ClusterSimilarityResponseModel)
async def get_cluster_similarity(
    cluster_id: int,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    details = await service.get_cluster_pair_details(cluster_id)
    return ClusterSimilarityResponseModel(
        pairs=[
            ClusterSimilarityPairModel(
                image_id1=str(pair.image_id1),
                image_id2=str(pair.image_id2),
                overlap=pair.overlap,
                candidates=[
                    ClusterSimilarityCandidateModel(distance=distance, source=source)
                    for distance, source in pair.candidates
                ],
            )
            for pair in details.pairs
        ],
        capped=details.capped,
    )


@router.post("/duplicates/pairs/undo-dismiss")
async def undo_dismiss_duplicates(
    body: DuplicateUndoDismissRequest,
    response: Response,
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    pairs = [(uuid.UUID(p.image_id1), uuid.UUID(p.image_id2)) for p in body.pairs]
    await service.undo_dismiss(pairs)


@router.get("/duplicates/decisions", response_model=DuplicateDecisionListResponseModel)
async def get_duplicate_decisions(
    response: Response,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    service: ImageService = Depends(get_image_service),
):
    response.headers.update(no_cache_headers())
    items, total = await service.list_duplicate_decisions(limit=limit, offset=offset)
    return DuplicateDecisionListResponseModel(
        items=[
            DuplicateDecisionItemModel(
                image_id1=str(row[0]), filename1=row[1],
                image_id2=str(row[2]), filename2=row[3],
                decided_at=row[4],
            )
            for row in items
        ],
        total=total,
    )


def content_disposition(filename: str) -> str:
    # ASCII fallback: strip non-latin chars for older clients
    ascii_fallback = unicodedata.normalize('NFKD', filename)
    ascii_fallback = ascii_fallback.encode('ascii', 'ignore').decode('ascii')

    # RFC 5987 encoded version for full Unicode support
    encoded = quote(filename, encoding='utf-8')

    return f"inline; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def download_name(image_id: str, filename: str) -> str:
    """`<image id><extension>`, the id in its canonical form; "image" for one that is not a UUID. Nothing of the file name
    but its extension."""
    try:
        stem = str(uuid.UUID(image_id))
    except ValueError:
        stem = "image"
    return stem + os.path.splitext(filename)[1].lower()


def _record_image_miss() -> None:
    _record_image_status(404)


def _record_image_status(code: int) -> None:
    """Count an image answer that sends no file."""
    if metrics_enabled():
        try:
            from Backend.app.observability.metrics import record_image
            record_image(code)
        except Exception:
            pass


@router.get("/{image_id}")
async def get_image(image_id: str, request: Request, response: Response,
                    # scope="function": the session is closed, and its connection back in the pool, when this returns
                    # rather than after the whole file has been sent to a possibly slow client.
                    db: AsyncSession = Depends(get_async_db, scope="function")):
    repo = ImageRepository(db)
    with malformed_id_is_422(image_id):
        filename = await repo.get_filename(image_id)

    if not filename:
        log_sampled(logger, "get_image_404:not_in_db", "get_image 404: image not in DB")
        _record_image_miss()
        raise HTTPException(status_code=404, detail="Image not found")

    if not image_exists(filename):
        log_sampled(logger, "get_image_404:file_missing", "get_image 404: image file not on disk")
        _record_image_miss()
        raise HTTPException(status_code=404, detail="Image file missing")

    mime_type, _ = mimetypes.guess_type(filename)

    headers = image_cache_headers()
    # Prod caches expire, so give them something to revalidate with. The hidden and missing checks above come first: a
    # revalidation of a meme that was hidden since is 404, never 304.
    if is_prod():
        try:
            headers["ETag"] = image_etag(os.stat(get_image_path(filename)))
        except OSError:
            pass
        else:
            if not_modified(request.headers.get("if-none-match"), headers["ETag"]):
                _record_image_status(304)
                return Response(status_code=304, headers={**headers, "Access-Control-Allow-Origin": "*"})
    # On prod the download is named by the id: this route is open and cannot tell who asks, and a file name can hold
    # personal details. A signed-in client still gets originalFileName in the meme's JSON.
    cd = content_disposition(download_name(image_id, filename) if is_prod() else filename)
    headers['Content-Disposition'] = cd
    headers['Access-Control-Allow-Origin'] = '*'
    if metrics_enabled():
        try:
            from Backend.app.observability.metrics import timed_file_response
            return timed_file_response(get_image_path(filename), headers)
        except Exception:
            pass
    return FileResponse(
        get_image_path(filename),
        headers=headers,
    )
