"""
Integration tests for batch/ingest_hash_dedup.py (ingestion Stage 1: hash dedup).

Requires a live PostgreSQL instance with pgvector — see tests/integration/conftest.py.
Filesystem operations use pytest's tmp_path, standing in for PATH_INGESTION_SOURCE/BASE_PATH.
"""
import hashlib
import os

import pytest
from tests.integration.conftest import make_bulk, make_run_bulk
from sqlalchemy.ext.asyncio import AsyncSession

from batch.ingest_hash_dedup import (
    acquire_run_lock,
    dedupe_cross_corpus,
    dedupe_in_batch,
    hash_incoming_files,
    register_and_move_to_base_path,
    resolve_batch,
    run,
    select_inbox_files,
)
from repository.batch_runs import BatchRunRepository
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.models import Image


def _write(path, name: str, content: bytes) -> None:
    with open(os.path.join(path, name), "wb") as f:
        f.write(content)


# --------------------------------------------------------------------------
# hash_incoming_files / dedupe_in_batch
# --------------------------------------------------------------------------

def test_hash_incoming_files_groups_by_content(tmp_path):
    _write(tmp_path, "a.jpg", b"same-bytes")
    _write(tmp_path, "b.jpg", b"same-bytes")
    _write(tmp_path, "c.jpg", b"different-bytes")

    grouped = hash_incoming_files(str(tmp_path))

    sizes = sorted(len(v) for v in grouped.values())
    assert sizes == [1, 2]


def test_hash_incoming_files_ignores_subdirectories(tmp_path):
    _write(tmp_path, "a.jpg", b"bytes")
    (tmp_path / "subdir").mkdir()

    grouped = hash_incoming_files(str(tmp_path))

    assert sum(len(v) for v in grouped.values()) == 1


def test_dedupe_in_batch_keeps_lexicographic_first_and_moves_rest(tmp_path):
    _write(tmp_path, "b.jpg", b"same-bytes")
    _write(tmp_path, "a.jpg", b"same-bytes")
    duplicates_dir = str(tmp_path / "duplicates")

    survivors = dedupe_in_batch(str(tmp_path), hash_incoming_files(str(tmp_path)), duplicates_dir)

    assert list(survivors.keys()) == ["a.jpg"]
    assert os.path.exists(os.path.join(str(tmp_path), "a.jpg"))
    assert os.path.exists(os.path.join(duplicates_dir, "b.jpg"))
    assert not os.path.exists(os.path.join(str(tmp_path), "b.jpg"))


def test_dedupe_in_batch_leaves_unique_files_untouched(tmp_path):
    _write(tmp_path, "a.jpg", b"one")
    _write(tmp_path, "b.jpg", b"two")
    duplicates_dir = str(tmp_path / "duplicates")

    survivors = dedupe_in_batch(str(tmp_path), hash_incoming_files(str(tmp_path)), duplicates_dir)

    assert set(survivors.keys()) == {"a.jpg", "b.jpg"}
    assert not os.path.exists(duplicates_dir)  # never created -- nothing to move


# --------------------------------------------------------------------------
# dedupe_cross_corpus
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_dedupe_cross_corpus_moves_matches_against_active_images(tmp_path, db_session):
    db_session.add(Image(filename="existing.jpg", content_hash="abc123"))
    await db_session.flush()

    _write(tmp_path, "repost.jpg", b"whatever")  # content irrelevant -- hash injected below
    survivors = {"repost.jpg": "abc123", "new.jpg": "def456"}
    duplicates_dir = str(tmp_path / "duplicates")

    remaining = await dedupe_cross_corpus(db_session, str(tmp_path), survivors, duplicates_dir)

    assert remaining == {"new.jpg": "def456"}
    assert os.path.exists(os.path.join(duplicates_dir, "repost.jpg"))


@pytest.mark.asyncio(loop_scope="session")
async def test_dedupe_cross_corpus_moves_matches_against_pending_images(tmp_path, db_session):
    """A matching pending image (of any OPEN bulk) is a duplicate too: the file moves to duplicates/."""
    open_bulk = await make_bulk(db_session)
    db_session.add(Image(filename="pending.jpg", status="pending", content_hash="abc123",
                         ingestion_batch_id=open_bulk))
    await db_session.flush()

    _write(tmp_path, "new.jpg", b"whatever")
    survivors = {"new.jpg": "abc123"}
    duplicates_dir = str(tmp_path / "duplicates")

    remaining = await dedupe_cross_corpus(db_session, str(tmp_path), survivors, duplicates_dir)

    assert remaining == {}
    assert os.path.exists(os.path.join(duplicates_dir, "new.jpg"))


@pytest.mark.asyncio(loop_scope="session")
async def test_dedupe_cross_corpus_ignores_cut_proposed_images(tmp_path, db_session):
    """A recut cut is not in the library yet: a dropped file with the same hash is not a duplicate of it (R5b audit)."""
    db_session.add(Image(filename="cut.jpg", status="cut_proposed", content_hash="abc123"))
    await db_session.flush()

    _write(tmp_path, "new.jpg", b"whatever")
    survivors = {"new.jpg": "abc123"}
    duplicates_dir = str(tmp_path / "duplicates")

    remaining = await dedupe_cross_corpus(db_session, str(tmp_path), survivors, duplicates_dir)

    assert remaining == {"new.jpg": "abc123"}
    assert os.path.exists(os.path.join(str(tmp_path), "new.jpg"))


# --------------------------------------------------------------------------
# register_and_move_to_base_path
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_register_and_move_creates_pending_images_in_base_path(tmp_path, db_session):
    source = tmp_path / "source"
    base = tmp_path / "base"
    source.mkdir()
    _write(source, "new.jpg", b"bytes")

    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")

    ids = await register_and_move_to_base_path(
        db_session, str(source), str(base), {"new.jpg": "abc123"}, batch_id
    )

    assert len(ids) == 1
    image = await db_session.get(Image, ids[0])
    assert image.status == "pending"
    assert image.content_hash == "abc123"
    assert image.ingestion_batch_id == batch_id
    assert os.path.exists(base / "new.jpg")
    assert not os.path.exists(source / "new.jpg")


@pytest.mark.asyncio(loop_scope="session")
async def test_register_and_move_renames_on_filename_collision(tmp_path, db_session):
    source = tmp_path / "source"
    base = tmp_path / "base"
    source.mkdir()
    base.mkdir()
    _write(source, "new.jpg", b"new-bytes")
    _write(base, "new.jpg", b"different-existing-bytes")  # collision: base already has this name

    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")

    ids = await register_and_move_to_base_path(
        db_session, str(source), str(base), {"new.jpg": "abc123"}, batch_id
    )

    assert len(ids) == 1
    image = await db_session.get(Image, ids[0])
    assert image.filename == "new_1.jpg"
    assert os.path.exists(base / "new_1.jpg")
    assert not os.path.exists(source / "new.jpg")
    # the pre-existing file at base/new.jpg must be untouched, not overwritten
    assert (base / "new.jpg").read_bytes() == b"different-existing-bytes"


# --------------------------------------------------------------------------
# run() end to end
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_run_end_to_end_stats_and_final_state(tmp_path, db_session):
    db_session.add(Image(filename="existing.jpg", content_hash="cross-corpus-hash"))
    await db_session.flush()

    source = tmp_path / "source"
    base = tmp_path / "base"
    source.mkdir()
    _write(source, "dup_a.jpg", b"in-batch-dup")
    _write(source, "dup_b.jpg", b"in-batch-dup")
    _write(source, "repost.jpg", b"cross-corpus-content")  # hash won't actually match -- see below
    _write(source, "unique.jpg", b"unique-content")

    # dedupe_cross_corpus compares real sha256 hashes, so fabricate a real collision by
    # reusing the same bytes the "existing" active image would have been hashed from.
    real_hash = hashlib.sha256(b"cross-corpus-content").hexdigest()
    db_session.add(Image(filename="existing2.jpg", content_hash=real_hash))
    await db_session.flush()

    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")

    stats = await run(db_session, str(source), str(base), batch_id)

    assert stats["intake"] == 4
    assert stats["hash_duplicates_in_batch"] == 1
    assert stats["hash_duplicates_cross_corpus"] == 1
    assert stats["registered"] == 2
    assert stats["popularity_copies_recorded"] == 2  # dup_b onto dup_a, repost onto existing2
    assert stats["popularity_skipped"] == 0

    assert set(os.listdir(base)) == {"dup_a.jpg", "unique.jpg"}
    assert set(os.listdir(source / "duplicates")) == {"dup_b.jpg", "repost.jpg"}
    assert os.listdir(source) == ["duplicates"]  # nothing left in the source dir but the subfolder


# --------------------------------------------------------------------------
# concurrent-run guard (BatchRunRepository primitive, used by main())
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_get_active_run_finds_started_ingestion_run(db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")

    active = await runs_repo.get_active_run(kind="ingestion")

    assert active is not None
    assert active.run_id == batch_id


@pytest.mark.asyncio(loop_scope="session")
async def test_get_active_run_none_once_completed(db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    await runs_repo.commit(batch_id)

    active = await runs_repo.get_active_run(kind="ingestion")

    assert active is None


# --------------------------------------------------------------------------
# resolve_batch / select_inbox_files
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_batch_creates_new_bulk_without_bulk_id(db_session):
    bulks = IngestionBulkRepository(db_session)
    existing = await bulks.create("already-open")

    bulk, is_new = await resolve_batch(bulks, None, "fresh")

    assert is_new is True
    assert bulk.id != existing.id
    assert bulk.name == "fresh" and bulk.stage == "hash_dedup" and bulk.status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_batch_joins_given_bulk_at_hash_dedup_stage(db_session):
    bulks = IngestionBulkRepository(db_session)
    existing = await bulks.create(None)

    bulk, is_new = await resolve_batch(bulks, existing.id)

    assert is_new is False
    assert bulk.id == existing.id


@pytest.mark.asyncio(loop_scope="session")
async def test_resolve_batch_refuses_a_bulk_past_format_validation(db_session):
    bulks = IngestionBulkRepository(db_session)
    bulk_id = await make_bulk(db_session, stage="tier_a_review")

    with pytest.raises(BulkResolutionError) as err:
        await resolve_batch(bulks, bulk_id)

    assert err.value.code == "not_open"


def test_select_inbox_files_orders_by_mtime_then_name_and_applies_limit(tmp_path):
    _write(tmp_path, "b.jpg", b"1")
    _write(tmp_path, "a.jpg", b"2")
    _write(tmp_path, "old.jpg", b"3")
    (tmp_path / "subdir").mkdir()
    os.utime(tmp_path / "old.jpg", (1_000, 1_000))
    os.utime(tmp_path / "a.jpg", (2_000, 2_000))
    os.utime(tmp_path / "b.jpg", (2_000, 2_000))

    assert select_inbox_files(str(tmp_path)) == ["old.jpg", "a.jpg", "b.jpg"]
    assert select_inbox_files(str(tmp_path), 2) == ["old.jpg", "a.jpg"]


# --------------------------------------------------------------------------
# acquire_run_lock
# --------------------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="session")
async def test_acquire_run_lock_blocks_while_another_session_holds_it(db_engine, db_session):
    async with AsyncSession(db_engine, expire_on_commit=False) as other_session:
        held = await acquire_run_lock(other_session)
        assert held is True  # sanity check: the other session actually got it

        blocked = await acquire_run_lock(db_session)
        assert blocked is False

        await other_session.rollback()  # release

    acquired_after_release = await acquire_run_lock(db_session)
    assert acquired_after_release is True


@pytest.mark.asyncio(loop_scope="session")
async def test_register_and_move_avoids_filename_of_a_rejected_image_whose_file_is_gone(tmp_path, db_session):
    """A rejected image's file leaves BASE_PATH but its row keeps the filename; a new file of the same name
    must not be registered under it, or find_image_by_filename (extract_text_from_memes) finds two rows."""
    source = tmp_path / "source"
    base = tmp_path / "base"
    source.mkdir()
    base.mkdir()
    _write(source, "again.jpg", b"new-bytes")  # nothing named again.jpg on disk
    db_session.add(Image(filename="again.jpg", status="rejected", content_hash="old"))
    await db_session.flush()

    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    ids = await register_and_move_to_base_path(
        db_session, str(source), str(base), {"again.jpg": "abc123"}, batch_id
    )

    image = await db_session.get(Image, ids[0])
    assert image.filename == "again_1.jpg"
    assert os.path.exists(base / "again_1.jpg")
