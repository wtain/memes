import pytest
from sqlalchemy import select

from batch.suggest_concept_looks import run
from Storage.models import (Concept, ConceptImage, ConceptImageSet, ConceptLook, LookConcept, LookSuggestion,
                            LookSuggestionImage, SuggestionState)
from tests.integration.looks_helpers import image, vector

PARAMS = dict(cluster_distance=0.12, duplicate_distance=0.001, min_distinct=5, dismissed_distance=0.05,
              prefill_distance=0.07)


async def _group(s, centre=0.0, step=4.0):
    return [await image(s, centre + step * i) for i in (-2, -1, 0, 1, 2)]


async def _go(s):
    metrics = await run(s, **PARAMS)
    await s.flush()
    return metrics.counters_dict()


async def _suggestions(s):
    return (await s.execute(select(LookSuggestion).order_by(LookSuggestion.id))).scalars().all()


@pytest.mark.asyncio(loop_scope="session")
async def test_a_group_of_similar_active_images_becomes_a_pending_suggestion(db_session):
    images = await _group(db_session)
    await image(db_session, 0.0, status="rejected")
    await image(db_session, None)  # no embedding
    stats = await _go(db_session)
    (suggestion,) = await _suggestions(db_session)
    assert suggestion.state == SuggestionState.PENDING and suggestion.size == 5 and suggestion.share == 1.0
    rows = (await db_session.execute(
        select(LookSuggestionImage.image_id).order_by(LookSuggestionImage.distance))).scalars().all()
    assert set(rows) == {i.id for i in images} and rows[0] == images[2].id
    assert stats["images_considered"] == 5 and stats["suggestions_stored"] == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_a_rerun_replaces_pending_and_does_not_bring_back_a_dismissed_group(db_session):
    await _group(db_session)
    await _go(db_session)
    await _go(db_session)
    (only,) = await _suggestions(db_session)
    only.state = SuggestionState.DISMISSED
    await db_session.flush()
    stats = await _go(db_session)
    assert [s.state for s in await _suggestions(db_session)] == [SuggestionState.DISMISSED]
    assert stats["suggestions_stored"] == 0 and stats["skipped_dismissed"] == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_a_group_already_within_a_look_is_skipped(db_session):
    await _group(db_session)
    concept = LookConcept(kind="template", name="t")
    db_session.add(concept)
    await db_session.flush()
    db_session.add(ConceptLook(concept_id=concept.id, centre=vector(10), possible_max=0.12))
    await db_session.flush()
    stats = await _go(db_session)
    assert await _suggestions(db_session) == [] and stats["skipped_covered"] == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_an_old_reference_picture_nearby_prefills_the_name(db_session):
    await _group(db_session, centre=0.0)
    await _group(db_session, centre=180.0)
    old = Concept(name="x")
    db_session.add(old)
    await db_session.flush()
    image_set = ConceptImageSet(concept_id=old.id, name="x", directory="x")
    db_session.add(image_set)
    await db_session.flush()
    db_session.add(ConceptImage(concept_image_set_id=image_set.id, filename="drake_hotline-bling.jpg",
                                embedding=vector(2)))
    await db_session.flush()
    await _go(db_session)
    names = {s.suggested_name for s in await _suggestions(db_session)}
    assert names == {"drake hotline bling", None}


@pytest.mark.asyncio(loop_scope="session")
async def test_an_empty_library_succeeds_with_nothing(db_session):
    stats = await _go(db_session)
    assert await _suggestions(db_session) == []
    assert stats["images_considered"] == 0 and stats["suggestions_stored"] == 0
