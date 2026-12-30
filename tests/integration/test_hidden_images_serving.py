"""
Integration tests (#343): on prod a hidden image leaves every query that serves memes; on dev nothing is filtered.
Spec: docs/superpowers/specs/2026-12-30-hide-meme-design.md. Requires a live PostgreSQL with pgvector (conftest.py).

Every list assertion says both halves: the hidden image is absent AND an identical visible one is there, so a query
that returns nothing at all cannot pass.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

import config.stage
from Backend.app.repositories.concept_repository import ConceptRepository
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.repositories.recommendations_repository import RecommendationsRepository
from Backend.app.services.meme_from_text_service import MemeFromTextService
from repository.meme_profiles import MemeProfileRepository, ProfileData, ProfileMeta
from repository.meme_retrieval import MemeRetrievalRepository
from retrieval.model import Filters
from Storage.models import (
    EMBEDDING_DIM, PROFILE_EMBEDDING_DIM, TEXT_EMBEDDING_DIM, Concept, ConceptImage, ConceptImageSet, DescriptionNote,
    DescriptionNoteEmbedding, Embedding, HiddenImage, Image, ImageDescription, ImageDescriptionEmbedding, ImageTag,
    OCRLemma, OCRText, PopularityAbsorption,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODEL = "bge-large"
WORD = "zebra"
TAG_KEY = "hide-test"
BIG = 1_000_000  # popularity and gain far above anything another test leaves behind
_T0 = datetime(2031, 1, 1, 12, 0, 0)


def _vec(size):
    return [1.0] + [0.0] * (size - 1)


async def _image(session, minutes):
    """An active image that every serving query can find."""
    image = Image(filename=f"{uuid.uuid4()}.jpg", status="active", created_at=_T0 + timedelta(minutes=minutes),
                  popularity=BIG)
    session.add(image)
    await session.flush()
    description = ImageDescription(image_id=image.id, prompt_key="p", model_used="m", text="a description")
    session.add_all([
        description,
        OCRText(image_id=image.id, text=WORD, confidence=0.99),
        OCRLemma(image_id=image.id, lemma=WORD),
        ImageTag(image_id=image.id, key=TAG_KEY, value="yes", source="OCR"),
        Embedding(image_id=image.id, embedding=_vec(EMBEDDING_DIM)),
        DescriptionNote(image_id=image.id, text="a note"),
        PopularityAbsorption(kind="absorb", source="cluster_review", loser_image_id=uuid.uuid4(),
                             winner_image_id=image.id, weight=BIG, created_at=datetime.now(timezone.utc)),
    ])
    await session.flush()
    session.add_all([
        ImageDescriptionEmbedding(image_description_id=description.id, embedding=_vec(TEXT_EMBEDDING_DIM)),
        DescriptionNoteEmbedding(description_note_id=image.id, embedding=_vec(TEXT_EMBEDDING_DIM)),
    ])
    profiles = MemeProfileRepository(session)
    await profiles.save_profile(image.id, ProfileData("a situation", None, "Use when it fits.", {}),
                                ProfileMeta(2, "text-model", "p2-test", "f" * 64, False))
    await profiles.save_situation_embedding(image.id, _vec(PROFILE_EMBEDDING_DIM), MODEL, "digest-1")
    await session.flush()
    return image


def _hide_row(image_id, **overrides):
    values = dict(image_id=image_id, hidden_by=uuid.uuid4())
    values.update(overrides)
    return HiddenImage(**values)


@pytest_asyncio.fixture(loop_scope="session")
async def world(db_session):
    source = await _image(db_session, 0)
    shown = await _image(db_session, 1)
    gone = await _image(db_session, 2)
    concept = Concept(name=f"c-{uuid.uuid4()}")
    db_session.add(concept)
    await db_session.flush()
    image_set = ConceptImageSet(concept_id=concept.id, name="s", directory="d")
    db_session.add(image_set)
    await db_session.flush()
    db_session.add(ConceptImage(concept_image_set_id=image_set.id, filename="f.jpg", embedding=_vec(EMBEDDING_DIM)))
    db_session.add(_hide_row(gone.id, note="n"))
    await db_session.flush()
    return SimpleNamespace(session=db_session, source=source, shown=shown, gone=gone, concept=concept)


@pytest.fixture(autouse=True)
def prod(monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "prod")


def _check(world, ids):
    ids = set(ids)
    assert world.shown.id in ids
    assert world.gone.id not in ids


async def _browse(world, q=None, tags=None, cursor=(None, None), limit=50):
    return await ImageRepository(world.session).search(q, tags or {}, cursor[0], cursor[1], limit)


async def test_browse_search_and_facets(world):
    rows, _ = await _browse(world)
    _check(world, [r.id for r in rows])
    rows, _ = await _browse(world, q=WORD)
    _check(world, [r.id for r in rows])
    rows, facets = await _browse(world, tags={TAG_KEY: {"yes"}})
    _check(world, [r.id for r in rows])
    assert facets[TAG_KEY]["yes"] == 2  # source and shown


async def test_trending_all_and_30d(world):
    repo = ImageRepository(world.session)
    _check(world, [r.id for r in await repo.get_trending(None, None, None, 50, min_popularity=BIG)])
    _check(world, [r.id for r in await repo.get_trending_window(None, None, None, 50)])


async def test_similar_candidates_all_four_sources(world):
    repo, source = ImageRepository(world.session), world.source.id
    _check(world, [r[0] for r in await repo.get_similar(source, _vec(EMBEDDING_DIM), limit=50)])
    _check(world, [r[0] for r in await repo.get_similar_by_note(source, _vec(TEXT_EMBEDDING_DIM), limit=50)])
    _check(world, [r[0] for r in await repo.get_similar_by_description(source, limit=50)])
    _check(world, [r[0] for r in await repo.get_similar_by_description_all(source, limit=50)])


async def test_recommendations_with_and_without_q(world):
    repo = RecommendationsRepository(world.session)
    for q in (None, WORD):
        rows = await repo.get_recommendations(q, seed=1, last_hash=None, limit=1000)
        _check(world, [r[0] for r in rows])


async def test_concept_top_images(world):
    rows = await ConceptRepository(world.session).top_images_for_concept(world.concept.id, threshold=0.5, limit=50)
    _check(world, [r[0] for r in rows])


@pytest.mark.parametrize("kwargs", [
    {"query_vector": _vec(PROFILE_EMBEDDING_DIM), "lexical_text": None},
    {"query_vector": None, "lexical_text": WORD},
])
async def test_meme_from_text_candidates(world, kwargs):
    candidates = await MemeRetrievalRepository(world.session).generate_candidates(
        query_axes={}, neighbours=None, filters=Filters(), restrict_ids=None, model_name=MODEL, situation_k=50,
        axis_k=50, lexical_k=50, total_cap=100, **kwargs)
    _check(world, [uuid.UUID(c.image_id) for c in candidates])


async def test_reply_search_drops_a_hidden_meme_from_cached_candidates(world):
    """The pipeline caches candidate ids: a meme hidden after the first page must not be hydrated."""
    service = MemeFromTextService(None, MemeRetrievalRepository(world.session), ImageRepository(world.session))
    items = [{"imageId": str(world.shown.id)}, {"imageId": str(world.gone.id)}]
    await service._hydrate(items)
    assert [item["meme"]["id"] for item in items] == [str(world.shown.id)]


async def test_lookups_about_a_hidden_image_answer_as_for_an_unknown_one(world):
    repo, gone = ImageRepository(world.session), str(world.gone.id)
    for lookup in (repo.get_filename, repo.get_status, repo.get_popularity, repo.get_share_info, repo.get_embedding,
                   repo.get_description_note_embedding):
        assert await lookup(gone) is None, lookup.__name__
    assert await repo.get_descriptions(gone) == [] and await repo.get_descriptions(gone, public_only=True) == []
    assert await repo.has_description_embedding(gone) is False
    assert await repo.has_text_embedding(gone) is False
    assert await ConceptRepository(world.session).top_concepts_for_image(gone) is None
    assert await repo.get_filename(str(world.shown.id)) == world.shown.filename
    assert await ConceptRepository(world.session).top_concepts_for_image(str(world.shown.id)) is not None


async def test_other_spellings_of_the_id(world):
    repo = ImageRepository(world.session)
    for spelling in (str(world.gone.id).upper(), world.gone.id.hex):
        assert await repo.get_filename(spelling) is None, spelling


async def test_hide_between_pages(world):
    first, _ = await _browse(world, tags={TAG_KEY: {"yes"}}, limit=1)
    assert first[0].id == world.shown.id  # the newest visible one
    world.session.add(_hide_row(world.source.id))  # the one page 2 would hold
    await world.session.flush()
    second, _ = await _browse(world, tags={TAG_KEY: {"yes"}}, cursor=(first[0].created_at, first[0].id), limit=1)
    assert [r.id for r in second] == []


async def test_dev_shows_everything(world, monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    rows, _ = await _browse(world, tags={TAG_KEY: {"yes"}})
    assert world.gone.id in [r.id for r in rows]
    assert await ImageRepository(world.session).get_filename(str(world.gone.id)) == world.gone.filename
    assert world.gone.id in [r.id for r in await ImageRepository(world.session).get_trending_window(None, None, None, 50)]


async def test_unhidden_comes_back(world):
    from sqlalchemy import update

    await world.session.execute(update(HiddenImage).where(HiddenImage.image_id == world.gone.id)
                                .values(unhidden_at=datetime.now(timezone.utc), unhidden_by=uuid.uuid4()))
    rows, _ = await _browse(world)
    assert world.gone.id in [r.id for r in rows]
    assert await ImageRepository(world.session).get_filename(str(world.gone.id)) == world.gone.filename
