"""
Integration tests for batch/ingest_promote.py (ingestion Stage 4: promotion).

Requires a live PostgreSQL instance with pgvector — see tests/integration/conftest.py.
"""
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import select

from batch.ingest_promote import get_promotable_ids, maybe_complete_bulk, promote
from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services.business_metrics_service import BusinessMetricsService
from Backend.app.services.ingestion_metrics import record_decision, record_proposed
from Backend.app.services.ingestion_service import IngestionService
from repository.ingestion_bulks import IngestionBulkRepository
from tests.integration.conftest import make_bulk
from Storage.models import Image, ProcessEvent, TmpDuplicates

_TIER_B_THRESHOLD = 0.3


async def _make_run(session) -> uuid.UUID:
    return await make_bulk(session, stage="hash_dedup")


async def _make_image(session, status: str, batch_id=None) -> uuid.UUID:
    image = Image(filename=f"{uuid.uuid4()}.jpg", status=status, ingestion_batch_id=batch_id)
    session.add(image)
    await session.flush()
    return image.id


async def _make_pair(session, id1, id2, distance: float, match_source: str = "cross_corpus") -> None:
    session.add(TmpDuplicates(
        image_id1=min(id1, id2), image_id2=max(id1, id2),
        distance=distance, match_source=match_source,
    ))
    await session.flush()


@pytest.mark.asyncio(loop_scope="session")
async def test_get_promotable_ids_excludes_blocked_includes_clear(db_session):
    batch_id = await _make_run(db_session)
    clear = await _make_image(db_session, "pending", batch_id)
    blocked = await _make_image(db_session, "pending", batch_id)
    active = await _make_image(db_session, "active")
    await _make_pair(db_session, blocked, active, distance=0.02)

    repo = IngestionRepository(db_session)
    promotable = await get_promotable_ids(repo, batch_id, _TIER_B_THRESHOLD)

    assert promotable == [clear]


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_flips_status_for_clear_images_only(db_session):
    batch_id = await _make_run(db_session)
    clear = await _make_image(db_session, "pending", batch_id)
    blocked = await _make_image(db_session, "pending", batch_id)
    active = await _make_image(db_session, "active")
    await _make_pair(db_session, blocked, active, distance=0.02)

    promoted = await promote(db_session, batch_id, _TIER_B_THRESHOLD)

    assert promoted == [clear]
    assert (await db_session.get(Image, clear)).status == "active"
    assert (await db_session.get(Image, blocked)).status == "pending"


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_ignores_pairs_already_reviewed(db_session):
    """A cleared-via-Keep pair shouldn't block promotion -- reviewed_at set means resolved,
    not still-actionable."""
    batch_id = await _make_run(db_session)
    pending = await _make_image(db_session, "pending", batch_id)
    active = await _make_image(db_session, "active")
    db_session.add(TmpDuplicates(
        image_id1=min(pending, active), image_id2=max(pending, active),
        distance=0.02, match_source="cross_corpus", tier_a_reviewed_at=datetime.now(timezone.utc),
    ))
    await db_session.flush()

    promoted = await promote(db_session, batch_id, _TIER_B_THRESHOLD)

    assert promoted == [pending]


@pytest.mark.asyncio(loop_scope="session")
async def test_maybe_complete_bulk_marks_completed_when_nothing_pending_remains(db_session):
    bulks = IngestionBulkRepository(db_session)
    batch_id = await _make_run(db_session)
    await _make_image(db_session, "active", batch_id)  # already promoted, nothing pending

    remaining = await maybe_complete_bulk(db_session, bulks, batch_id)

    assert remaining == 0
    bulk = await bulks.get(batch_id)
    assert bulk.status == "completed"
    assert bulk.stage == "promoted"
    assert bulk.completed_at is not None


@pytest.mark.asyncio(loop_scope="session")
async def test_maybe_complete_bulk_leaves_bulk_open_when_pending_remains(db_session):
    bulks = IngestionBulkRepository(db_session)
    batch_id = await _make_run(db_session)
    await _make_image(db_session, "pending", batch_id)

    remaining = await maybe_complete_bulk(db_session, bulks, batch_id)

    assert remaining == 1
    bulk = await bulks.get(batch_id)
    assert bulk.status == "open"
    assert bulk.stage == "hash_dedup"


async def _process_events(session, process, subject):
    rows = await session.execute(select(ProcessEvent.event).where(
        ProcessEvent.process == process, ProcessEvent.subject_id == subject))
    return set(rows.scalars())


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_records_kept_for_proposed_images_nobody_decided(db_session):
    batch_id = await _make_run(db_session)
    undecided = await _make_image(db_session, "pending", batch_id)
    decided = await _make_image(db_session, "pending", batch_id)
    never = await _make_image(db_session, "pending", batch_id)
    await record_proposed(db_session, "tier_a", batch_id, [undecided, decided])
    await record_proposed(db_session, "tier_b", batch_id, [undecided])
    await record_decision(db_session, "tier_a", "kept", decided, batch_id)

    promoted = await promote(db_session, batch_id, _TIER_B_THRESHOLD)

    assert set(promoted) == {undecided, decided, never}
    assert await _process_events(db_session, "ingest_tier_a", undecided) == {"proposed", "kept"}
    assert await _process_events(db_session, "ingest_tier_b", undecided) == {"proposed", "kept"}
    assert await _process_events(db_session, "ingest_tier_a", decided) == {"proposed", "kept"}   # not counted twice
    assert await _process_events(db_session, "ingest_tier_a", never) == set()


@pytest.mark.asyncio(loop_scope="session")
async def test_an_image_released_by_its_partners_rejection_ends_kept_and_the_run_has_nothing_pending(db_session):
    batch_id = await _make_run(db_session)
    x = await _make_image(db_session, "pending", batch_id)
    y = await _make_image(db_session, "pending", batch_id)
    await _make_pair(db_session, x, y, distance=0.02, match_source="in_batch")
    await record_proposed(db_session, "tier_a", batch_id, [x, y])
    with patch("Backend.app.services.ingestion_service.image_store.move_to_rejected"):
        await IngestionService(IngestionRepository(db_session)).resolve(
            "tier_a", [{"image_id": y, "decision": "reject"}])

    promoted = await promote(db_session, batch_id, _TIER_B_THRESHOLD)

    assert promoted == [x]
    assert await _process_events(db_session, "ingest_tier_a", x) == {"proposed", "kept"}
    items = (await BusinessMetricsService(db_session).batch_metrics("ingest_tier_a"))["items"]
    counts = next(i for i in items if i["run_id"] == str(batch_id))["counts"]
    assert counts == {"proposed": 2, "rejected": 1, "kept": 1}


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_images_skips_rows_no_longer_pending_and_reports_only_promoted(db_session):
    """SYN-2: promote works from a snapshot; an image a reviewer rejected in between must not become active."""
    batch_id = await _make_run(db_session)
    still_pending = await _make_image(db_session, "pending", batch_id)
    rejected_meanwhile = await _make_image(db_session, "rejected", batch_id)
    repo = IngestionRepository(db_session)

    promoted = await repo.promote_images([still_pending, rejected_meanwhile])

    assert list(promoted) == [still_pending]
    assert (await db_session.get(Image, rejected_meanwhile)).status == "rejected"
    assert (await db_session.get(Image, still_pending)).status == "active"


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_does_not_record_keeps_for_an_image_rejected_after_the_snapshot(db_session, monkeypatch):
    batch_id = await _make_run(db_session)
    a = await _make_image(db_session, "pending", batch_id)
    b = await _make_image(db_session, "pending", batch_id)

    import batch.ingest_promote as ip
    real_get = ip.get_promotable_ids

    async def snapshot_then_reject(repo, bid, thr):
        ids = await real_get(repo, bid, thr)
        (await db_session.get(Image, b)).status = "rejected"   # reviewer rejects after the snapshot
        await db_session.flush()
        return ids

    monkeypatch.setattr(ip, "get_promotable_ids", snapshot_then_reject)

    promoted = await promote(db_session, batch_id, _TIER_B_THRESHOLD)

    assert promoted == [a]
    assert (await db_session.get(Image, b)).status == "rejected"
