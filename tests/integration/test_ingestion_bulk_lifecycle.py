"""Review, promote, text filter and abort per ingestion bulk (ingestion bulks epic, task 6).

Requires a live PostgreSQL instance with pgvector -- see tests/integration/conftest.py.
"""
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from batch import ingest_promote
from batch.ingest_abort import abort_bulk
from batch.ingest_promote import get_promotable_ids, promote_bulk
from batch.ingest_text_filter import PlanMismatch, apply_plan, build_plan, undo
from batch.utils.bulk_lock import acquire_bulk_lock
from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services.ingestion_service import IngestionService
from repository.ingestion_bulks import BulkResolutionError
from Storage.models import Image, IngestionBulk, OCRLemma, TmpDuplicates
from tests.integration.conftest import make_bulk

_TIER_B_THRESHOLD = 0.3
_TIER_A_DISTANCE = 0.02
_TIER_B_DISTANCE = 0.08


async def _image(session, status, bulk_id=None, filename=None, lemma_prefix=None, lemmas=4) -> uuid.UUID:
    image = Image(filename=filename or f"{uuid.uuid4()}.jpg", status=status, ingestion_batch_id=bulk_id)
    session.add(image)
    await session.flush()
    if lemma_prefix:
        for i in range(lemmas):
            session.add(OCRLemma(image_id=image.id, lemma=f"{lemma_prefix}{i}"))
        await session.flush()
    return image.id


async def _pair(session, a, b, distance, **extra) -> uuid.UUID:
    row = TmpDuplicates(image_id1=min(a, b), image_id2=max(a, b), distance=distance,
                        match_source="cross_corpus", **extra)
    session.add(row)
    await session.flush()
    return row.id


def _service(session) -> IngestionService:
    return IngestionService(IngestionRepository(session))


def _cluster_member_ids(page) -> set[str]:
    return {m["image_id"] for item in page["items"] for m in item["members"]}


async def _bulk_row(session, bulk_id) -> IngestionBulk:
    await session.refresh(await session.get(IngestionBulk, bulk_id))
    return await session.get(IngestionBulk, bulk_id)


# -- review of a pair split across two bulks ---------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_cross_bulk_pair_shows_in_both_reviews_and_one_decision_settles_it(db_session):
    bulk_a = await make_bulk(db_session, stage="tier_a_review")
    bulk_b = await make_bulk(db_session, stage="tier_a_review")
    a1, b1 = await _image(db_session, "pending", bulk_a), await _image(db_session, "pending", bulk_b)
    a2, b2 = await _image(db_session, "pending", bulk_a), await _image(db_session, "pending", bulk_b)
    await _pair(db_session, a1, b1, _TIER_A_DISTANCE)
    await _pair(db_session, a2, b2, _TIER_B_DISTANCE)
    service = _service(db_session)

    # Tier A band: both bulks see the pair, whichever side is the other bulk's image.
    for bulk in (bulk_a, bulk_b):
        page = await service.list_clusters("tier_a", batch_id=bulk)
        assert _cluster_member_ids(page) == {str(a1), str(b1)}
    # Tier B band: each bulk lists its own image as the subject, with the other bulk's image as the candidate.
    page_a = await service.list_tier_b_review(batch_id=bulk_a)
    page_b = await service.list_tier_b_review(batch_id=bulk_b)
    assert [i["image"]["image_id"] for i in page_a["items"]] == [str(a2)]
    assert [c["member"]["image_id"] for c in page_a["items"][0]["candidates"]] == [str(b2)]
    assert [i["image"]["image_id"] for i in page_b["items"]] == [str(b2)]
    assert [c["member"]["image_id"] for c in page_b["items"][0]["candidates"]] == [str(a2)]

    # One decision from bulk A's reviewer settles the pair for bulk B too (the pair row carries the settlement).
    result = await service.resolve("tier_a", [{"image_id": a1, "decision": "keep"}], batch_id=bulk_a)
    assert result["kept"] == [str(a1)]
    assert (await service.list_clusters("tier_a", batch_id=bulk_b))["items"] == []
    assert (await service.list_clusters("tier_a", batch_id=bulk_a))["items"] == []
    result = await service.resolve("tier_b", [{"image_id": b2, "decision": "keep"}], batch_id=bulk_b)
    assert result["kept"] == [str(b2)]
    assert (await service.list_tier_b_review(batch_id=bulk_a))["items"] == []
    assert (await service.list_tier_b_review(batch_id=bulk_b))["items"] == []
    repo = IngestionRepository(db_session)
    assert set(await get_promotable_ids(repo, bulk_a, _TIER_B_THRESHOLD)) == {a1, a2}
    assert set(await get_promotable_ids(repo, bulk_b, _TIER_B_THRESHOLD)) == {b1, b2}


@pytest.mark.asyncio(loop_scope="session")
async def test_rejecting_the_other_bulks_image_in_a_cross_bulk_pair_frees_both(db_session):
    bulk_a, bulk_b = await make_bulk(db_session, stage="tier_a_review"), await make_bulk(db_session, stage="tier_a_review")
    a, b = await _image(db_session, "pending", bulk_a), await _image(db_session, "pending", bulk_b)
    await _pair(db_session, a, b, _TIER_A_DISTANCE)

    with patch("Backend.app.services.ingestion_service.image_store.move_to_rejected"):
        result = await _service(db_session).resolve(
            "tier_a", [{"image_id": b, "decision": "reject"}], batch_id=bulk_a)

    assert result["rejected"] == [str(b)]
    assert (await db_session.get(Image, b)).status == "rejected"
    assert await get_promotable_ids(IngestionRepository(db_session), bulk_a, _TIER_B_THRESHOLD) == [a]


@pytest.mark.asyncio(loop_scope="session")
async def test_bulk_with_cross_bulk_unresolved_pair_cannot_promote_the_image(db_session):
    bulk_a, bulk_b = await make_bulk(db_session, stage="tier_b_review"), await make_bulk(db_session, stage="tier_a_review")
    blocked_a = await _image(db_session, "pending", bulk_a)
    free_a = await _image(db_session, "pending", bulk_a)
    b = await _image(db_session, "pending", bulk_b)
    await _pair(db_session, blocked_a, b, _TIER_B_DISTANCE)  # a Tier B pair, though bulk B is only at Tier A

    promoted, remaining = await promote_bulk(db_session, bulk_a, _TIER_B_THRESHOLD)
    assert promoted == [free_a] and remaining == 1
    assert (await db_session.get(Image, blocked_a)).status == "pending"
    assert (await _bulk_row(db_session, bulk_a)).status == "open"
    # the other bulk's image is held back by the same pair (and bulk B, only at Tier A, cannot be promoted at all yet)
    assert await get_promotable_ids(IngestionRepository(db_session), bulk_b, _TIER_B_THRESHOLD) == []
    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, bulk_b, _TIER_B_THRESHOLD)
    assert err.value.code == "not_ready"


# -- promote completes the bulk ----------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_completes_bulk_when_all_rejected(db_session):
    bulk_id = await make_bulk(db_session, stage="tier_b_review")
    await _image(db_session, "rejected", bulk_id)

    promoted, remaining = await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)

    assert (promoted, remaining) == ([], 0)
    bulk = await _bulk_row(db_session, bulk_id)
    assert (bulk.status, bulk.stage) == ("completed", "promoted")
    assert bulk.completed_at is not None


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_completes_the_bulk_once_nothing_is_pending_and_leaves_other_bulks(db_session):
    bulk_a, bulk_b = await make_bulk(db_session, stage="tier_b_review"), await make_bulk(db_session, stage="tier_b_review")
    a = await _image(db_session, "pending", bulk_a)
    b = await _image(db_session, "pending", bulk_b)

    promoted, remaining = await promote_bulk(db_session, bulk_a, _TIER_B_THRESHOLD)

    assert (promoted, remaining) == ([a], 0)
    assert (await _bulk_row(db_session, bulk_a)).status == "completed"
    assert (await db_session.get(Image, b)).status == "pending"
    assert (await _bulk_row(db_session, bulk_b)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_with_two_open_bulks_needs_the_id_and_refuses_a_closed_bulk(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    closed = await make_bulk(db_session, status="completed")
    await _image(db_session, "pending", bulk_a)

    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, None, _TIER_B_THRESHOLD)
    assert err.value.code == "bulk_required"
    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, closed, _TIER_B_THRESHOLD)
    assert err.value.code == "not_open"
    assert (await db_session.get(Image, (await db_session.execute(
        select(Image.id).where(Image.ingestion_batch_id == bulk_a))).scalar_one())).status == "pending"


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_refuses_a_bulk_closed_while_waiting_for_the_lock(db_session, monkeypatch):
    bulk_id = await make_bulk(db_session)
    real_lock = ingest_promote.acquire_bulk_lock

    async def lock_after_concurrent_close(session, locked_id):
        await session.execute(text("UPDATE ingestion_bulks SET status = 'aborted' WHERE id = :id"), {"id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_promote, "acquire_bulk_lock", lock_after_concurrent_close)

    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)
    assert err.value.code == "not_open"


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("stage", ["hash_dedup", "format_validation", "tier_a_review"])
async def test_promote_is_refused_before_tier_b_discovery(db_session, stage):
    """Before Tier B discovery only the Tier A band (< 0.05) has pairs: promoting then would make every image without
    a Tier A pair active with no Tier B review."""
    bulk_id = await make_bulk(db_session, stage=stage)
    image = await _image(db_session, "pending", bulk_id)

    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)

    assert err.value.code == "not_ready"
    assert "Tier B" in str(err.value)
    assert (await db_session.get(Image, image)).status == "pending"
    bulk = await _bulk_row(db_session, bulk_id)
    assert (bulk.status, bulk.stage) == ("open", stage)


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("stage", ["tier_b_review", "promoted"])
async def test_promote_is_allowed_at_tier_b_review_and_again_after_a_partial_promote(db_session, stage):
    bulk_id = await make_bulk(db_session, stage=stage)
    image = await _image(db_session, "pending", bulk_id)

    promoted, remaining = await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)

    assert (promoted, remaining) == ([image], 0)
    assert (await _bulk_row(db_session, bulk_id)).status == "completed"


@pytest.mark.asyncio(loop_scope="session")
async def test_promote_rechecks_the_stage_under_the_lock(db_session, monkeypatch):
    """The stage read before the lock wait is not trusted (here it looks promotable but is not any more)."""
    bulk_id = await make_bulk(db_session, stage="tier_b_review")
    real_lock = ingest_promote.acquire_bulk_lock

    async def lock_after_concurrent_change(session, locked_id):
        await session.execute(text("UPDATE ingestion_bulks SET stage = 'tier_a_review' WHERE id = :id"), {"id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_promote, "acquire_bulk_lock", lock_after_concurrent_change)

    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)
    assert err.value.code == "not_ready"


# -- abort ---------------------------------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_leaves_other_bulk_images_files_and_their_pairs(db_session, tmp_path):
    base_path, inbox = tmp_path / "base", tmp_path / "inbox"
    (base_path / "rejected").mkdir(parents=True)
    inbox.mkdir()
    for name in ("a_pending.jpg", "b_pending.jpg", "a_promoted.jpg"):
        (base_path / name).write_bytes(b"x")
    (base_path / "rejected" / "a_rejected.jpg").write_bytes(b"x")
    bulk_a = await make_bulk(db_session, stage="tier_a_review")
    bulk_b = await make_bulk(db_session, stage="tier_a_review")
    a_pending = await _image(db_session, "pending", bulk_a, "a_pending.jpg")
    a_rejected = await _image(db_session, "rejected", bulk_a, "a_rejected.jpg")
    a_promoted = await _image(db_session, "active", bulk_a, "a_promoted.jpg")
    b_pending = await _image(db_session, "pending", bulk_b, "b_pending.jpg")
    active = await _image(db_session, "active")
    cross_pair = await _pair(db_session, a_pending, b_pending, _TIER_A_DISTANCE)
    other_pair = await _pair(db_session, b_pending, active, _TIER_A_DISTANCE)

    bulk, metrics = await abort_bulk(db_session, str(inbox), str(base_path), bulk_a)

    assert bulk.id == bulk_a
    assert metrics.counters_dict() == {"moved_back": 2, "unregistered": 2}
    assert (inbox / "a_pending.jpg").exists() and (inbox / "a_rejected.jpg").exists()
    assert (base_path / "b_pending.jpg").exists() and not (inbox / "b_pending.jpg").exists()
    assert (base_path / "a_promoted.jpg").exists()
    assert await db_session.get(Image, a_pending) is None and await db_session.get(Image, a_rejected) is None
    assert await db_session.get(Image, a_promoted) is not None
    assert (await db_session.get(Image, b_pending)).status == "pending"
    assert await db_session.get(TmpDuplicates, cross_pair) is None  # cascaded with the aborted image
    assert await db_session.get(TmpDuplicates, other_pair) is not None
    aborted = await _bulk_row(db_session, bulk_a)
    assert aborted.status == "aborted" and aborted.completed_at is not None
    assert "abort" in aborted.stats["abort_note"]
    assert (await _bulk_row(db_session, bulk_b)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_with_two_open_bulks_needs_the_id(db_session, tmp_path):
    await make_bulk(db_session), await make_bulk(db_session)
    with pytest.raises(BulkResolutionError) as err:
        await abort_bulk(db_session, str(tmp_path), str(tmp_path), None)
    assert err.value.code == "bulk_required"


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_refuses_a_bulk_that_is_not_open(db_session, tmp_path):
    closed = await make_bulk(db_session, status="completed")
    with pytest.raises(BulkResolutionError) as err:
        await abort_bulk(db_session, str(tmp_path), str(tmp_path), closed)
    assert err.value.code == "not_open"
    assert (await _bulk_row(db_session, closed)).status == "completed"


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_and_promote_refuse_while_bulk_lock_held(db_engine, db_session, tmp_path):
    bulk_id = await make_bulk(db_session, stage="tier_b_review")
    image = await _image(db_session, "pending", bulk_id, "held.jpg")
    (tmp_path / "held.jpg").write_bytes(b"x")
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, bulk_id) is True

        with pytest.raises(RuntimeError, match="busy"):
            await promote_bulk(db_session, bulk_id, _TIER_B_THRESHOLD)
        with pytest.raises(RuntimeError, match="busy"):
            await abort_bulk(db_session, str(tmp_path / "inbox"), str(tmp_path), bulk_id)

        await other.rollback()
    assert (await db_session.get(Image, image)).status == "pending"
    assert (tmp_path / "held.jpg").exists()
    assert (await _bulk_row(db_session, bulk_id)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_refuses_while_hash_dedup_holds_the_run_lock(db_engine, db_session, tmp_path):
    """A start lists and hashes the inbox under the run lock; files an abort moves back meanwhile would be hashed
    against rows the abort is about to delete, and end up in duplicates/ with no image row."""
    from batch.ingest_hash_dedup import acquire_run_lock

    bulk_id = await make_bulk(db_session, stage="tier_a_review")
    image = await _image(db_session, "pending", bulk_id, "held.jpg")
    (tmp_path / "held.jpg").write_bytes(b"x")
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_run_lock(other) is True

        with pytest.raises(RuntimeError, match="busy"):
            await abort_bulk(db_session, str(tmp_path / "inbox"), str(tmp_path), bulk_id)

        await other.rollback()
    assert (await db_session.get(Image, image)).status == "pending"
    assert (tmp_path / "held.jpg").exists()
    assert (await _bulk_row(db_session, bulk_id)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_refuses_while_a_tracked_job_runs_on_the_bulk(db_session, tmp_path):
    """An Admin prep's children (embeddings, OCR) do not take the bulk lock; the attached run is what shows them."""
    from repository.batch_runs import BatchRunRepository

    bulk_id = await make_bulk(db_session, stage="format_validation")
    image = await _image(db_session, "pending", bulk_id, "held.jpg")
    (tmp_path / "held.jpg").write_bytes(b"x")
    await BatchRunRepository(db_session).create_run(kind="ingestion_auto_prep", trigger="manual", bulk_id=bulk_id)

    with pytest.raises(RuntimeError, match="job is running"):
        await abort_bulk(db_session, str(tmp_path / "inbox"), str(tmp_path), bulk_id)

    assert (await db_session.get(Image, image)).status == "pending"
    assert (tmp_path / "held.jpg").exists()
    assert (await _bulk_row(db_session, bulk_id)).status == "open"


# -- text filter ----------------------------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_text_filter_plan_is_per_bulk_and_undo_reopens_for_both(db_session):
    bulk_a, bulk_b = await make_bulk(db_session, stage="tier_b_review"), await make_bulk(db_session, stage="tier_b_review")
    a = await _image(db_session, "pending", bulk_a, lemma_prefix="a")
    b = await _image(db_session, "pending", bulk_b, lemma_prefix="b")      # different words: eligible
    a_only = await _image(db_session, "pending", bulk_a, lemma_prefix="c")
    active = await _image(db_session, "active", None, lemma_prefix="d")    # different words: eligible
    cross = await _pair(db_session, a, b, _TIER_B_DISTANCE)
    only_a = await _pair(db_session, a_only, active, _TIER_B_DISTANCE)

    plan_a = await build_plan(db_session, bulk_a)
    plan_b = await build_plan(db_session, bulk_b)

    assert plan_a.batch_id == bulk_a and plan_b.batch_id == bulk_b
    assert {p.pair_id for p in plan_a.pairs} == {cross, only_a}
    assert {p.pair_id for p in plan_b.pairs} == {cross}
    assert plan_a.hash != plan_b.hash
    run = uuid.uuid4()

    assert await apply_plan(db_session, run, plan_a.hash, bulk_a) == 2

    # the settlement is on the pair row: bulk B no longer sees the pair, and its old plan hash is refused
    assert (await build_plan(db_session, bulk_b)).pairs == []
    assert (await _service(db_session).list_tier_b_review(batch_id=bulk_b))["items"] == []
    with pytest.raises(PlanMismatch):
        await apply_plan(db_session, uuid.uuid4(), plan_b.hash, bulk_b)

    assert await undo(db_session, run) == 2

    db_session.expire_all()
    assert {p.pair_id for p in (await build_plan(db_session, bulk_b)).pairs} == {cross}
    assert (await build_plan(db_session, bulk_b)).hash == plan_b.hash
    assert (await build_plan(db_session, bulk_a)).hash == plan_a.hash
    assert [i["image"]["image_id"] for i in (await _service(db_session).list_tier_b_review(batch_id=bulk_b))["items"]] \
        == [str(b)]


@pytest.mark.asyncio(loop_scope="session")
async def test_text_filter_needs_a_bulk_id_when_two_are_open_and_a_lock_when_applying(db_engine, db_session):
    bulk_a, bulk_b = await make_bulk(db_session, stage="tier_b_review"), await make_bulk(db_session, stage="tier_b_review")
    with pytest.raises(BulkResolutionError) as err:
        await build_plan(db_session)
    assert err.value.code == "bulk_required"
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, bulk_a) is True
        with pytest.raises(RuntimeError, match="busy"):
            await build_plan(db_session, bulk_a)
        assert (await build_plan(db_session, bulk_b)).pairs == []  # another bulk is not blocked
        await other.rollback()
