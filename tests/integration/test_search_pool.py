"""A search must not hold its connection while it opens a second one for the history row: on a small pool (prod: 5 + 5)
that many concurrent searches would all wait for each other until pool_timeout (PR #347 review).

A real pool of ONE connection with a short timeout, so the old behaviour fails at once. The rows are committed (the
history row is written on its own connection, outside any test transaction) and removed again afterwards."""
import asyncio
import os
import uuid
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

import Storage.db
from Backend.app.api import images as images_api
from Backend.app.api import meme_from_text as meme_from_text_api
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services import history_recorder
from Backend.app.services.image_service import ImageService
from Backend.app.types.generated.memefromtextrequest import Schema as MemeFromTextRequest
from retrieval.pipeline import SearchResult
from Storage.models import Image, OCRLemma, SearchHistory

_WORD = "pelicanfruit"


@pytest_asyncio.fixture(loop_scope="session")
async def one_connection(db_engine, monkeypatch):
    """Session factory over a pool of one connection, used by the request and by the history recorder alike."""
    engine = create_async_engine(os.environ["DATABASE_URL"], pool_size=1, max_overflow=0, pool_timeout=2)
    factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(history_recorder, "AsyncSessionLocal", factory)
    image = Image(filename=f"{uuid.uuid4()}.jpg", status="active")
    async with factory() as session:
        session.add(image)
        await session.flush()
        session.add(OCRLemma(image_id=image.id, lemma=_WORD))
        await session.commit()
    try:
        yield factory
    finally:
        async with factory() as session:
            await session.execute(delete(SearchHistory).where(SearchHistory.query == _WORD))
            await session.execute(delete(Image).where(Image.id == image.id))   # lemmas and impressions cascade
            await session.commit()
        await engine.dispose()


async def _history_ids(factory):
    async with factory() as session:
        return (await session.execute(select(SearchHistory.id).where(SearchHistory.query == _WORD))).scalars().all()


@pytest.mark.asyncio(loop_scope="session")
async def test_concurrent_searches_do_not_wait_for_a_second_connection(one_connection):
    async def search():
        async with one_connection() as session:      # what get_async_db does around one request
            service = ImageService(ImageRepository(session), AsyncMock(), AsyncMock())
            page = await service.search(q=_WORD, raw_facets=None, cursor=None, limit=20)
            await session.commit()
            return page

    pages = await asyncio.gather(*[search() for _ in range(4)])

    assert [len(page.items) for page in pages] == [1] * 4
    assert len(await _history_ids(one_connection)) == 4


@pytest.mark.asyncio(loop_scope="session")
async def test_a_meme_from_text_search_releases_its_connection_before_the_history_row(one_connection, monkeypatch):
    class Pipeline:
        async def search(self, request, repository):
            await repository.load_basics([str(uuid.uuid4())])      # the request session now holds the one connection
            return SearchResult(items=[], facets={}, has_next=False, next_cursor=None,
                                profile={"taxonomyVersion": 1, "language": "en", "parserVersion": "t", "degraded": False,
                                         "emotion": [], "stance": [], "topic": [], "tone": []},
                                degraded=False, fallback="none",
                                meta={"cacheHit": False, "available": True, "model": "m", "candidates": 0, "parserVersion": "t",
                                      "parseMs": 0, "embedMs": 0, "retrievalMs": 0, "queryHash": "h"})

    monkeypatch.setattr(meme_from_text_api, "get_pipeline", lambda: Pipeline())
    monkeypatch.setattr(meme_from_text_api, "settings", MagicMock(get=lambda key, default=None: {
        "search.meme_from_text.query_log.enabled": True, "parse.max_input_chars": 600}.get(key, default)))

    async with one_connection() as session:
        services = meme_from_text_api.get_meme_from_text_service(session)
        service = await anext(services)
        await service.search(MemeFromTextRequest(text=_WORD))
        await session.commit()

    assert len(await _history_ids(one_connection)) == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_the_image_route_gives_its_connection_back_before_the_file_is_streamed(one_connection, monkeypatch, tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"jpeg")
    monkeypatch.setattr(images_api, "image_exists", lambda filename: True)
    monkeypatch.setattr(images_api, "get_image_path", lambda filename: tmp_path / "a.jpg")
    monkeypatch.setattr(Storage.db, "AsyncSessionLocal", one_connection)      # the real get_async_db over the small pool
    pool = one_connection.kw["bind"].pool
    async with one_connection() as session:
        image_id = (await session.execute(select(OCRLemma.image_id).where(OCRLemma.lemma == _WORD))).scalar_one()
    api = FastAPI()
    api.include_router(images_api.router, prefix="/api")
    checked_out = []

    async def app(scope, receive, send):
        async def watching(message):
            if message["type"] == "http.response.start":
                checked_out.append(pool.checkedout())
            await send(message)

        await api(scope, receive, watching)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/api/images/{image_id}")

    assert response.status_code == 200 and response.content == b"jpeg"
    assert checked_out == [0]
