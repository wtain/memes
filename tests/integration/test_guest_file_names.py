"""A file name can hold personal details, so a signed-out visitor is given none: every GUEST GET route is called here, and a
new one fails this test until it is added (PR #347 review). Real routers on the rolled-back db_session."""
import uuid

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from Backend.app.api import concepts, images, recommendations
from Backend.app.services.abuse import current_guest
from Backend.app.stage_policy import GUEST, ROUTE_POLICY
from Storage.db import get_async_db
from Storage.models import Concept, ConceptImage, ConceptImageSet, Embedding, Image

_NAME = "Jane-Doe-passport"
_VECTOR = [1.0] + [0.0] * 511
# route template -> (query, whether the answer for a signed-in caller carries the file name)
_ROUTES = {
    "/api/concepts": ("", False),
    "/api/concepts/for-image": ("?image_id={image_id}", False),
    "/api/concepts/top-images": ("?concept_id={concept_id}", True),
    "/api/concepts/{concept_id}": ("", False),
    "/api/images": ("?record=false", True),     # its history row would be committed outside this test's transaction
    "/api/images/meme/{image_id}": ("", True),
    "/api/images/meme/{image_id}/impressions": ("", False),
    "/api/images/meme/{image_id}/popularity": ("", False),
    "/api/images/meme/{image_id}/saves": ("", False),
    "/api/images/trending": ("", True),
    "/api/images/{image_id}/descriptions": ("", False),
    "/api/images/{image_id}/similar": ("", True),
    "/api/recommendations": ("", True),
}


def test_every_guest_get_route_is_covered():
    assert {path for (method, path), verdict in ROUTE_POLICY.items() if verdict == GUEST and method == "GET"} == set(_ROUTES)


@pytest_asyncio.fixture(loop_scope="session")
async def seeded(db_session):
    """Two images that are similar, popular and examples of one concept; returns (client, ids for the route templates)."""
    rows = [Image(filename=f"{_NAME}-{n}-{uuid.uuid4()}.jpg", popularity=1000) for n in (1, 2)]
    concept = Concept(name="documents")
    db_session.add_all([*rows, concept])
    await db_session.flush()
    example_set = ConceptImageSet(concept_id=concept.id, name="examples")
    db_session.add(example_set)
    db_session.add_all([Embedding(image_id=row.id, embedding=_VECTOR) for row in rows])
    await db_session.flush()
    db_session.add(ConceptImage(concept_image_set_id=example_set.id, filename="example.jpg", embedding=_VECTOR))
    await db_session.flush()

    app = FastAPI()
    for module in (images, concepts, recommendations):
        app.include_router(module.router, prefix="/api")

    async def db():
        yield db_session
    app.dependency_overrides[get_async_db] = db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, {"image_id": rows[0].id, "concept_id": concept.id}


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("template", sorted(_ROUTES))
async def test_a_guest_is_given_no_file_name(seeded, template):
    client, ids = seeded
    query, has_name = _ROUTES[template]
    url = (template + query).format(**ids)

    signed_in = await client.get(url)
    token = current_guest.set(True)
    try:
        guest = await client.get(url)
    finally:
        current_guest.reset(token)

    assert (signed_in.status_code, guest.status_code) == (200, 200)
    assert (_NAME in signed_in.text) is has_name      # guards against an answer that is empty for both
    assert _NAME not in guest.text
