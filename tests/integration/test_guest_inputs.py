"""Malformed input on the routes a signed-out visitor can reach answers 4xx, never 500, and a guest gets no curation data
(PR #347 review). Real routers on the rolled-back db_session; on dev stage nothing is gated."""
import uuid

import httpx
import pytest
from fastapi import FastAPI

from Backend.app.api import concepts, images
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services.abuse import current_guest
from Backend.app.services.image_service import ImageService
from Storage.db import get_async_db
from Storage.models import Image, ImageDescription, ImageDescriptionFeedback

_BAD_URLS = [
    "/api/images/not-a-uuid", "/api/images/%00", "/api/images/meme/not-a-uuid", "/api/images/meme/%00",
    "/api/images/not-a-uuid/descriptions", "/api/images/not-a-uuid/similar",
    "/api/images/not-a-uuid/similar?source=description", "/api/images/not-a-uuid/similar?source=description_note",
    "/api/images/not-a-uuid/similar?source=description_all", "/api/concepts/for-image?image_id=not-a-uuid",
    "/api/images?facets=x", "/api/images?facets=a:b,", "/api/images?facets=%00:a", "/api/images?facets=a:%00",
]


def _client(db_session):
    app = FastAPI()
    for module in (images, concepts):
        app.include_router(module.router, prefix="/api")

    async def db():
        yield db_session
    app.dependency_overrides[get_async_db] = db
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test")


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("url", _BAD_URLS)
async def test_malformed_input_is_422(db_session, url):
    async with _client(db_session) as client:
        assert (await client.get(url)).status_code == 422


@pytest.mark.asyncio(loop_scope="session")
async def test_an_unknown_meme_is_404_and_a_known_one_200(db_session):
    image = Image(filename=f"{uuid.uuid4()}.jpg", status="pending")
    db_session.add(image)
    await db_session.flush()
    async with _client(db_session) as client:
        unknown = await client.get(f"/api/images/meme/{uuid.uuid4()}")
        assert unknown.status_code == 404 and unknown.json() == {"detail": "Image not found"}
        assert (await client.get(f"/api/images/meme/{image.id}")).status_code == 200


@pytest.mark.asyncio(loop_scope="session")
async def test_a_guest_sees_no_rejected_description_feedback_or_model(db_session):
    image = Image(filename=f"{uuid.uuid4()}.jpg")
    db_session.add(image)
    await db_session.flush()
    for prompt_key, approved in (("a_approved", True), ("b_rejected", False), ("c_unreviewed", None)):
        row = ImageDescription(image_id=image.id, prompt_key=prompt_key, model_used="secret-model", text=prompt_key)
        db_session.add(row)
        await db_session.flush()
        if approved is not None:
            db_session.add(ImageDescriptionFeedback(image_description_id=row.id, approved=approved))
    await db_session.flush()
    service = ImageService(ImageRepository(db_session), None, None)

    signed_in = await service.get_descriptions(str(image.id))
    token = current_guest.set(True)
    try:
        guest = await service.get_descriptions(str(image.id))
    finally:
        current_guest.reset(token)

    assert [(d.promptKey, d.feedback, d.modelUsed) for d in signed_in] == [
        ("a_approved", "approved", "secret-model"), ("b_rejected", "rejected", "secret-model"),
        ("c_unreviewed", None, "secret-model")]
    assert [(d.promptKey, d.text, d.feedback, d.modelUsed) for d in guest] == [
        ("a_approved", "a_approved", None, ""), ("c_unreviewed", "c_unreviewed", None, "")]
