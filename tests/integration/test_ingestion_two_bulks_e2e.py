"""End-to-end: two ingestion bulks over real (tiny) image files (ingestion bulks epic, task 11).

Real code: Stage 1 (batch.ingest_hash_dedup.start_bulk, with --limit), Stage 1.5 (validate_bulk), duplicate
discovery (run_tier, both tiers), the review service (IngestionService list/resolve), promote and abort, merge.
Faked: only the expensive enrichment -- `embeddings` rows are inserted directly with vectors the test controls
(OCR text, classification and OCR-text embeddings are not needed by the CLIP probe, so none are inserted).
Needs the dedicated test database (tests/integration/conftest.py); the files live under tmp_path.

The spec's Review Focus items covered here: 1 (a near-duplicate pair split across two bulks is one row, visible in
both reviews, and blocks promotion until one decision settles it), 2 (merge rules), 4 (abort isolation); plus
the per-bulk job guard and the `--status pending` scoping.
"""
import os
from io import BytesIO

import pytest
from PIL import Image as PILImage
from sqlalchemy import select, text

from Backend.app.repositories.ingestion_repository import IngestionRepository
from Backend.app.services.ingestion_service import IngestionService
from batch.ingest_abort import abort_bulk
from batch.ingest_find_duplicates import run_tier
from batch.ingest_hash_dedup import start_bulk
from batch.ingest_promote import get_promotable_ids, promote_bulk
from batch.ingest_validate_formats import validate_bulk
from repository.batch_runs import BatchAlreadyRunningError, BatchRunRepository
from repository.images import pending_scope_bulk_ids, status_condition
from repository.ingestion_bulks import BulkResolutionError, IngestionBulkRepository
from Storage.models import Embedding, Image, IngestionBulk
from tests.integration.conftest import make_bulk

_DIM = 512
_TIER_A, _TIER_B = 0.05, 0.12
_K = 20


def _unit(i: int) -> list[float]:
    vec = [0.0] * _DIM
    vec[i] = 1.0
    return vec


def _near(i: int, j: int, distance: float) -> list[float]:
    """A vector at exactly this cosine distance from _unit(i)."""
    vec = [0.0] * _DIM
    vec[i] = 1 - distance
    vec[j] = (1 - (1 - distance) ** 2) ** 0.5
    return vec


def _png(color) -> bytes:
    buffer = BytesIO()
    PILImage.new("RGB", (8, 8), color).save(buffer, "PNG")
    return buffer.getvalue()


def _dirs(tmp_path):
    inbox, base = tmp_path / "inbox", tmp_path / "base"
    inbox.mkdir()
    base.mkdir()
    return inbox, base


# Six distinct tiny PNGs; mtime order is the file number (0 oldest). meme_0 and meme_3 are byte-different but
# visually near (one colour channel off by one): the duplicate pair split across the two bulks.
_COLORS = [(200, 10, 10), (10, 200, 10), (10, 10, 200), (201, 10, 10), (90, 90, 10), (10, 90, 90)]


def _drop_six(inbox) -> None:
    for i, color in enumerate(_COLORS):
        path = inbox / f"meme_{i}.png"
        path.write_bytes(_png(color))
        os.utime(path, (1_000_000 + i, 1_000_000 + i))


async def _ids(session, bulk_id) -> dict[str, object]:
    rows = await session.execute(select(Image.filename, Image.id).where(Image.ingestion_batch_id == bulk_id))
    return {name: image_id for name, image_id in rows.all()}


async def _embed(session, image_id, vector) -> None:
    session.add(Embedding(image_id=image_id, embedding=vector))
    await session.flush()


async def _pair_rows(session):
    rows = await session.execute(text("SELECT image_id1, image_id2, distance FROM tmp_duplicates"))
    return [(frozenset((r.image_id1, r.image_id2)), r.distance) for r in rows]


def _service(session) -> IngestionService:
    return IngestionService(IngestionRepository(session))


def _member_ids(page) -> set[str]:
    return {m["image_id"] for item in page["items"] for m in item["members"]}


async def _start_two_bulks(session, tmp_path, validate: bool = True):
    """Stage 1 (limit 3, then the rest) and Stage 1.5 over six real files. Returns (inbox, base, A, B, a, b)
    where a and b map file name -> image id for bulk A (meme_0..2) and bulk B (meme_3..5)."""
    inbox, base = _dirs(tmp_path)
    _drop_six(inbox)
    bulk_a = await start_bulk(session, str(inbox), str(base), limit=3, name="bulk-a")
    bulk_b = await start_bulk(session, str(inbox), str(base), name="bulk-b")
    if validate:
        await validate_bulk(session, str(base), bulk_a)
        await validate_bulk(session, str(base), bulk_b)
    return inbox, base, bulk_a, bulk_b, await _ids(session, bulk_a), await _ids(session, bulk_b)


async def _embed_bulk(session, ids: dict, vectors: dict[str, list[float]]) -> None:
    for name, vector in vectors.items():
        await _embed(session, ids[name], vector)


# a: meme_0 u(0), meme_1 u(1), meme_2 u(2) (or 0.02 from meme_1 when `a_pair`);
# b: meme_3 0.01 from meme_0 (the cross-bulk Tier A pair), meme_4 u(3), meme_5 0.08 from meme_4 (a Tier B band pair).
def _vectors_a(a_pair: bool = False) -> dict:
    return {"meme_0.png": _unit(0), "meme_1.png": _unit(1),
            "meme_2.png": _near(1, 2, 0.02) if a_pair else _unit(2)}


def _vectors_b() -> dict:
    return {"meme_3.png": _near(0, 4, 0.01), "meme_4.png": _unit(5), "meme_5.png": _near(5, 6, 0.08)}


# -- 1. Stage 1 with a limit, two bulks, cross-bulk hash dedup -------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_limit_claims_oldest_three_and_a_dropped_again_file_is_registered_once(db_session, tmp_path):
    inbox, base = _dirs(tmp_path)
    _drop_six(inbox)

    bulk_a = await start_bulk(db_session, str(inbox), str(base), limit=3, name="bulk-a")

    assert sorted(os.listdir(inbox)) == ["meme_3.png", "meme_4.png", "meme_5.png"]
    assert set(await _ids(db_session, bulk_a)) == {"meme_0.png", "meme_1.png", "meme_2.png"}
    assert all((base / name).exists() for name in ("meme_0.png", "meme_1.png", "meme_2.png"))

    bulk_b = await start_bulk(db_session, str(inbox), str(base), name="bulk-b")

    assert os.listdir(inbox) == []
    assert set(await _ids(db_session, bulk_b)) == {"meme_3.png", "meme_4.png", "meme_5.png"}
    for bulk_id in (bulk_a, bulk_b):
        bulk = await db_session.get(IngestionBulk, bulk_id)
        assert (bulk.status, bulk.stage) == ("open", "hash_dedup")
        assert bulk.stats["registered"] == 3
    with pytest.raises(BulkResolutionError) as err:
        await IngestionBulkRepository(db_session).resolve(None)
    assert err.value.code == "bulk_required"

    # The same content as bulk A's meme_0 dropped again (plus one new file), joined into bulk B: registered once.
    (inbox / "again.png").write_bytes(_png(_COLORS[0]))
    (inbox / "new.png").write_bytes(_png((5, 5, 5)))
    await start_bulk(db_session, str(inbox), str(base), bulk_id=bulk_b)

    assert os.listdir(inbox / "duplicates") == ["again.png"]
    assert set(await _ids(db_session, bulk_b)) == {"meme_3.png", "meme_4.png", "meme_5.png", "new.png"}
    total = (await db_session.execute(
        select(Image.id).where(Image.ingestion_batch_id.in_([bulk_a, bulk_b])))).all()
    assert len(total) == 7
    assert (await db_session.get(IngestionBulk, bulk_b)).stats["hash_duplicates_cross_corpus"] == 1


# -- 2. Review Focus 1: a pair split across the two bulks ------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_cross_bulk_pair_is_one_row_seen_by_both_reviews_and_one_decision_settles_it(db_session, tmp_path):
    _, _, bulk_a, bulk_b, a, b = await _start_two_bulks(db_session, tmp_path)
    for bulk_id in (bulk_a, bulk_b):
        assert (await db_session.get(IngestionBulk, bulk_id)).stage == "format_validation"

    # A's embeddings first and A's discovery: B's sibling has no embedding yet, so nothing is found.
    await _embed_bulk(db_session, a, _vectors_a())
    _, inserted = await run_tier(db_session, "tier_a", _K, _TIER_A, bulk_a)
    assert inserted == 0 and await _pair_rows(db_session) == []
    # Then B's embeddings and B's discovery finds the pair; A's discovery again adds nothing (one row).
    await _embed_bulk(db_session, b, _vectors_b())
    _, inserted = await run_tier(db_session, "tier_a", _K, _TIER_A, bulk_b)
    assert inserted == 1
    _, inserted = await run_tier(db_session, "tier_a", _K, _TIER_A, bulk_a)
    assert inserted == 0
    pair = frozenset((a["meme_0.png"], b["meme_3.png"]))
    rows = await _pair_rows(db_session)
    assert [p for p, _ in rows] == [pair] and abs(rows[0][1] - 0.01) < 0.002
    for bulk_id in (bulk_a, bulk_b):
        assert (await db_session.get(IngestionBulk, bulk_id)).stage == "tier_a_review"

    service = _service(db_session)
    for bulk_id in (bulk_a, bulk_b):
        assert _member_ids(await service.list_clusters("tier_a", batch_id=bulk_id)) == {str(i) for i in pair}

    # Tier B for bulk B finds its own band pair (0.08), which bulk A's review does not show.
    await run_tier(db_session, "tier_b", _K, _TIER_B, bulk_b)
    assert len(await _pair_rows(db_session)) == 2
    tier_b_page = await service.list_tier_b_review(batch_id=bulk_b)
    assert {i["image"]["image_id"] for i in tier_b_page["items"]} <= {str(b["meme_4.png"]), str(b["meme_5.png"])}
    assert len(tier_b_page["items"]) >= 1
    assert (await service.list_tier_b_review(batch_id=bulk_a))["items"] == []

    # Promote needs Tier B discovery on the bulk first; A's finds nothing new (its only near pair is the Tier A one).
    with pytest.raises(BulkResolutionError) as err:
        await promote_bulk(db_session, bulk_a, _TIER_B)
    assert err.value.code == "not_ready"
    await run_tier(db_session, "tier_b", _K, _TIER_B, bulk_a)
    assert len(await _pair_rows(db_session)) == 2
    assert (await service.list_tier_b_review(batch_id=bulk_a))["items"] == []

    # Neither image of the pair is promotable; promoting A leaves its half pending.
    repo = IngestionRepository(db_session)
    assert set(await get_promotable_ids(repo, bulk_a, _TIER_B)) == {a["meme_1.png"], a["meme_2.png"]}
    promoted, remaining = await promote_bulk(db_session, bulk_a, _TIER_B)
    assert set(promoted) == {a["meme_1.png"], a["meme_2.png"]} and remaining == 1
    assert (await db_session.get(Image, a["meme_0.png"])).status == "pending"
    assert (await db_session.get(IngestionBulk, bulk_a)).status == "open"
    assert a["meme_0.png"] not in await get_promotable_ids(repo, bulk_a, _TIER_B)
    assert b["meme_3.png"] not in await get_promotable_ids(repo, bulk_b, _TIER_B)

    # One decision from A's side settles it for both bulks.
    result = await service.resolve("tier_a", [{"image_id": a["meme_0.png"], "decision": "keep"}], batch_id=bulk_a)
    assert result["kept"] == [str(a["meme_0.png"])]
    for bulk_id in (bulk_a, bulk_b):
        assert (await service.list_clusters("tier_a", batch_id=bulk_id))["items"] == []
    assert await get_promotable_ids(repo, bulk_a, _TIER_B) == [a["meme_0.png"]]
    assert b["meme_3.png"] in await get_promotable_ids(repo, bulk_b, _TIER_B)

    # Promote clears it: A completes; B promotes its settled image (its Tier B band pair still blocks two).
    promoted, remaining = await promote_bulk(db_session, bulk_a, _TIER_B)
    assert promoted == [a["meme_0.png"]] and remaining == 0
    assert (await db_session.get(IngestionBulk, bulk_a)).status == "completed"
    promoted_b, remaining_b = await promote_bulk(db_session, bulk_b, _TIER_B)
    assert promoted_b == [b["meme_3.png"]] and remaining_b == 2
    assert (await db_session.get(IngestionBulk, bulk_b)).status == "open"


# -- 3. Review Focus 4: abort isolation ------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_abort_of_one_bulk_leaves_the_other_untouched_and_it_can_still_complete(db_session, tmp_path):
    inbox, base, bulk_a, bulk_b, a, b = await _start_two_bulks(db_session, tmp_path)
    await _embed_bulk(db_session, a, _vectors_a(a_pair=True))
    await _embed_bulk(db_session, b, _vectors_b())
    await run_tier(db_session, "tier_a", _K, _TIER_A, bulk_a)
    await run_tier(db_session, "tier_a", _K, _TIER_A, bulk_b)
    cross = frozenset((a["meme_0.png"], b["meme_3.png"]))
    own = frozenset((a["meme_1.png"], a["meme_2.png"]))
    assert {p for p, _ in await _pair_rows(db_session)} == {cross, own}

    bulk, metrics = await abort_bulk(db_session, str(inbox), str(base), bulk_b)

    assert bulk.id == bulk_b
    assert metrics.counters_dict() == {"moved_back": 3, "unregistered": 3}
    assert sorted(os.listdir(inbox)) == ["meme_3.png", "meme_4.png", "meme_5.png"]  # B's files are back
    assert (await db_session.get(IngestionBulk, bulk_b)).status == "aborted"
    assert (await _ids(db_session, bulk_b)) == {}
    # A's images, files and its own pair are untouched; the pair that involved B's image went with it.
    assert set(await _ids(db_session, bulk_a)) == set(a)
    assert all((base / name).exists() for name in a)
    assert not any((base / name).exists() for name in b)
    assert {(await db_session.get(Image, i)).status for i in a.values()} == {"pending"}
    assert {p for p, _ in await _pair_rows(db_session)} == {own}
    assert (await db_session.get(IngestionBulk, bulk_a)).status == "open"

    # A can still be reviewed and promoted to completed.
    service = _service(db_session)
    assert _member_ids(await service.list_clusters("tier_a", batch_id=bulk_a)) == {str(i) for i in own}
    await service.resolve("tier_a", [{"image_id": a["meme_1.png"], "decision": "keep"}], batch_id=bulk_a)
    await run_tier(db_session, "tier_b", _K, _TIER_B, bulk_a)
    promoted, remaining = await promote_bulk(db_session, bulk_a, _TIER_B)
    assert set(promoted) == set(a.values()) and remaining == 0
    assert (await db_session.get(IngestionBulk, bulk_a)).status == "completed"


# -- 4. merge --------------------------------------------------------------------------------------------------


async def _bulk_with_image(session, stage="hash_dedup"):
    bulk_id = await make_bulk(session, stage=stage)
    image = Image(filename=f"{bulk_id}.png", status="pending", ingestion_batch_id=bulk_id)
    session.add(image)
    await session.flush()
    return bulk_id, image.id


@pytest.mark.asyncio(loop_scope="session")
async def test_merge_same_stage_repoints_images_and_marks_the_source_merged(db_session):
    source, source_image = await _bulk_with_image(db_session, "tier_a_review")
    target, target_image = await _bulk_with_image(db_session, "tier_a_review")

    merged = await IngestionBulkRepository(db_session).merge(source, target)

    assert merged.id == target
    assert (await db_session.get(Image, source_image)).ingestion_batch_id == target
    assert (await db_session.get(Image, target_image)).ingestion_batch_id == target
    row = await db_session.get(IngestionBulk, source)
    assert (row.status, row.merged_into) == ("merged", target) and row.completed_at is not None
    assert (await db_session.get(IngestionBulk, target)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
async def test_merge_across_different_stages_is_refused(db_session):
    source, source_image = await _bulk_with_image(db_session, "hash_dedup")
    target, _ = await _bulk_with_image(db_session, "format_validation")

    with pytest.raises(BulkResolutionError) as err:
        await IngestionBulkRepository(db_session).merge(source, target)

    assert err.value.code == "not_open"
    assert (await db_session.get(Image, source_image)).ingestion_batch_id == source
    assert (await db_session.get(IngestionBulk, source)).status == "open"


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("running_on", ["source", "target"])
async def test_merge_is_refused_while_a_stage_level_job_runs_on_either_bulk(db_session, running_on):
    source, source_image = await _bulk_with_image(db_session)
    target, _ = await _bulk_with_image(db_session)
    await BatchRunRepository(db_session).create_run(
        kind="ingest_promote", trigger="manual", bulk_id=source if running_on == "source" else target)

    with pytest.raises(BulkResolutionError) as err:
        await IngestionBulkRepository(db_session).merge(source, target)

    assert err.value.code == "busy"
    assert (await db_session.get(Image, source_image)).ingestion_batch_id == source
    assert (await db_session.get(IngestionBulk, source)).status == "open"


# -- 5. the per-bulk job guard ---------------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_second_stage_level_run_on_a_bulk_is_refused_but_the_other_bulk_is_free(db_session):
    bulk_a, bulk_b = await make_bulk(db_session), await make_bulk(db_session)
    runs = BatchRunRepository(db_session)
    await runs.create_run(kind="ingest_promote", trigger="manual", bulk_id=bulk_a)

    # The same kind again for the same bulk, and a different stage-level kind for the same bulk: refused.
    for kind in ("ingest_promote", "ingest_text_filter"):
        with pytest.raises(BatchAlreadyRunningError):
            async with db_session.begin_nested():  # the failed flush only rolls back this savepoint
                await runs.create_run(kind=kind, trigger="manual", bulk_id=bulk_a)
    # Another bulk is free for a stage-level job of another kind (the same kind stays one-at-a-time per kind,
    # the spec's non-goal), and a run attached to no bulk is not a stage-level conflict.
    assert await runs.create_run(kind="ingest_text_filter", trigger="manual", bulk_id=bulk_b) is not None


# -- 6. `--status pending` scoping -----------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="session")
async def test_pending_scope_skips_a_bulk_still_in_hash_dedup(db_session, tmp_path):
    inbox, base = _dirs(tmp_path)
    for i in range(2):
        (inbox / f"meme_{i}.png").write_bytes(_png(_COLORS[i]))
        os.utime(inbox / f"meme_{i}.png", (1_000_000 + i, 1_000_000 + i))
    bulk_x = await start_bulk(db_session, str(inbox), str(base), limit=1)  # stays at hash_dedup
    bulk_y = await start_bulk(db_session, str(inbox), str(base))
    await validate_bulk(db_session, str(base), bulk_y)  # past format validation
    x, y = await _ids(db_session, bulk_x), await _ids(db_session, bulk_y)
    assert (await db_session.get(IngestionBulk, bulk_x)).stage == "hash_dedup"

    scoped = set((await db_session.execute(select(Image.id).where(status_condition("pending")))).scalars())

    assert scoped == set(y.values())
    assert await pending_scope_bulk_ids(db_session) == {bulk_y}
    # An explicit bulk id is honoured as asked (the caller named it).
    explicit = set((await db_session.execute(select(Image.id).where(status_condition("pending", bulk_x)))).scalars())
    assert explicit == set(x.values())
