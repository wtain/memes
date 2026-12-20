import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from batch.utils.bulk_lock import acquire_bulk_lock
from repository.batch_runs import BatchAlreadyRunningError, BatchRunRepository
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.models import Image, IngestionBulk, TmpDuplicates
from tests.integration.conftest import make_bulk


async def _code(coro) -> str:
    with pytest.raises(BulkResolutionError) as exc:
        await coro
    return exc.value.code


@pytest.mark.asyncio(loop_scope="session")
async def test_create_default_name_counts_the_days_bulks(db_session):
    repo = IngestionBulkRepository(db_session)
    first = await repo.create(None)
    second = await repo.create(None)
    named = await repo.create("mine")
    assert first.stage == "hash_dedup" and first.status == "open"
    assert first.name.startswith("bulk-") and first.name.endswith("-1")
    assert second.name.endswith("-2")
    assert named.name == "mine"


@pytest.mark.asyncio(loop_scope="session")
async def test_create_adds_companion_batch_run_with_same_id(db_session):
    from Storage.models import BatchRun

    bulk = await IngestionBulkRepository(db_session).create("with-run")

    run = await db_session.get(BatchRun, bulk.id)
    assert run is not None
    assert run.kind == "ingestion_bulk" and run.status == "completed" and run.completed_at is not None
    runs = BatchRunRepository(db_session)
    assert await runs.get_active_run(kind="ingestion") is None
    assert await runs.get_active_run(kind="ingestion_bulk") is None


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_single_open_bulk_by_default(db_session):
    repo = IngestionBulkRepository(db_session)
    bulk = await repo.create("only")
    await make_bulk(db_session, status="completed")
    assert (await repo.resolve(None)).id == bulk.id
    assert (await repo.resolve(bulk.id)).id == bulk.id


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_no_open_bulk(db_session):
    repo = IngestionBulkRepository(db_session)
    await make_bulk(db_session, status="aborted")
    assert await _code(repo.resolve(None)) == "no_open_bulk"


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_with_two_open_bulks_requires_id(db_session):
    repo = IngestionBulkRepository(db_session)
    await repo.create("a")
    await repo.create("b")
    assert await _code(repo.resolve(None)) == "bulk_required"


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_rejects_closed_and_unknown_bulk(db_session):
    repo = IngestionBulkRepository(db_session)
    closed = await make_bulk(db_session, status="completed")
    assert await _code(repo.resolve(closed)) == "not_open"
    assert await _code(repo.resolve(uuid.uuid4())) == "unknown_bulk"


@pytest.mark.asyncio(loop_scope="session")
async def test_set_stage_never_rewinds(db_session):
    repo = IngestionBulkRepository(db_session)
    bulk = await repo.create("s")
    assert await repo.set_stage(bulk.id, "tier_a_review") is True
    assert await repo.set_stage(bulk.id, "format_validation") is False
    assert await repo.set_stage(bulk.id, "tier_a_review") is False
    assert (await repo.get(bulk.id)).stage == "tier_a_review"
    assert await repo.set_stage(bulk.id, "promoted") is True


@pytest.mark.asyncio(loop_scope="session")
async def test_add_stats_sums_counters(db_session):
    repo = IngestionBulkRepository(db_session)
    bulk = await repo.create("st")
    await repo.add_stats(bulk.id, {"registered": 3, "ratio": 0.5, "note": "a"})
    await repo.add_stats(bulk.id, {"registered": 4, "ratio": 0.25, "note": "b", "new": 1})
    stats = (await repo.get(bulk.id)).stats
    assert stats == {"registered": 7, "ratio": 0.75, "note": "b", "new": 1}


@pytest.mark.asyncio(loop_scope="session")
async def test_set_stats_overwrites_and_removes_keys(db_session):
    repo = IngestionBulkRepository(db_session)
    bulk = await repo.create("st2")
    await repo.add_stats(bulk.id, {"registered": 3})
    await repo.set_stats(bulk.id, {"ocr_skipped_out_of_memory": 2})
    await repo.set_stats(bulk.id, {"ocr_skipped_out_of_memory": 1})  # overwritten, not summed
    assert (await repo.get(bulk.id)).stats == {"registered": 3, "ocr_skipped_out_of_memory": 1}
    await repo.set_stats(bulk.id, {"ocr_skipped_out_of_memory": None})  # a clean retry clears it
    assert (await repo.get(bulk.id)).stats == {"registered": 3}
    await repo.set_stats(uuid.uuid4(), {"x": 1})  # an unknown bulk is a no-op


@pytest.mark.asyncio(loop_scope="session")
async def test_complete_and_abort(db_session):
    repo = IngestionBulkRepository(db_session)
    a = await repo.create("a")
    b = await repo.create("b")
    await repo.complete(a.id)
    await repo.abort(b.id)
    a2, b2 = await repo.get(a.id), await repo.get(b.id)
    assert (a2.status, b2.status) == ("completed", "aborted")
    assert a2.completed_at is not None and b2.completed_at is not None


@pytest.mark.asyncio(loop_scope="session")
async def test_list_recent_hides_closed_by_default(db_session):
    repo = IngestionBulkRepository(db_session)
    open_bulk = await repo.create("o")
    closed = await make_bulk(db_session, status="completed")
    ids = {b.id for b in await repo.list_recent()}
    assert open_bulk.id in ids and closed not in ids
    ids_all = {b.id for b in await repo.list_recent(include_closed=True)}
    assert {open_bulk.id, closed} <= ids_all


@pytest.mark.asyncio(loop_scope="session")
async def test_second_stage_job_on_same_bulk_is_refused(db_session):
    bulk = await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run("ingest_promote", "manual", bulk_id=bulk)
    with pytest.raises(BatchAlreadyRunningError):
        async with db_session.begin_nested():
            await runs.create_run("ingest_text_filter", "manual", bulk_id=bulk)


@pytest.mark.asyncio(loop_scope="session")
async def test_stage_jobs_on_different_bulks_are_allowed(db_session):
    a, b = await make_bulk(db_session), await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run("ingest_promote", "manual", bulk_id=a)
    await runs.create_run("ingest_text_filter", "manual", bulk_id=b)


@pytest.mark.asyncio(loop_scope="session")
async def test_child_kind_run_on_same_bulk_is_allowed(db_session):
    bulk = await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run("ingest_promote", "manual", bulk_id=bulk)
    await runs.create_run("build_ocr_lemmas", "manual", bulk_id=bulk)


@pytest.mark.asyncio(loop_scope="session")
async def test_set_bulk_attaches_and_enforces_the_guard(db_session):
    bulk = await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run("ingest_promote", "manual", bulk_id=bulk)
    prep = await runs.create_run("ingestion_auto_prep", "manual")
    with pytest.raises(BatchAlreadyRunningError):
        async with db_session.begin_nested():
            await runs.set_bulk(prep, bulk)
    other = await make_bulk(db_session)
    await runs.set_bulk(prep, other)
    db_session.expire_all()
    assert (await runs.get_run(prep)).bulk_id == other


@pytest.mark.asyncio(loop_scope="session")
async def test_set_bulk_is_idempotent_for_a_run_that_already_carries_the_bulk(db_session):
    bulk = await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    prep = await runs.create_run("ingestion_auto_prep", "manual", bulk_id=bulk)
    await runs.set_bulk(prep, bulk)
    await runs.set_bulk(prep, bulk)
    db_session.expire_all()
    assert (await runs.get_run(prep)).bulk_id == bulk


@pytest.mark.asyncio(loop_scope="session")
async def test_bulk_lock_is_exclusive_across_sessions(db_engine):
    bulk_id = uuid.uuid4()
    async with db_engine.connect() as c1, db_engine.connect() as c2:
        s1, s2 = AsyncSession(bind=c1), AsyncSession(bind=c2)
        assert await acquire_bulk_lock(s1, bulk_id) is True
        assert await acquire_bulk_lock(s2, bulk_id) is False
        assert await acquire_bulk_lock(s2, uuid.uuid4()) is True
        await s1.rollback()  # releases the transaction-level lock
        assert await acquire_bulk_lock(s2, bulk_id) is True
        await s2.rollback()
        await s1.close()
        await s2.close()


async def _bulk_with_image(session, stage="tier_a_review"):
    bulk_id = await make_bulk(session, stage=stage)
    img = Image(filename=f"{uuid.uuid4()}.jpg", status="pending", ingestion_batch_id=bulk_id)
    session.add(img)
    await session.flush()
    return bulk_id, img.id


@pytest.mark.asyncio(loop_scope="session")
async def test_merge_repoints_images_and_adds_stats(db_session):
    repo = IngestionBulkRepository(db_session)
    src, src_img = await _bulk_with_image(db_session)
    tgt, tgt_img = await _bulk_with_image(db_session)
    await repo.add_stats(src, {"registered": 2})
    await repo.add_stats(tgt, {"registered": 5})
    a, b = sorted([src_img, tgt_img])
    db_session.add(TmpDuplicates(image_id1=a, image_id2=b, distance=0.01))
    await db_session.flush()

    merged = await repo.merge(src, tgt)

    assert merged.id == tgt
    source = await repo.get(src)
    assert (source.status, source.merged_into) == ("merged", tgt)
    assert source.completed_at is not None
    assert (await repo.get(tgt)).stats == {"registered": 7}
    await db_session.refresh(await db_session.get(Image, src_img))
    assert (await db_session.get(Image, src_img)).ingestion_batch_id == tgt
    rows = (await db_session.execute(select(TmpDuplicates))).scalars().all()
    assert len(rows) == 1 and rows[0].distance == 0.01


@pytest.mark.asyncio(loop_scope="session")
async def test_merge_refusals(db_session):
    repo = IngestionBulkRepository(db_session)
    a = await make_bulk(db_session, stage="tier_a_review")
    same = await make_bulk(db_session, stage="tier_a_review")
    other_stage = await make_bulk(db_session, stage="tier_b_review")
    closed = await make_bulk(db_session, stage="tier_a_review", status="completed")
    promoted_a = await make_bulk(db_session, stage="promoted")
    promoted_b = await make_bulk(db_session, stage="promoted")

    assert await _code(repo.merge(a, a)) == "not_open"
    assert await _code(repo.merge(a, other_stage)) == "not_open"
    assert await _code(repo.merge(a, closed)) == "not_open"
    assert await _code(repo.merge(closed, a)) == "not_open"
    assert await _code(repo.merge(promoted_a, promoted_b)) == "not_open"
    assert await _code(repo.merge(a, uuid.uuid4())) == "unknown_bulk"

    # a started run of any kind on either bulk blocks the merge
    await BatchRunRepository(db_session).create_run("build_ocr_lemmas", "manual", bulk_id=same)
    assert await _code(repo.merge(a, same)) == "busy"
    assert await _code(repo.merge(same, a)) == "busy"
    assert (await repo.get(a)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_merge_reason_message(db_session):
    repo = IngestionBulkRepository(db_session)
    a = await make_bulk(db_session, stage="tier_a_review")
    b = await make_bulk(db_session, stage="tier_b_review")
    with pytest.raises(BulkResolutionError) as exc:
        await repo.merge(a, b)
    assert "stage" in str(exc.value)


@pytest.mark.asyncio(loop_scope="session")
async def test_locked_writes_never_act_on_a_stale_identity_map_copy(db_session):
    """A job that waited on the bulk lock must see what the job holding it wrote meanwhile."""
    repo = IngestionBulkRepository(db_session)
    bulk = await repo.create("stale")  # the ORM copy stays in the identity map at hash_dedup
    await db_session.execute(
        text("UPDATE ingestion_bulks SET stage = 'tier_b_review', stats = '{\"registered\": 5}' WHERE id = :id"),
        {"id": bulk.id})

    assert await repo.set_stage(bulk.id, "tier_a_review") is False  # behind the real stage: no rewind
    await repo.add_stats(bulk.id, {"registered": 2})

    row = (await db_session.execute(
        text("SELECT stage, stats FROM ingestion_bulks WHERE id = :id"), {"id": bulk.id})).one()
    assert row.stage == "tier_b_review"
    assert row.stats == {"registered": 7}


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("closing", ["complete", "abort"])
@pytest.mark.parametrize("state", ["completed", "aborted", "merged"])
async def test_closing_a_bulk_that_is_not_open_is_refused_and_keeps_completed_at(db_session, state, closing):
    repo = IngestionBulkRepository(db_session)
    bulk_id = await make_bulk(db_session, status=state)
    await db_session.execute(
        text("UPDATE ingestion_bulks SET completed_at = '2026-01-02T03:04:05+00:00' WHERE id = :id"),
        {"id": bulk_id})
    before = (await db_session.execute(
        text("SELECT completed_at FROM ingestion_bulks WHERE id = :id"), {"id": bulk_id})).scalar_one()

    assert await _code(getattr(repo, closing)(bulk_id)) == "not_open"

    row = (await db_session.execute(
        text("SELECT status, completed_at FROM ingestion_bulks WHERE id = :id"), {"id": bulk_id})).one()
    assert (row.status, row.completed_at) == (state, before)


@pytest.mark.asyncio(loop_scope="session")
async def test_closing_an_unknown_bulk_is_refused(db_session):
    repo = IngestionBulkRepository(db_session)
    assert await _code(repo.complete(uuid.uuid4())) == "unknown_bulk"
    assert await _code(repo.abort(uuid.uuid4())) == "unknown_bulk"


@pytest.mark.asyncio(loop_scope="session")
async def test_pending_counts_count_only_pending_images_of_each_bulk(db_session):
    repo = IngestionBulkRepository(db_session)
    a, _ = await _bulk_with_image(db_session)
    b = await make_bulk(db_session, stage="tier_a_review")
    for status in ("pending", "active", "rejected"):
        db_session.add(Image(filename=f"{uuid.uuid4()}.jpg", status=status, ingestion_batch_id=a))
    await db_session.flush()

    assert await repo.pending_counts([a, b]) == {a: 2, b: 0}
    assert await repo.pending_counts([]) == {}


@pytest.mark.asyncio(loop_scope="session")
async def test_running_bulk_ids_sees_a_started_run_of_any_kind(db_session):
    repo = IngestionBulkRepository(db_session)
    busy = await make_bulk(db_session, stage="tier_a_review")
    idle = await make_bulk(db_session, stage="tier_a_review")
    done = await make_bulk(db_session, stage="tier_a_review")
    runs = BatchRunRepository(db_session)
    await runs.create_run("build_ocr_lemmas", "manual", bulk_id=busy)
    finished = await runs.create_run("build_image_embeddings", "manual", bulk_id=done)
    await runs.fail(finished, error="x")

    assert await repo.running_bulk_ids([busy, idle, done]) == {busy}
    assert await repo.running_bulk_ids([]) == set()


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("held", ["source", "target"])
async def test_merge_refuses_while_either_bulk_lock_is_held(db_engine, db_session, held):
    """A job holding a bulk's advisory lock (hash dedup, abort, discovery) is moving that bulk's images: merging it
    meanwhile would re-point rows the job is about to delete, or leave its new images in the merged source."""
    source = await make_bulk(db_session, stage="tier_a_review")
    target = await make_bulk(db_session, stage="tier_a_review")
    image = Image(filename=f"{source}.jpg", status="pending", ingestion_batch_id=source)
    db_session.add(image)
    await db_session.flush()
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, source if held == "source" else target) is True

        assert await _code(IngestionBulkRepository(db_session).merge(source, target)) == "busy"

        await other.rollback()
    assert (await db_session.get(IngestionBulk, source)).status == "open"
    assert (await db_session.get(Image, image.id)).ingestion_batch_id == source


@pytest.mark.asyncio(loop_scope="session")
async def test_already_running_error_says_which_guard_refused(db_session):
    """The per-bulk index and the per-kind index give different 409 wordings on the Admin page."""
    bulk, other_bulk = await make_bulk(db_session), await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run("ingest_promote", "manual", bulk_id=bulk)

    with pytest.raises(BatchAlreadyRunningError) as err:
        async with db_session.begin_nested():
            await runs.create_run("ingest_text_filter", "manual", bulk_id=bulk)
    assert err.value.reason == "bulk"

    with pytest.raises(BatchAlreadyRunningError) as err:
        async with db_session.begin_nested():
            await runs.create_run("ingest_promote", "manual", bulk_id=other_bulk)
    assert err.value.reason == "kind"

    prep = await runs.create_run("ingestion_auto_prep", "manual")
    with pytest.raises(BatchAlreadyRunningError) as err:
        async with db_session.begin_nested():
            await runs.set_bulk(prep, bulk)
    assert err.value.reason == "bulk"
