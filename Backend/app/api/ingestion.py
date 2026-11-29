from typing import AsyncGenerator, Literal, Optional
from uuid import UUID

from fastapi import Body, Depends, Query
from Backend.app.stage_policy import make_router
from pydantic import BaseModel, constr, field_validator

from Backend.app.types.generated import (
    ingestionbulkmergerequest,
    ingestionbulkstartrequest,
    ingestioncluster,
    ingestionclusterpage,
    ingestionclustermember,
    ingestiontierbcandidate,
    ingestiontierbreviewitem,
    ingestiontierbreviewpage,
)
from Backend.app.types.generated.ingestionbulk import Schema as Bulk
from Backend.app.types.generated.ingestionbulklist import Schema as BulkList
from Backend.app.types.generated.ingestionpendingimage import Schema as PendingImage
from Backend.app.types.generated.runtriggerresponse import Schema as RunTriggerResponse
from Backend.app.types.generated.ingestionresolveresponse import Schema as ResolveResponse
from Backend.app.types.generated.ingestionrunstatus import Schema as RunStatusResponse
from Backend.app.types.generated.ingestionundorejectresponse import Schema as UndoRejectResponse
from Storage.db import AsyncSessionLocal, get_async_db
from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services.admin_batch_service import AdminBatchService
from Backend.app.services.ingestion_service import IngestionService
from repository.batch_runs import BatchRunRepository

router = make_router(prefix="/ingestion", tags=["ingestion"])

Tier = Literal["tier_a", "tier_b"]


# The generated member declares `text_heavy: bool | None = None`, but the wire contract is "false for both a
# not_text_heavy result and an unclassified image" (a boolean, never absent/null). These thin subclasses pin that
# default and re-nest the page models; every other field is inherited, so a schema field added to a generated
# class reaches the response automatically (see tests/test_response_wire_contract.py).
class ClusterMember(ingestionclustermember.Schema):
    text_heavy: bool = False


class Cluster(ingestioncluster.Schema):
    members: list[ClusterMember]


class ClusterPage(ingestionclusterpage.Schema):
    items: list[Cluster]


class TierBCandidate(ingestiontierbcandidate.Schema):
    member: ClusterMember


class TierBReviewItem(ingestiontierbreviewitem.Schema):
    image: ClusterMember
    candidates: list[TierBCandidate]


class TierBReviewPage(ingestiontierbreviewpage.Schema):
    items: list[TierBReviewItem]


class Decision(BaseModel):
    image_id: UUID
    decision: Literal["reject", "keep"]


class ResolveRequest(BaseModel):
    decisions: list[Decision]


class BulkStartRequest(ingestionbulkstartrequest.Schema):
    name: Optional[constr(strip_whitespace=True, max_length=80)] = None

    @field_validator("name")
    @classmethod
    def _blank_is_none(cls, value):
        return value or None


class BulkMergeRequest(ingestionbulkmergerequest.Schema):
    into: UUID


async def get_ingestion_service(
    db: AsyncSessionLocal = Depends(get_async_db),
) -> AsyncGenerator[IngestionService, None]:
    yield IngestionService(IngestionRepository(db))


async def get_admin_trigger_service(
    db: AsyncSessionLocal = Depends(get_async_db),
) -> AsyncGenerator[AdminBatchService, None]:
    yield AdminBatchService(BatchRunRepository(db), db)


@router.get("/bulks", response_model=BulkList)
async def list_bulks(
    include_closed: bool = False,
    service: IngestionService = Depends(get_ingestion_service),
):
    return {"items": await service.list_bulks(include_closed=include_closed)}


@router.post("/bulks", response_model=RunTriggerResponse)
async def start_bulk(
    body: BulkStartRequest = Body(default_factory=BulkStartRequest),
    admin: AdminBatchService = Depends(get_admin_trigger_service),
):
    """Starts `ingest_auto_prep` without a bulk id: it creates the bulk (and keeps none when the inbox is empty).
    Answers the tracked run; the caller refreshes the bulk list afterwards."""
    return await admin.trigger_run("ingest_auto_prep", params={"limit": body.limit, "name": body.name})


@router.get("/bulks/{bulk_id}", response_model=Bulk)
async def get_bulk(bulk_id: UUID, service: IngestionService = Depends(get_ingestion_service)):
    return await service.get_bulk(bulk_id)


@router.post("/bulks/{bulk_id}/merge", response_model=Bulk)
async def merge_bulk(
    bulk_id: UUID, body: BulkMergeRequest, service: IngestionService = Depends(get_ingestion_service),
):
    return await service.merge_bulks(bulk_id, body.into)


# Every endpoint below that works on a bulk takes an optional `bulk_id`: omitted with exactly one open bulk it means
# that bulk; omitted with several open it is 409 `bulk_required`; unknown or no open bulk is 404.
@router.get("/run", response_model=RunStatusResponse)
async def get_run_status(
    bulk_id: Optional[UUID] = None,
    service: IngestionService = Depends(get_ingestion_service),
):
    return await service.get_run_status(batch_id=bulk_id)


@router.get("/pending", response_model=list[PendingImage])
async def list_pending(
    bulk_id: Optional[UUID] = None,
    service: IngestionService = Depends(get_ingestion_service),
):
    return await service.list_pending(batch_id=bulk_id)


@router.get("/clusters/{tier}", response_model=ClusterPage)
async def list_clusters(
    tier: Tier,
    bulk_id: Optional[UUID] = None,
    cursor: Optional[str] = None,
    limit: int = Query(40, ge=1, le=200),
    service: IngestionService = Depends(get_ingestion_service),
):
    return await service.list_clusters(tier, batch_id=bulk_id, cursor=cursor, limit=limit)


@router.get("/review/tier_b", response_model=TierBReviewPage)
async def tier_b_review(
    bulk_id: Optional[UUID] = None,
    cursor: Optional[str] = None,
    limit: int = Query(40, ge=1, le=200),
    service: IngestionService = Depends(get_ingestion_service),
):
    return await service.list_tier_b_review(batch_id=bulk_id, cursor=cursor, limit=limit)


@router.post("/clusters/{tier}/resolve", response_model=ResolveResponse)
async def resolve_cluster(
    tier: Tier,
    body: ResolveRequest,
    bulk_id: Optional[UUID] = None,
    service: IngestionService = Depends(get_ingestion_service),
):
    decisions = [{"image_id": d.image_id, "decision": d.decision} for d in body.decisions]
    return await service.resolve(tier, decisions, batch_id=bulk_id)


@router.post("/images/{image_id}/undo-reject", response_model=UndoRejectResponse)
async def undo_reject(image_id: UUID, service: IngestionService = Depends(get_ingestion_service)):
    return await service.undo_reject(image_id)
