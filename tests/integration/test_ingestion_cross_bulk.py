"""Duplicate discovery compares a bulk's images against the other open bulks (ingestion bulks epic)."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from batch import ingest_find_duplicates
from batch.ingest_find_duplicates import find_batch_duplicates, run_tier
from batch.utils.bulk_lock import acquire_bulk_lock
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.models import Embedding, Image, IngestionBulk
from tests.integration.conftest import make_bulk

_DIM = 512


def _unit_vector(index: int) -> list[float]:
    vec = [0.0] * _DIM
    vec[index] = 1.0
    return vec


def _band_b_vector() -> list[float]:
    """Cosine distance 0.08 from _unit_vector(0): outside Tier A (0.05), inside Tier B (0.12)."""
    vec = [0.0] * _DIM
    vec[0] = 0.92
    vec[1] = (1 - 0.92 ** 2) ** 0.5
    return vec


async def _image(session, status: str, bulk_id=None, vector=None) -> uuid.UUID:
    image = Image(filename=f"{uuid.uuid4()}.jpg", status=status, ingestion_batch_id=bulk_id)
    session.add(image)
    await session.flush()
    if vector is not None:
        await _embed(session, image.id, vector)
    return image.id


async def _embed(session, image_id, vector) -> None:
    session.add(Embedding(image_id=image_id, embedding=vector))
    await session.flush()


async def _pairs(session):
    rows = await session.execute(text("SELECT image_id1, image_id2 FROM tmp_duplicates"))
    return [frozenset((r.image_id1, r.image_id2)) for r in rows]


@pytest.mark.asyncio(loop_scope="session")
async def test_pair_between_two_pending_bulks_is_found_by_the_later_discovery(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    a = await _image(db_session, "pending", bulk_a, _unit_vector(0))
    b = await _image(db_session, "pending", bulk_b)  # no embedding yet

    assert await find_batch_duplicates(db_session, bulk_a, k=20, threshold=0.05) == 0
    assert await _pairs(db_session) == []

    await _embed(db_session, b, _unit_vector(0))
    assert await find_batch_duplicates(db_session, bulk_b, k=20, threshold=0.05) == 1
    assert await _pairs(db_session) == [frozenset((a, b))]


@pytest.mark.asyncio(loop_scope="session")
async def test_pair_found_from_both_sides_is_one_row(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    a = await _image(db_session, "pending", bulk_a, _unit_vector(0))
    b = await _image(db_session, "pending", bulk_b, _unit_vector(0))

    first = await find_batch_duplicates(db_session, bulk_a, k=20, threshold=0.05)
    second = await find_batch_duplicates(db_session, bulk_b, k=20, threshold=0.05)

    assert (first, second) == (1, 0)
    assert await _pairs(db_session) == [frozenset((a, b))]


@pytest.mark.asyncio(loop_scope="session")
async def test_promoted_bulk_is_seen_as_active_by_later_bulk(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    a = await _image(db_session, "pending", bulk_a, _unit_vector(0))
    await db_session.execute(text("UPDATE images SET status = 'active' WHERE id = :id"), {"id": a})
    await IngestionBulkRepository(db_session).complete(bulk_a)
    b = await _image(db_session, "pending", bulk_b, _unit_vector(0))

    assert await find_batch_duplicates(db_session, bulk_b, k=20, threshold=0.05) == 1
    row = (await db_session.execute(text("SELECT image_id1, image_id2, match_source FROM tmp_duplicates"))).one()
    assert {row.image_id1, row.image_id2} == {a, b}
    assert row.match_source == "cross_corpus"


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("closing", ["aborted", "merged"])
async def test_closed_bulk_images_are_not_in_corpus(db_session, closing):
    bulk_a, bulk_b = await make_bulk(db_session, status=closing), await make_bulk(db_session)
    await _image(db_session, "pending", bulk_a, _unit_vector(0))
    await _image(db_session, "pending", bulk_b, _unit_vector(0))

    assert await find_batch_duplicates(db_session, bulk_b, k=20, threshold=0.3) == 0
    assert await _pairs(db_session) == []


@pytest.mark.asyncio(loop_scope="session")
async def test_both_tiers_cross_bulk(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    a = await _image(db_session, "pending", bulk_a, _unit_vector(0))
    b = await _image(db_session, "pending", bulk_b, _band_b_vector())

    bulk, inserted = await run_tier(db_session, "tier_a", 20, 0.05, bulk_b)
    assert (bulk.id, inserted) == (bulk_b, 0)  # 0.08 is outside Tier A
    _, inserted = await run_tier(db_session, "tier_b", 20, 0.12, bulk_b)

    assert inserted == 1
    row = (await db_session.execute(text("SELECT image_id1, image_id2, distance FROM tmp_duplicates"))).one()
    assert {row.image_id1, row.image_id2} == {a, b}
    assert 0.07 < row.distance < 0.09
    assert (await db_session.get(IngestionBulk, bulk_b)).stage == "tier_b_review"


@pytest.mark.asyncio(loop_scope="session")
async def test_discovery_refuses_when_bulk_lock_held(db_engine, db_session):
    bulk_id = await make_bulk(db_session)
    await _image(db_session, "pending", bulk_id, _unit_vector(0))
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, bulk_id) is True

        with pytest.raises(RuntimeError, match="busy"):
            await run_tier(db_session, "tier_a", 20, 0.05, bulk_id)

        await other.rollback()
    assert (await db_session.get(IngestionBulk, bulk_id)).stage == "hash_dedup"


@pytest.mark.asyncio(loop_scope="session")
async def test_stage_advance_uses_refreshed_bulk(db_session, monkeypatch):
    """Another job holding the lock moved the bulk to tier_b_review after our first read: a Tier A
    run must see that (under the lock) and not rewind the stage."""
    bulk_id = await make_bulk(db_session)
    real_lock = ingest_find_duplicates.acquire_bulk_lock

    async def lock_after_concurrent_advance(session, locked_id):
        # raw SQL: the ORM object read by resolve stays stale, as it would across connections
        await session.execute(text("UPDATE ingestion_bulks SET stage = 'tier_b_review' WHERE id = :id"),
                              {"id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_find_duplicates, "acquire_bulk_lock", lock_after_concurrent_advance)

    bulk, _ = await run_tier(db_session, "tier_a", 20, 0.05, bulk_id)

    assert bulk.stage == "tier_b_review"
    assert (await db_session.get(IngestionBulk, bulk_id)).stage == "tier_b_review"


@pytest.mark.asyncio(loop_scope="session")
async def test_discovery_refuses_a_bulk_closed_while_waiting_for_the_lock(db_session, monkeypatch):
    bulk_id = await make_bulk(db_session)
    real_lock = ingest_find_duplicates.acquire_bulk_lock

    async def lock_after_concurrent_close(session, locked_id):
        await session.execute(text("UPDATE ingestion_bulks SET status = 'aborted' WHERE id = :id"),
                              {"id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_find_duplicates, "acquire_bulk_lock", lock_after_concurrent_close)

    with pytest.raises(BulkResolutionError) as err:
        await run_tier(db_session, "tier_a", 20, 0.05, bulk_id)
    assert err.value.code == "not_open"


@pytest.mark.asyncio(loop_scope="session")
async def test_no_open_bulk_keeps_the_legacy_message(db_session):
    with pytest.raises(RuntimeError, match="No ingestion run is currently in progress"):
        await run_tier(db_session, "tier_a", 20, 0.05, None)
