"""Discovery reports leave guest searches and guest impressions out unless asked (#342)."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, text

from Backend.app.services.discovery_report_service import DiscoveryReportService
from repository.discovery_report import DEFAULT_SOURCES, memes_report, misses_report, queries_report
from Storage.models import MemeImpression, PopularityAbsorption, SearchHistory, SearchNotFound
from tests.integration.test_popularity_repository import make_image
from tests.integration.test_rollout_preflight import become_readonly
from tools import discovery_report as cli

pytestmark = pytest.mark.asyncio(loop_scope="session")

ANCHOR = datetime(2026, 9, 1, tzinfo=timezone.utc)
T = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


async def hist(session, query, count, *, at=T, guest=False, client="web"):
    row = SearchHistory(searched_at=at, query=query, client=client, result_count=count, kind="search", guest=guest)
    session.add(row)
    await session.flush()
    return row.id


async def queries(session, **kwargs):
    return {row.query: row for row in await queries_report(session, **kwargs)}


async def misses(session, **kwargs):
    return {row.query: row for row in (await misses_report(session, **kwargs)).rows}


async def seed_queries(session):
    await hist(session, "both", 0)
    await hist(session, "both", 0, guest=True, at=T + timedelta(hours=1))
    await hist(session, "visitor", 0, guest=True)


async def test_queries_leave_guests_out_by_default(db_session):
    await seed_queries(db_session)
    rows = await queries(db_session)
    assert set(rows) == {"both"} and rows["both"].times == 1


async def test_queries_count_guests_when_asked(db_session):
    await seed_queries(db_session)
    rows = await queries(db_session, include_guests=True)
    assert set(rows) == {"both", "visitor"} and rows["both"].times == 2


async def test_a_guest_page_and_a_signed_in_page_are_not_one_search(db_session):
    await hist(db_session, "cat", 23)
    await hist(db_session, "cat", 3, guest=True, at=T + timedelta(minutes=2))
    assert (await queries(db_session, include_guests=True))["cat"].times == 1
    assert await queries(db_session) == {}


async def test_the_tail_page_rule_still_works_within_one_guest(db_session):
    await hist(db_session, "cat", 23, guest=True)
    await hist(db_session, "cat", 3, guest=True, at=T + timedelta(minutes=2))
    assert await queries(db_session, include_guests=True) == {}


async def anchor(session):
    session.add(SearchNotFound(search_history_id=uuid.uuid4(), created_at=ANCHOR))
    await session.flush()


async def test_misses_leave_guests_out_by_default_and_count_them_when_asked(db_session):
    await anchor(db_session)
    await hist(db_session, "mine", 5, client="android")
    await hist(db_session, "theirs", 5, client="android", guest=True, at=T + timedelta(hours=1))
    assert set(await misses(db_session)) == {"mine"}
    assert set(await misses(db_session, include_guests=True)) == {"mine", "theirs"}


async def test_guest_and_signed_in_rows_are_separate_miss_sessions(db_session):
    await anchor(db_session)
    await hist(db_session, "mine", 5, client="android")
    await hist(db_session, "theirs", 5, client="android", guest=True, at=T + timedelta(minutes=1))
    rows = await misses(db_session, include_guests=True)
    assert set(rows) == {"mine", "theirs"}
    assert rows["mine"].searches == 1.0 and rows["theirs"].searches == 1.0


async def seed_meme(session):
    image = await make_image(session, "a.jpg")
    await session.execute(insert(PopularityAbsorption).values(
        kind="absorb", source="hash_cross_corpus", winner_image_id=image.id, loser_image_id=None, weight=1))
    session.add_all([MemeImpression(image_id=image.id, rank=1, surface="search", guest=guest)
                     for guest in (False, True, True, True)])
    await session.flush()
    return image


async def test_memes_count_guest_impressions_only_when_asked(db_session):
    image = await seed_meme(db_session)
    rows, _ = await memes_report(db_session, window_days=30)
    assert (rows[0].image_id, rows[0].impressions, rows[0].impressions_window, rows[0].per_100) == (image.id, 1, 1, 100.0)
    rows, _ = await memes_report(db_session, window_days=30, include_guests=True)
    assert (rows[0].impressions, rows[0].impressions_window, rows[0].per_100) == (4, 4, 25.0)


async def test_the_impressions_filter_ignores_guest_views_by_default(db_session):
    await seed_meme(db_session)
    assert len((await memes_report(db_session, window_days=30, max_impressions=1))[0]) == 1
    assert (await memes_report(db_session, window_days=30, max_impressions=1, include_guests=True))[0] == []


@pytest.mark.parametrize("include_guests", [False, True])
async def test_a_database_without_the_guest_columns_reports_everything(db_session, include_guests):
    await seed_meme(db_session)
    await anchor(db_session)
    await hist(db_session, "lost", 0, client="android", guest=True)
    await db_session.execute(text("ALTER TABLE search_history DROP COLUMN guest"))
    await db_session.execute(text("ALTER TABLE meme_impressions DROP COLUMN guest"))
    rows, available = await memes_report(db_session, window_days=30, include_guests=include_guests)
    assert available and rows[0].impressions == 4
    assert set(await queries(db_session, include_guests=include_guests)) == {"lost"}
    assert set(await misses(db_session, include_guests=include_guests)) == {"lost"}


async def test_the_service_passes_the_choice_on(db_session):
    await seed_meme(db_session)
    await anchor(db_session)
    await hist(db_session, "theirs", 0, client="android", guest=True)
    service = DiscoveryReportService(db_session)
    meme_args = dict(window_days=30, sources=DEFAULT_SOURCES, min_redrops=1, max_impressions=None, sort="per_100",
                     limit=50)
    query_args = dict(kind="search", max_results=3, include_degraded=False, since_days=None, min_times=1,
                      sort="times", limit=50)
    miss_args = dict(gap_minutes=5, kind="search", since_days=None, min_times=1, explicit_only=False, sort="times",
                     limit=50)
    assert (await service.memes(**meme_args))["items"][0]["impressions"] == 1
    assert (await service.memes(**meme_args, include_guests=True))["items"][0]["impressions"] == 4
    assert (await service.queries(**query_args))["items"] == []
    assert len((await service.queries(**query_args, include_guests=True))["items"]) == 1
    assert (await service.misses(**miss_args))["items"] == []
    assert len((await service.misses(**miss_args, include_guests=True))["items"]) == 1


@pytest.mark.parametrize("command", ["queries", "misses", "memes"])
async def test_the_command_takes_include_guests(db_session, capsys, command):
    await seed_meme(db_session)
    await anchor(db_session)
    await hist(db_session, "theirquery", 0, client="android", guest=True)
    await become_readonly(db_session)
    marker = {"queries": "theirquery", "misses": "theirquery", "memes": " 4 "}[command]
    assert await cli._run_session(db_session, cli.build_parser().parse_args([command, "--env", "general"])) == 0
    assert marker not in capsys.readouterr().out
    args = cli.build_parser().parse_args([command, "--env", "general", "--include-guests"])
    assert await cli._run_session(db_session, args) == 0
    assert marker in capsys.readouterr().out


async def test_a_guest_row_between_two_signed_in_ones_does_not_split_their_miss_session(db_session):
    await anchor(db_session)
    await hist(db_session, "mine", 5, client="android")
    await hist(db_session, "theirs", 5, client="android", guest=True, at=T + timedelta(minutes=1))
    await hist(db_session, "mine", 5, client="android", at=T + timedelta(minutes=2))
    mine = (await misses(db_session, include_guests=True))["mine"]
    assert (mine.times, mine.searches) == (1, 2.0)


async def test_a_guest_row_does_not_bridge_the_gap_between_two_signed_in_miss_sessions(db_session):
    await anchor(db_session)
    await hist(db_session, "mine", 5, client="android")
    await hist(db_session, "theirs", 5, client="android", guest=True, at=T + timedelta(minutes=4))
    await hist(db_session, "mine", 5, client="android", at=T + timedelta(minutes=8))
    mine = (await misses(db_session, include_guests=True, gap_minutes=5))["mine"]
    assert (mine.times, mine.searches) == (2, 1.0)
