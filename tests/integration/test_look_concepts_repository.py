import numpy as np
import pytest
from sqlalchemy import select

from repository.look_concepts import LookConceptsRepository
from Storage.models import ConceptDecision, ConceptLook, ConceptMember, ImageTag, LookConcept
from tests.integration.looks_helpers import image, vector


async def _concept(s, name="cats", kind="subject"):
    concept = LookConcept(kind=kind, name=name)
    s.add(concept)
    await s.flush()
    return concept


async def _look(s, concept, degrees=0.0, sure_max=None, possible_max=0.12):
    look = ConceptLook(concept_id=concept.id, centre=vector(degrees), sure_max=sure_max, possible_max=possible_max)
    s.add(look)
    await s.flush()
    return look


async def _decide(s, concept, img, verdict="approved", look=None):
    s.add(ConceptDecision(concept_id=concept.id, image_id=img.id, verdict=verdict,
                          look_id=look.id if look else None))
    await s.flush()


async def _members(s, concept):
    rows = (await s.execute(select(ConceptMember).where(ConceptMember.concept_id == concept.id))).scalars().all()
    return {r.image_id: r.level for r in rows}


async def _tags(s, **where):
    query = select(ImageTag.image_id, ImageTag.key, ImageTag.value)
    for column, value in where.items():
        query = query.where(getattr(ImageTag, column) == value)
    return {tuple(row) for row in (await s.execute(query)).all()}


async def _scene(s):
    """A look at 0 degrees: approved images at 4 and 8, then sure, possible and far images."""
    concept = await _concept(s)
    look = await _look(s, concept, degrees=0, sure_max=0.02, possible_max=0.1)
    a, b = await image(s, 4), await image(s, 8)
    sure, possible, far = await image(s, 14), await image(s, 26), await image(s, 90)
    rejected = await image(s, 6)
    gone = await image(s, 6, status="rejected")
    await _decide(s, concept, a, look=look)
    await _decide(s, concept, b, look=look)
    await _decide(s, concept, rejected, "rejected")
    await _decide(s, concept, gone, look=look)
    return concept, look, a, b, sure, possible, far, rejected, gone


@pytest.mark.asyncio(loop_scope="session")
async def test_recalculate_moves_the_centre_and_rebuilds_members_and_tags(db_session):
    concept, look, a, b, sure, possible, far, rejected, gone = await _scene(db_session)
    db_session.add(ImageTag(image_id=far.id, key="subject", value="cats", source="LOOK"))  # stale
    db_session.add(ImageTag(image_id=far.id, key="subject", value="cats", source="Ollama"))
    await db_session.flush()

    counts = await LookConceptsRepository(db_session).recalculate(concept.id)

    assert counts == {"approved": 2, "sure": 1, "possible": 1}
    await db_session.refresh(look)
    assert np.allclose(np.array(look.centre)[:2], vector(6)[:2], atol=1e-4)  # mean of the approved active images
    assert await _members(db_session, concept) == {a.id: "approved", b.id: "approved", sure.id: "sure",
                                                   possible.id: "possible"}
    assert await _tags(db_session, source="LOOK") == {(i.id, "subject", "cats") for i in (a, b, sure)}
    assert await _tags(db_session, source="Ollama") == {(far.id, "subject", "cats")}


@pytest.mark.asyncio(loop_scope="session")
async def test_a_look_without_approved_images_keeps_its_centre(db_session):
    concept = await _concept(db_session)
    look = await _look(db_session, concept, degrees=30)
    near = await image(db_session, 32)
    counts = await LookConceptsRepository(db_session).recalculate(concept.id)
    await db_session.refresh(look)
    assert np.allclose(np.array(look.centre)[:2], vector(30)[:2], atol=1e-4)
    assert counts == {"approved": 0, "sure": 0, "possible": 1}
    assert await _members(db_session, concept) == {near.id: "possible"}


@pytest.mark.asyncio(loop_scope="session")
async def test_an_approved_image_stays_a_member_without_any_look(db_session):
    concept = await _concept(db_session)
    img = await image(db_session, 50)
    await _decide(db_session, concept, img)
    await LookConceptsRepository(db_session).recalculate(concept.id)
    assert await _members(db_session, concept) == {img.id: "approved"}


@pytest.mark.asyncio(loop_scope="session")
async def test_rename_and_delete_touch_only_this_concept(db_session):
    repo = LookConceptsRepository(db_session)
    cats, twin = await _concept(db_session, "cats"), await _concept(db_session, "cats", "template")
    img = await image(db_session, 0)
    await _decide(db_session, cats, img)
    await _decide(db_session, twin, img)
    await repo.recalculate(cats.id)
    await repo.recalculate(twin.id)

    await repo.rename(cats.id, "kittens")
    assert await _tags(db_session, source="LOOK") == {(img.id, "subject", "kittens"), (img.id, "template", "cats")}

    await repo.delete(cats.id)
    assert await _tags(db_session, source="LOOK") == {(img.id, "template", "cats")}
    assert (await db_session.execute(select(LookConcept.name))).scalars().all() == ["cats"]
    assert await _members(db_session, cats) == {}
