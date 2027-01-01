"""Stage 1 starts bulks: file limit, join rules, hash dedup across pending bulks (ingestion bulks epic)."""
import hashlib
import os

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from batch import ingest_hash_dedup
from batch.ingest_hash_dedup import acquire_run_lock, start_bulk
from batch.utils.bulk_lock import acquire_bulk_lock
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.models import Image, IngestionBulk, PopularityAbsorption
from tests.integration.conftest import make_bulk


def _write(path, name, content, mtime=None):
    full = os.path.join(path, name)
    with open(full, "wb") as f:
        f.write(content)
    if mtime is not None:
        os.utime(full, (mtime, mtime))


def _dirs(tmp_path):
    source, base = tmp_path / "source", tmp_path / "base"
    source.mkdir()
    base.mkdir()
    return source, base


async def _pending_names(db_session, bulk_id):
    rows = await db_session.execute(
        select(Image.filename).where(Image.ingestion_batch_id == bulk_id, Image.status == "pending"))
    return {r[0] for r in rows.all()}


@pytest.mark.asyncio(loop_scope="session")
async def test_limit_claims_only_the_oldest_n_files(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    for i, name in enumerate(["e.jpg", "d.jpg", "c.jpg", "b.jpg", "a.jpg"]):
        _write(source, name, name.encode(), mtime=1_000_000 + i)  # e oldest ... a newest
    (source / "subdir").mkdir()

    bulk_id = await start_bulk(db_session, str(source), str(base), limit=2)

    assert await _pending_names(db_session, bulk_id) == {"e.jpg", "d.jpg"}
    assert set(os.listdir(source)) == {"c.jpg", "b.jpg", "a.jpg", "subdir"}
    bulk = await db_session.get(IngestionBulk, bulk_id)
    assert bulk.status == "open" and bulk.stage == "hash_dedup"
    assert bulk.stats["intake"] == 2 and bulk.stats["registered"] == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_second_bulk_sees_only_unclaimed_files(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    for i in range(4):
        _write(source, f"f{i}.jpg", f"content-{i}".encode(), mtime=1_000_000 + i)

    first = await start_bulk(db_session, str(source), str(base), limit=2)
    second = await start_bulk(db_session, str(source), str(base), limit=2)

    assert first != second
    assert await _pending_names(db_session, first) == {"f0.jpg", "f1.jpg"}
    assert await _pending_names(db_session, second) == {"f2.jpg", "f3.jpg"}
    assert [f for f in os.listdir(source)] == []


@pytest.mark.asyncio(loop_scope="session")
async def test_no_limit_takes_whole_inbox_into_one_bulk(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    for i in range(3):
        _write(source, f"f{i}.jpg", f"content-{i}".encode())

    bulk_id = await start_bulk(db_session, str(source), str(base), name="all-of-it")

    assert len(await _pending_names(db_session, bulk_id)) == 3
    assert (await db_session.get(IngestionBulk, bulk_id)).name == "all-of-it"


@pytest.mark.asyncio(loop_scope="session")
async def test_file_matching_pending_image_of_another_bulk_is_a_duplicate(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"same-content", mtime=1_000_000)
    first = await start_bulk(db_session, str(source), str(base))
    keeper = (await db_session.execute(select(Image).where(Image.ingestion_batch_id == first))).scalar_one()

    _write(source, "again.jpg", b"same-content")
    second = await start_bulk(db_session, str(source), str(base))

    assert await _pending_names(db_session, second) == set()
    assert os.listdir(source / "duplicates") == ["again.jpg"]
    bulk = await db_session.get(IngestionBulk, second)
    assert bulk.stats["hash_duplicates_cross_corpus"] == 1
    edges = (await db_session.execute(select(PopularityAbsorption))).scalars().all()
    assert [e.winner_image_id for e in edges] == [keeper.id]
    assert [e.batch_run_id for e in edges] == [second]
    await db_session.refresh(keeper)
    assert keeper.popularity == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_join_before_discovery_accumulates_stats(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")
    bulk_id = await start_bulk(db_session, str(source), str(base))
    _write(source, "b.jpg", b"two")

    joined = await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

    assert joined == bulk_id
    assert await _pending_names(db_session, bulk_id) == {"a.jpg", "b.jpg"}
    assert (await db_session.get(IngestionBulk, bulk_id)).stats["registered"] == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_join_at_format_validation_is_allowed(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    bulk_id = await make_bulk(db_session, stage="format_validation")
    _write(source, "a.jpg", b"one")

    assert await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id) == bulk_id


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("stage", ["tier_a_review", "tier_b_review", "promoted"])
async def test_join_after_discovery_is_refused(tmp_path, db_session, stage):
    source, base = _dirs(tmp_path)
    bulk_id = await make_bulk(db_session, stage=stage)
    _write(source, "a.jpg", b"one")

    with pytest.raises(BulkResolutionError) as err:
        await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

    assert err.value.code == "not_open"
    assert "new bulk" in str(err.value)
    assert os.listdir(source) == ["a.jpg"]


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("change", [("stage", "tier_a_review"), ("status", "completed")])
async def test_join_is_refused_when_bulk_advances_between_check_and_lock(tmp_path, db_session, monkeypatch, change):
    """Another job (holding the bulk lock) moves the bulk on after our first read but before we get the lock."""
    from sqlalchemy import text

    source, base = _dirs(tmp_path)
    bulk_id = await make_bulk(db_session)
    _write(source, "a.jpg", b"one")
    real_lock = ingest_hash_dedup.acquire_bulk_lock
    column, value = change

    async def lock_after_concurrent_change(session, locked_id):
        # raw SQL: the ORM object read by resolve_batch stays stale, as it would across connections
        await session.execute(text(f"UPDATE ingestion_bulks SET {column} = :v WHERE id = :id"),
                              {"v": value, "id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_hash_dedup, "acquire_bulk_lock", lock_after_concurrent_change)

    with pytest.raises(BulkResolutionError) as err:
        await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

    assert err.value.code == "not_open"
    assert os.listdir(source) == ["a.jpg"]
    assert await _pending_names(db_session, bulk_id) == set()


@pytest.mark.asyncio(loop_scope="session")
async def test_join_closed_bulk_is_refused(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    bulk_id = await make_bulk(db_session, status="completed")

    with pytest.raises(BulkResolutionError) as err:
        await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)
    assert err.value.code == "not_open"


@pytest.mark.asyncio(loop_scope="session")
async def test_concurrent_start_is_serialised_by_lock(tmp_path, db_engine, db_session):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_run_lock(other) is True

        with pytest.raises(RuntimeError, match="already in progress"):
            await start_bulk(db_session, str(source), str(base))

        await other.rollback()
    assert os.listdir(source) == ["a.jpg"]


@pytest.mark.asyncio(loop_scope="session")
async def test_busy_bulk_refuses_a_join(tmp_path, db_engine, db_session):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")
    bulk_id = await make_bulk(db_session)
    await db_session.commit()  # visible to the other connection; cleaned by the savepoint rollback of the fixture
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, bulk_id) is True

        with pytest.raises(RuntimeError, match="busy"):
            await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

        await other.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_join_refuses_while_a_tracked_job_runs_on_the_bulk(tmp_path, db_session):
    """Joining in the middle of an Admin prep would add images after its embeddings step; Tier A's inner join would
    skip them and they could be promoted unreviewed."""
    from repository.batch_runs import BatchRunRepository

    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")
    bulk_id = await make_bulk(db_session)
    await BatchRunRepository(db_session).create_run(kind="ingestion_auto_prep", trigger="manual", bulk_id=bulk_id)

    with pytest.raises(RuntimeError, match="job is running"):
        await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

    assert os.listdir(source) == ["a.jpg"]
    assert await _pending_names(db_session, bulk_id) == set()
    assert (await db_session.get(IngestionBulk, bulk_id)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_failure_aborts_a_new_bulk_but_leaves_a_joined_one_open(tmp_path, db_session, monkeypatch):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")

    async def boom(*args, **kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(ingest_hash_dedup, "run", boom)
    with pytest.raises(OSError):
        await start_bulk(db_session, str(source), str(base), name="doomed")
    doomed = (await db_session.execute(select(IngestionBulk).where(IngestionBulk.name == "doomed"))).scalar_one()
    assert doomed.status == "aborted"

    existing = await IngestionBulkRepository(db_session).create("keeps-open")
    with pytest.raises(OSError):
        await start_bulk(db_session, str(source), str(base), bulk_id=existing.id)
    await db_session.refresh(existing)
    assert existing.status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_failed_start_after_registering_images_keeps_the_bulk_open_and_recoverable(
        tmp_path, db_session, monkeypatch):
    """A file move fails half way: the images already registered stay in an OPEN bulk (abort can move them back),
    not in an aborted bulk whose pending rows would swallow every later copy of those files as duplicates."""
    from batch.ingest_abort import abort_bulk

    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"first", mtime=1_000_000)
    _write(source, "b.jpg", b"second", mtime=1_000_001)
    real_move = ingest_hash_dedup.move_without_overwrite
    moves = []

    def move_then_fail(src, dst_dir, *rest):
        if moves:
            raise OSError("disk gone")
        moves.append(src)
        return real_move(src, dst_dir, *rest)

    monkeypatch.setattr(ingest_hash_dedup, "move_without_overwrite", move_then_fail)
    with pytest.raises(OSError):
        await start_bulk(db_session, str(source), str(base), name="half")
    monkeypatch.setattr(ingest_hash_dedup, "move_without_overwrite", real_move)

    half = (await db_session.execute(select(IngestionBulk).where(IngestionBulk.name == "half"))).scalar_one()
    assert half.status == "open"
    assert await _pending_names(db_session, half.id) == {"a.jpg"}

    # The operator aborts it (files back in the inbox) and starts again: both files are ingested, none is a duplicate.
    await abort_bulk(db_session, str(source), str(base), half.id)
    again = await start_bulk(db_session, str(source), str(base), name="again")
    assert await _pending_names(db_session, again) == {"a.jpg", "b.jpg"}
    assert not (source / "duplicates").exists()


@pytest.mark.asyncio(loop_scope="session")
async def test_failed_start_that_registered_nothing_is_aborted(tmp_path, db_session, monkeypatch):
    source, base = _dirs(tmp_path)
    _write(source, "a.jpg", b"one")

    def fail(*args, **kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(ingest_hash_dedup, "move_without_overwrite", fail)
    with pytest.raises(OSError):
        await start_bulk(db_session, str(source), str(base), name="nothing")

    bulk = (await db_session.execute(select(IngestionBulk).where(IngestionBulk.name == "nothing"))).scalar_one()
    assert bulk.status == "aborted"


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("closed_status", ["aborted", "merged", "completed"])
async def test_pending_images_of_a_closed_bulk_are_not_hash_duplicates(tmp_path, db_session, closed_status):
    source, base = _dirs(tmp_path)
    content = b"left behind in a closed bulk"
    closed = await make_bulk(db_session, status=closed_status)
    db_session.add(Image(filename="orphan.jpg", status="pending", ingestion_batch_id=closed,
                         content_hash=hashlib.sha256(content).hexdigest()))
    await db_session.flush()
    _write(source, "copy.jpg", content)

    bulk_id = await start_bulk(db_session, str(source), str(base))

    assert await _pending_names(db_session, bulk_id) == {"copy.jpg"}
    assert (await db_session.get(IngestionBulk, bulk_id)).stats["hash_duplicates_cross_corpus"] == 0
    assert (await db_session.execute(select(PopularityAbsorption))).scalars().all() == []


@pytest.mark.asyncio(loop_scope="session")
async def test_non_positive_limit_is_rejected(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    with pytest.raises(ValueError):
        await start_bulk(db_session, str(source), str(base), limit=0)


@pytest.mark.asyncio(loop_scope="session")
async def test_empty_inbox_does_not_leave_an_open_bulk(tmp_path, db_session):
    source, base = _dirs(tmp_path)

    bulk_id = await start_bulk(db_session, str(source), str(base))

    bulk = await db_session.get(IngestionBulk, bulk_id)
    assert bulk.status == "aborted"
    assert await _pending_names(db_session, bulk_id) == set()
    assert bulk.stats["registered"] == 0


@pytest.mark.asyncio(loop_scope="session")
async def test_all_duplicates_inbox_does_not_leave_an_open_bulk(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    content = b"already in the library"
    db_session.add(Image(filename="lib.jpg", status="active",
                         content_hash=hashlib.sha256(content).hexdigest()))
    await db_session.flush()
    _write(source, "copy.jpg", content)

    bulk_id = await start_bulk(db_session, str(source), str(base))

    bulk = await db_session.get(IngestionBulk, bulk_id)
    assert bulk.status == "aborted"
    assert bulk.stats["hash_duplicates_cross_corpus"] == 1  # what was dropped stays on the bulk
    assert await _pending_names(db_session, bulk_id) == set()


@pytest.mark.asyncio(loop_scope="session")
async def test_consecutive_empty_starts_leave_no_open_bulk_to_choose_between(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    await start_bulk(db_session, str(source), str(base))
    await start_bulk(db_session, str(source), str(base))

    with pytest.raises(BulkResolutionError) as err:
        await IngestionBulkRepository(db_session).resolve(None)
    assert err.value.code == "no_open_bulk"


@pytest.mark.asyncio(loop_scope="session")
async def test_joining_with_an_empty_inbox_keeps_the_bulk_open(tmp_path, db_session):
    source, base = _dirs(tmp_path)
    bulk_id = await make_bulk(db_session)

    await start_bulk(db_session, str(source), str(base), bulk_id=bulk_id)

    assert (await db_session.get(IngestionBulk, bulk_id)).status == "open"
