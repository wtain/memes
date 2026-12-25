"""The concept-looks service on a real database: what the review screens do."""
import uuid

import pytest
from sqlalchemy import select

from Backend.app.services.look_concept_service import LookConceptError, LookConceptService
from Storage.models import (ConceptDecision, ImageTag, LookSuggestion, LookSuggestionImage, SuggestionState)
from tests.integration.looks_helpers import image, vector


async def _suggestion(s, *degrees):
    suggestion = LookSuggestion(centre=vector(sum(degrees) / len(degrees)), size=len(degrees), share=0.9)
    s.add(suggestion)
    await s.flush()
    images = [await image(s, d) for d in degrees]
    s.add_all([LookSuggestionImage(suggestion_id=suggestion.id, image_id=i.id, distance=n / 100)
               for n, i in enumerate(images)])
    await s.flush()
    return suggestion, images


async def _create(s, name="cats", kind="subject", degrees=(0, 2, 4, 6), approved=3):
    suggestion, images = await _suggestion(s, *degrees)
    service = LookConceptService(s)
    concept = await service.create(kind, name, suggestion.id, [i.id for i in images[:approved]],
                                   [i.id for i in images[approved:]])
    return service, concept, suggestion, images


async def _tagged(s, value="cats"):
    return set((await s.execute(
        select(ImageTag.image_id).where(ImageTag.source == "LOOK", ImageTag.value == value))).scalars().all())


async def _fails(call, status, code):
    with pytest.raises(LookConceptError) as error:
        await call
    assert (error.value.status, error.value.code) == (status, code)


@pytest.mark.asyncio(loop_scope="session")
async def test_creating_from_a_suggestion_tags_only_the_approved_images(db_session):
    service, concept, suggestion, images = await _create(db_session)
    assert concept["name"] == "cats" and concept["approved"] == 3 and concept["sure"] == 0
    (look,) = concept["looks"]
    assert look["sureMax"] is None and look["possibleMax"] == 0.12 and look["approvedCount"] == 3
    assert await _tagged(db_session) == {i.id for i in images[:3]}
    assert (await db_session.get(LookSuggestion, suggestion.id)).state == SuggestionState.USED
    await _fails(service.create("subject", "other", suggestion.id, [images[0].id], []), 409, "suggestion_used")


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("name", ["", "  ", "a,b", "a:b", "x" * 81])
async def test_a_name_the_filter_cannot_carry_is_refused(db_session, name):
    suggestion, images = await _suggestion(db_session, 0, 2)
    await _fails(LookConceptService(db_session).create("subject", name, suggestion.id, [images[0].id], []),
                 422, "invalid_name")


@pytest.mark.asyncio(loop_scope="session")
async def test_a_name_is_unique_per_kind_ignoring_case(db_session):
    await _create(db_session, "Cats")
    suggestion, images = await _suggestion(db_session, 90, 92)
    service = LookConceptService(db_session)
    await _fails(service.create("subject", "cats", suggestion.id, [images[0].id], []), 409, "name_taken")
    other = await service.create("template", "cats", suggestion.id, [images[0].id], [])
    assert other["kind"] == "template"


@pytest.mark.asyncio(loop_scope="session")
async def test_deleted_images_are_skipped_and_nothing_left_is_an_error(db_session):
    suggestion, images = await _suggestion(db_session, 0, 2)
    service = LookConceptService(db_session)
    await _fails(service.create("subject", "cats", suggestion.id, [uuid.uuid4()], []), 422, "no_approved_images")
    concept = await service.create("subject", "cats", suggestion.id, [images[0].id, uuid.uuid4()], [uuid.uuid4()])
    assert concept["approved"] == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_an_image_in_both_lists_is_refused(db_session):
    suggestion, images = await _suggestion(db_session, 0, 2)
    await _fails(LookConceptService(db_session).create("subject", "cats", suggestion.id, [images[0].id],
                                                       [images[0].id]), 422, "conflicting_decisions")


@pytest.mark.asyncio(loop_scope="session")
async def test_candidates_are_nearest_first_with_decisions_and_proposals(db_session):
    service, concept, _, images = await _create(db_session)
    near = await image(db_session, 20)
    await image(db_session, 90)  # far beyond reach
    page = await service.candidates(concept["id"], concept["looks"][0]["id"], 0, 50)
    assert [i["id"] for i in page["items"]] == [str(images[1].id), str(images[0].id), str(images[2].id),
                                                str(images[3].id), str(near.id)] or \
        [i["distance"] for i in page["items"]] == sorted(i["distance"] for i in page["items"])
    assert {i["id"]: i["verdict"] for i in page["items"]}[str(images[3].id)] == "rejected"
    assert {i["id"]: i["verdict"] for i in page["items"]}[str(near.id)] is None
    assert page["sureMax"] is None and page["possibleMax"] == 0.12 and not page["hasMore"]
    assert page["proposedSureMax"] is not None and page["proposedSureMax"] <= page["proposedPossibleMax"]
    first = await service.candidates(concept["id"], concept["looks"][0]["id"], 0, 2)
    assert len(first["items"]) == 2 and first["hasMore"]


@pytest.mark.asyncio(loop_scope="session")
async def test_applying_a_review_changes_thresholds_decisions_and_tags(db_session):
    service, concept, _, images = await _create(db_session)
    near = await image(db_session, 10)
    look = concept["looks"][0]["id"]
    applied = await service.apply(concept["id"], look, [images[3].id], [images[0].id], 0.05, 0.2)
    assert await _tagged(db_session) == {images[1].id, images[2].id, images[3].id, near.id}
    assert applied["looks"][0]["sureMax"] == 0.05 and applied["looks"][0]["possibleMax"] == 0.2
    verdicts = dict((await db_session.execute(select(ConceptDecision.image_id, ConceptDecision.verdict))).all())
    assert verdicts[images[0].id] == "rejected" and verdicts[images[3].id] == "approved"  # latest decision wins


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("sure, possible", [(0.2, 0.1), (None, -0.1), (None, 2.5)])
async def test_impossible_thresholds_are_refused(db_session, sure, possible):
    service, concept, _, _ = await _create(db_session)
    await _fails(service.apply(concept["id"], concept["looks"][0]["id"], [], [], sure, possible),
                 422, "invalid_thresholds")


@pytest.mark.asyncio(loop_scope="session")
async def test_second_look_rename_and_deletes(db_session):
    service, concept, _, images = await _create(db_session)
    suggestion, others = await _suggestion(db_session, 90, 92)
    two = await service.add_look(concept["id"], suggestion.id, [i.id for i in others], [])
    assert len(two["looks"]) == 2 and two["approved"] == 5
    assert (await service.list())["items"][0]["lookCount"] == 2

    renamed = await service.rename(concept["id"], "kittens")
    assert renamed["name"] == "kittens" and await _tagged(db_session, "kittens") != set()

    await service.delete_look(concept["id"], two["looks"][1]["id"])
    after = await service.detail(concept["id"])
    assert len(after["looks"]) == 1 and after["approved"] == 5  # decisions are kept

    await service.delete(concept["id"])
    assert await _tagged(db_session, "kittens") == set()
    await _fails(service.detail(concept["id"]), 404, "not_found")


@pytest.mark.asyncio(loop_scope="session")
async def test_suggestions_are_listed_paged_and_dismissed(db_session):
    suggestion, images = await _suggestion(db_session, 0, 2, 4)
    service = LookConceptService(db_session)
    (item,) = (await service.suggestions(0, 20))["items"]
    assert item["id"] == suggestion.id and item["imageCount"] == 3 and len(item["images"]) == 3
    page = await service.suggestion(suggestion.id, 0, 2)
    assert [i["id"] for i in page["images"]] == [str(images[0].id), str(images[1].id)] and page["hasMore"]
    await service.dismiss(suggestion.id)
    assert (await service.suggestions(0, 20))["items"] == []
    await _fails(service.dismiss(999999), 404, "not_found")


@pytest.mark.asyncio(loop_scope="session")
async def test_an_approved_image_can_always_be_found_again_and_rejected(db_session):
    service, concept, _, images = await _create(db_session)
    suggestion, others = await _suggestion(db_session, 90, 92)
    two = await service.add_look(concept["id"], suggestion.id, [i.id for i in others], [])
    first, second = two["looks"][0]["id"], two["looks"][1]["id"]

    listed = {i["id"] for i in (await service.candidates(concept["id"], first, 0, 50))["items"]}
    assert str(others[0].id) not in listed  # it belongs to the other look and is far from this one

    await service.delete_look(concept["id"], second)  # now no look would show them
    listed = {i["id"]: i["verdict"] for i in (await service.candidates(concept["id"], first, 0, 50))["items"]}
    assert listed[str(others[0].id)] == "approved"
    after = await service.apply(concept["id"], first, [], [others[0].id], None, 0.12)
    assert after["approved"] == 4


@pytest.mark.asyncio(loop_scope="session")
async def test_an_image_approved_into_a_look_is_listed_even_when_the_centre_moved_away(db_session):
    service, concept, _, images = await _create(db_session)
    look = concept["looks"][0]["id"]
    odd = await image(db_session, 80)
    await service.apply(concept["id"], look, [odd.id], [], None, 0.12)
    listed = {i["id"] for i in (await service.candidates(concept["id"], look, 0, 50))["items"]}
    assert str(odd.id) in listed


@pytest.mark.asyncio(loop_scope="session")
async def test_the_concept_names_its_rejected_images(db_session):
    _, concept, _, images = await _create(db_session)
    assert concept["rejectedIds"] == [str(images[3].id)]
