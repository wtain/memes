import logging
import os
from datetime import datetime, timezone
from typing import AsyncGenerator

from fastapi import Depends, Query, Response
from Backend.app.auth.roles import Caller
from Backend.app.auth import web_flow
from Backend.app.stage_policy import (
    DEV_ONLY,
    MIN_ROLE,
    anonymous_access,
    current_caller,
    effective_verdict,
    make_router,
    verdict_for,
)
from Backend.app.types.generated.capabilitiesauth import Schema as CapabilitiesAuth
from Backend.app.types.generated.capabilitiesfeatures import Schema as CapabilitiesFeatures
from Backend.app.types.generated.capabilitiesresponse import Schema as CapabilitiesResponse
from config.settings import settings
from config.stage import is_prod
from parse.config import load_config
from pydantic import BaseModel, ValidationError

from Storage.db import AsyncSessionLocal, get_async_db
from Backend.app.repositories.diagnostics_repository import DiagnosticsRepository
from Backend.app.services.statistics_snapshot_service import (
    CORPUS_SNAPSHOT,
    SNAPSHOT_MAX_AGE,
    refresh_corpus_snapshot,
)
from repository.statistics_snapshots import StatisticsSnapshotsRepository

logger = logging.getLogger(__name__)

router = make_router(prefix="/diagnostics", tags=["diagnostics"])


class HealthResponse(BaseModel):
    backend: bool
    database: bool


class MemeStats(BaseModel):
    total: int
    pending: int
    rejected: int
    with_embeddings: int
    with_ocr: int
    with_tags: int
    without_tags: int
    with_descriptions: int
    with_concept_tags: int
    flagged: int
    duplicate_clusters: int
    ocr_missing_text_heavy_classification: int
    text_heavy_missing_embeddings: int
    embeddings_missing_lemmas: int


class ContentStats(BaseModel):
    ocr_texts: int
    tags: int
    tag_keys: int
    tag_values: int
    concepts: int
    concept_image_sets: int
    concept_images: int
    descriptions_approved: int
    descriptions_rejected: int
    descriptions_feedback_total: int


class TrendsStats(BaseModel):
    runs: int
    trend_sources: int


class ComicsStats(BaseModel):
    draft: int
    built: int
    panelsKept: int
    panelsRetired: int
    builtUnprocessed: int


class StatisticsResponse(BaseModel):
    memes: MemeStats
    content: ContentStats
    trends: TrendsStats
    comics: ComicsStats
    computed_at: datetime | None = None


async def get_diagnostics_repo(
    db: AsyncSessionLocal = Depends(get_async_db),
) -> AsyncGenerator[DiagnosticsRepository, None]:
    try:
        yield DiagnosticsRepository(db)
    finally:
        pass


async def get_statistics_snapshots_repo(
    db: AsyncSessionLocal = Depends(get_async_db),
) -> AsyncGenerator[StatisticsSnapshotsRepository, None]:
    yield StatisticsSnapshotsRepository(db)


@router.get("/health", response_model=HealthResponse)
async def health(repo: DiagnosticsRepository = Depends(get_diagnostics_repo)):
    db_ok = await repo.check_database()
    return HealthResponse(backend=True, database=db_ok)


# Feature flag -> the (method, full path) routes that have to be served for the feature to exist. On dev every route
# is served; on prod a feature is on only if no route of it is DEV_ONLY (whatever role the routes need).
_FEATURE_ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "concepts": (("GET", "/api/concepts"),),
    "trends": (("GET", "/api/trends/history"),),
    "comics": (("GET", "/api/comics"),),
    "ratings": (("GET", "/api/meme-from-text/ratings"),),
    "statistics": (("GET", "/api/diagnostics/statistics"),),
    # Auth A6 (plan D20): the contributor upload route. On dev every route is served, so the dev page (which posts to the dev-only
    # /api/uploads) still sees true; on prod only a contributor or an admin does.
    "uploads": (("POST", "/api/contributions/uploads"),),
    "history": (("GET", "/api/history"),),
    "admin": (("GET", "/api/admin/batches/runs"),),
    # Routes of later auth phases (A4, A2): without a verdict a route counts as not served, so both are false until then.
    "contribute": (("POST", "/api/contributions/notes"),),
    "managePeople": (("GET", "/api/people/users"),),
    "hiddenMemes": (("GET", "/api/hidden-images"),),
}


def _feature_served(routes: tuple[tuple[str, str], ...], caller: Caller) -> bool:
    """Dev: always. Prod: every route has a verdict, none is DEV_ONLY, and the caller's role reaches each one."""
    if not is_prod():
        return True
    for method, path in routes:
        verdict = verdict_for(method, path)
        if verdict is None or verdict == DEV_ONLY or caller.role < MIN_ROLE[effective_verdict(verdict)]:
            return False
    return True


def _meme_from_text_available(caller: Caller) -> bool:
    """True only when a query parser is configured (parse.model); pure, it does not build or register the parser."""
    try:
        return load_config(settings.get) is not None and _feature_served((("POST", "/api/meme-from-text/search"),), caller)
    except Exception:
        return False


def _auth_capabilities() -> CapabilitiesAuth:
    """How a client signs in. Dev enforces nothing: no Google client to offer, everything browsable. On prod the web client id
    (the audience the Android app asks Google for; null when unset or the staging placeholder); anonymousAccess is `closed` also with
    auth.anonymous_access: guest, because installed Android builds read any other value as "no sign-in needed";
    guestAccess carries that mode."""
    if not is_prod():
        return CapabilitiesAuth(googleWebClientId=None, anonymousAccess="browse", guestAccess=False)
    return CapabilitiesAuth(
        googleWebClientId=web_flow.client_id() or None, anonymousAccess="closed", guestAccess=anonymous_access() == "guest")


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def capabilities(response: Response, caller: Caller = Depends(current_caller)):
    """What this backend serves to this caller. Public; deliberately no revision, schema head or git SHA (see backend_api.md)."""
    response.headers["Cache-Control"] = "private, no-store"   # varies with the cookie
    features = {"memeFromText": _meme_from_text_available(caller)}
    features.update({name: _feature_served(routes, caller) for name, routes in _FEATURE_ROUTES.items()})
    return CapabilitiesResponse(
        stage="prod" if is_prod() else "dev",
        environment=os.environ.get("APP_ENV", "general"),
        features=CapabilitiesFeatures(**features),
        auth=_auth_capabilities(),
        role=caller.role.name.lower(),
    )


@router.get("/statistics", response_model=StatisticsResponse)
async def statistics(
    live: bool = Query(
        False,
        description="Compute on the fly instead of serving the stored snapshot; the result is "
                    "also stored as the new snapshot.",
    ),
    diagnostics_repo: DiagnosticsRepository = Depends(get_diagnostics_repo),
    snapshots_repo: StatisticsSnapshotsRepository = Depends(get_statistics_snapshots_repo),
):
    """Serves the precomputed snapshot (see batch/build_statistics.py). Falls back to a live
    compute-and-store when there is no snapshot yet, the snapshot is older than
    SNAPSHOT_MAX_AGE (so a deployment without a running scheduler stays bounded), or the
    stored payload no longer matches the response shape (e.g. written before a stat field
    was added).

    live=true skips the snapshot entirely: it computes on the fly, stores the result as the
    new snapshot (write-through, so every live request also refreshes what plain requests
    serve) and returns it. The statistics page uses this to replace the instantly-shown
    snapshot with current numbers."""
    if not live:
        snapshot = await snapshots_repo.get(CORPUS_SNAPSHOT)
        if snapshot is not None and datetime.now(timezone.utc) - snapshot.computed_at <= SNAPSHOT_MAX_AGE:
            try:
                return StatisticsResponse(**snapshot.payload, computed_at=snapshot.computed_at)
            except ValidationError:
                # fall through to a fresh compute, which also overwrites the unusable row
                logger.warning(
                    "Stored statistics snapshot no longer matches the response shape; recomputed live"
                )
    result = await refresh_corpus_snapshot(diagnostics_repo, snapshots_repo)
    return StatisticsResponse(**result.payload, computed_at=result.computed_at)