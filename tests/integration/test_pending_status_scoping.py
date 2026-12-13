"""The `--status pending` jobs only see the pending images of an ingestion bulk: the given one, or with no bulk id
those of every open bulk that has passed hash_dedup (format validation renames and converts files, so a bulk still
in hash_dedup must not be read by OCR or embedding jobs). See docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md.
"""
import uuid

import pytest
from sqlalchemy import select

from batch.build_image_embeddings import select_images_to_embed
from repository.images import ImagesRepository, status_condition
from repository.image_classifications import ImageClassificationsRepository
from Storage.models import Image, OCRText
from tests.integration.conftest import make_bulk


async def _pending(session, bulk_id, status="pending"):
    image = Image(filename=f"{uuid.uuid4()}.jpg", status=status, ingestion_batch_id=bulk_id, width=10, height=10)
    session.add(image)
    await session.flush()
    return image.id


async def _scoped_ids(session, bulk_id=None):
    rows = await session.execute(select(Image.id).where(status_condition("pending", bulk_id)))
    return {r[0] for r in rows}


@pytest.mark.asyncio(loop_scope="session")
async def test_pending_scope_excludes_bulk_still_in_hash_dedup(db_session):
    early = await make_bulk(db_session, stage="hash_dedup")
    validated = await make_bulk(db_session, stage="format_validation")
    review = await make_bulk(db_session, stage="tier_a_review")
    closed = await make_bulk(db_session, stage="tier_a_review", status="aborted")
    in_early, in_validated, in_review, in_closed = [
        await _pending(db_session, b) for b in (early, validated, review, closed)
    ]
    active = await _pending(db_session, validated, status="active")

    ids = await _scoped_ids(db_session)

    assert {in_validated, in_review} <= ids
    assert in_early not in ids and in_closed not in ids and active not in ids


@pytest.mark.asyncio(loop_scope="session")
async def test_pending_scope_with_bulk_id_covers_only_that_bulk(db_session):
    first = await make_bulk(db_session, stage="format_validation")
    second = await make_bulk(db_session, stage="format_validation")
    a = await _pending(db_session, first)
    b = await _pending(db_session, second)

    assert await _scoped_ids(db_session, first) == {a}
    assert await _scoped_ids(db_session, second) == {b}


@pytest.mark.asyncio(loop_scope="session")
async def test_scope_is_not_applied_to_other_statuses_and_bulk_id_needs_pending(db_session):
    bulk = await make_bulk(db_session, stage="hash_dedup")
    active = await _pending(db_session, bulk, status="active")
    rows = await db_session.execute(select(Image.id).where(status_condition("active")))
    assert active in {r[0] for r in rows}
    with pytest.raises(ValueError):
        status_condition("active", bulk)


@pytest.mark.asyncio(loop_scope="session")
async def test_embedding_selection_uses_the_scope(db_session):
    early = await make_bulk(db_session, stage="hash_dedup")
    validated = await make_bulk(db_session, stage="format_validation")
    in_early, in_validated = await _pending(db_session, early), await _pending(db_session, validated)

    ids = {r.id for r in await select_images_to_embed(db_session, True, "pending")}
    assert in_validated in ids and in_early not in ids
    only = {r.id for r in await select_images_to_embed(db_session, True, "pending", bulk_id=early)}
    assert only == {in_early}


@pytest.mark.asyncio(loop_scope="session")
async def test_lemma_and_classification_selection_use_the_scope(db_session):
    early = await make_bulk(db_session, stage="hash_dedup")
    validated = await make_bulk(db_session, stage="format_validation")
    in_early, in_validated = await _pending(db_session, early), await _pending(db_session, validated)
    for image_id in (in_early, in_validated):
        db_session.add(OCRText(image_id=image_id, text="hello", confidence=0.9, bbox=[[0, 0], [1, 0], [1, 1], [0, 1]]))
    await db_session.flush()

    lemmas = await ImagesRepository(db_session).get_images_and_ocr_texts_without_lemmas_with_language(status="pending")
    assert {r[1] for r in lemmas if r[1] in (in_early, in_validated)} == {in_validated}
    scoped = await ImagesRepository(db_session).get_images_and_ocr_texts_without_lemmas_with_language(
        status="pending", bulk_id=early)
    assert {r[1] for r in scoped} == {in_early}

    regions = await ImageClassificationsRepository(db_session).get_candidate_regions("c", 0.4, status="pending")
    assert {r[0] for r in regions if r[0] in (in_early, in_validated)} == {in_validated}
