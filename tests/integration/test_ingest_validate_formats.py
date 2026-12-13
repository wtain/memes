"""
Integration tests for batch/ingest_validate_formats.py (ingestion Stage 1.5: format
validation/fix for a batch's pending images).

Requires a live PostgreSQL instance with pgvector -- see tests/integration/conftest.py.
Filesystem operations use pytest's tmp_path, standing in for BASE_PATH.
"""
import os
import uuid

import pytest
from tests.integration.conftest import make_bulk, make_run_bulk
from PIL import Image as PILImage
from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession

from batch import ingest_validate_formats
from batch.ingest_validate_formats import run, validate_bulk
from batch.utils.bulk_lock import acquire_bulk_lock
from repository.ingestion_bulks import BulkResolutionError
from repository.batch_runs import BatchRunRepository
from repository.image_extras import ImageExtrasRepository
from Storage.models import Image, ImageExtras, IngestionBulk


def _save(base_path, filename: str, pillow_format: str) -> None:
    PILImage.new("RGB", (4, 4), (255, 0, 0)).save(os.path.join(str(base_path), filename), pillow_format)


@pytest.mark.asyncio(loop_scope="session")
async def test_renames_mislabeled_pending_image_and_updates_filename(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    image = Image(filename="a.jpg", status="pending", content_hash="orig", ingestion_batch_id=batch_id)
    db_session.add(image)
    await db_session.flush()
    _save(tmp_path, "a.jpg", "PNG")

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {"renamed": 1}
    refreshed = await db_session.get(Image, image.id)
    # width/height were never loaded on this identity-mapped object at construction time,
    # so the ORM-enabled UPDATE's synchronize_session logic (evaluate/fetch alike) leaves
    # them alone rather than inventing a "loaded" value for an attribute it never tracked --
    # an explicit refresh is needed to see the columns update_dimensions() just wrote.
    await db_session.refresh(refreshed)
    assert refreshed.filename == "a.png"
    assert refreshed.content_hash == "orig"  # unchanged -- bytes weren't touched
    assert (tmp_path / "a.png").exists()
    assert refreshed.width == 4
    assert refreshed.height == 4


@pytest.mark.asyncio(loop_scope="session")
async def test_converts_webp_pending_image_and_updates_hash(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    image = Image(filename="a.jpg", status="pending", content_hash="orig", ingestion_batch_id=batch_id)
    db_session.add(image)
    await db_session.flush()
    _save(tmp_path, "a.jpg", "WEBP")

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {"converted": 1}
    refreshed = await db_session.get(Image, image.id)
    # See test_renames_mislabeled_pending_image_and_updates_filename for why this refresh
    # is needed.
    await db_session.refresh(refreshed)
    assert refreshed.filename == "a.jpg"
    assert refreshed.content_hash != "orig"
    with PILImage.open(tmp_path / "a.jpg") as img:
        assert img.format == "JPEG"
    assert refreshed.width == 4
    assert refreshed.height == 4


@pytest.mark.asyncio(loop_scope="session")
async def test_flags_unreadable_pending_image_and_leaves_it_alone(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    image = Image(filename="broken.jpg", status="pending", ingestion_batch_id=batch_id)
    db_session.add(image)
    await db_session.flush()
    (tmp_path / "broken.jpg").write_bytes(b"not an image")

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {"unreadable": 1}
    refreshed = await db_session.get(Image, image.id)
    assert refreshed.filename == "broken.jpg"  # unchanged
    extras = (await db_session.execute(
        select(ImageExtras).where(ImageExtras.image_id == image.id)
    )).scalar_one()
    assert extras.flagged is True
    assert extras.remarks == "unreadable during format validation"
    row = (await db_session.execute(
        select(Image.width, Image.height).where(Image.id == image.id)
    )).one()
    assert row == (None, None)


@pytest.mark.asyncio(loop_scope="session")
async def test_noop_image_is_counted_and_untouched(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    image = Image(filename="a.jpg", status="pending", content_hash="orig", ingestion_batch_id=batch_id)
    db_session.add(image)
    await db_session.flush()
    _save(tmp_path, "a.jpg", "JPEG")

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {"no_op": 1}
    refreshed = await db_session.get(Image, image.id)
    # See test_renames_mislabeled_pending_image_and_updates_filename for why this refresh
    # is needed.
    await db_session.refresh(refreshed)
    assert refreshed.filename == "a.jpg"
    assert refreshed.content_hash == "orig"
    assert refreshed.width == 4
    assert refreshed.height == 4


@pytest.mark.asyncio(loop_scope="session")
async def test_ignores_pending_images_from_a_different_batch(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    # ix_batch_runs_one_active_per_kind allows only one 'started' run per kind, so the
    # other batch must be completed before a second active "ingestion" run can be
    # created -- same pattern as test_ingest_find_duplicates.py's
    # test_excludes_other_batches_pending_images.
    other_batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    await runs_repo.commit(other_batch_id)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    other_image = Image(filename="a.jpg", status="pending", ingestion_batch_id=other_batch_id)
    db_session.add(other_image)
    await db_session.flush()

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {}


@pytest.mark.asyncio(loop_scope="session")
async def test_ignores_active_images(tmp_path, db_session):
    runs_repo = BatchRunRepository(db_session)
    batch_id = await make_run_bulk(db_session, kind="ingestion", trigger="manual", stage="hash_dedup")
    active_image = Image(filename="a.jpg", status="active")
    db_session.add(active_image)
    await db_session.flush()

    metrics = await run(db_session, str(tmp_path), batch_id)

    assert metrics.counters_dict() == {}


async def _mislabeled(db_session, tmp_path, bulk_id, name):
    image = Image(filename=name, status="pending", content_hash="orig", ingestion_batch_id=bulk_id)
    db_session.add(image)
    await db_session.flush()
    _save(tmp_path, name, "PNG")
    return image.id


@pytest.mark.asyncio(loop_scope="session")
async def test_validate_formats_touches_only_its_bulk(tmp_path, db_session):
    mine = await make_bulk(db_session, stage="hash_dedup")
    other = await make_bulk(db_session, stage="hash_dedup")
    mine_image = await _mislabeled(db_session, tmp_path, mine, "mine.jpg")
    other_image = await _mislabeled(db_session, tmp_path, other, "other.jpg")

    result = await validate_bulk(db_session, str(tmp_path), mine)

    assert result.counters_dict() == {"renamed": 1}
    assert (await db_session.get(Image, mine_image)).filename == "mine.png"
    assert (await db_session.get(Image, other_image)).filename == "other.jpg"
    assert (tmp_path / "other.jpg").exists()
    assert (await db_session.get(IngestionBulk, mine)).stage == "format_validation"
    assert (await db_session.get(IngestionBulk, mine)).stats == {"renamed": 1}
    assert (await db_session.get(IngestionBulk, other)).stage == "hash_dedup"
    assert (await db_session.get(IngestionBulk, other)).stats is None


@pytest.mark.asyncio(loop_scope="session")
async def test_validate_formats_stats_accumulate_and_stage_never_rewinds(tmp_path, db_session):
    bulk = await make_bulk(db_session, stage="tier_a_review")
    await _mislabeled(db_session, tmp_path, bulk, "a.jpg")
    await validate_bulk(db_session, str(tmp_path), bulk)
    await _mislabeled(db_session, tmp_path, bulk, "b.jpg")
    await validate_bulk(db_session, str(tmp_path), bulk)

    row = await db_session.get(IngestionBulk, bulk)
    assert row.stage == "tier_a_review"
    assert row.stats["renamed"] == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_validate_formats_without_bulk_id_needs_exactly_one_open_bulk(tmp_path, db_session):
    with pytest.raises(BulkResolutionError) as err:
        await validate_bulk(db_session, str(tmp_path), uuid.uuid4())
    assert err.value.code == "unknown_bulk"


@pytest.mark.asyncio(loop_scope="session")
async def test_validate_formats_refuses_while_bulk_lock_held(tmp_path, db_engine, db_session):
    bulk = await make_bulk(db_session, stage="hash_dedup")
    image_id = await _mislabeled(db_session, tmp_path, bulk, "a.jpg")
    await db_session.commit()  # visible to the other connection; cleaned by the fixture's savepoint rollback
    async with AsyncSession(db_engine, expire_on_commit=False) as other:
        assert await acquire_bulk_lock(other, bulk) is True

        with pytest.raises(RuntimeError, match="busy"):
            await validate_bulk(db_session, str(tmp_path), bulk)

        await other.rollback()
    assert (await db_session.get(Image, image_id)).filename == "a.jpg"
    assert (tmp_path / "a.jpg").exists()


@pytest.mark.asyncio(loop_scope="session")
async def test_validate_formats_rechecks_bulk_status_under_the_lock(tmp_path, db_session, monkeypatch):
    """A job holding the lock closes the bulk after our first read but before we get the lock."""
    from sqlalchemy import text

    bulk = await make_bulk(db_session, stage="hash_dedup")
    await _mislabeled(db_session, tmp_path, bulk, "a.jpg")
    real_lock = ingest_validate_formats.acquire_bulk_lock

    async def lock_after_concurrent_close(session, locked_id):
        await session.execute(text("UPDATE ingestion_bulks SET status = 'aborted' WHERE id = :id"), {"id": locked_id})
        return await real_lock(session, locked_id)

    monkeypatch.setattr(ingest_validate_formats, "acquire_bulk_lock", lock_after_concurrent_close)

    with pytest.raises(BulkResolutionError) as err:
        await validate_bulk(db_session, str(tmp_path), bulk)
    assert err.value.code == "not_open"
    assert (tmp_path / "a.jpg").exists()
