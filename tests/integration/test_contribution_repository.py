"""ContributionRepository on a real database (auth A4, Task 2): supersede order vs the partial unique index, and the two-tab race.

Rows use random user and image ids (the table has no foreign keys) and the committed ones are deleted by those ids only.
"""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.repositories.contribution_repository import ContributionRepository
from Storage.models import Contribution

pytestmark = pytest.mark.asyncio(loop_scope="session")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


async def test_supersede_closes_the_old_row_before_inserting(db_session):
    repo = ContributionRepository(db_session)
    user, image = uuid.uuid4(), uuid.uuid4()
    first, superseded = await repo.submit(user, image, "note", {"text": "a"}, "h1", NOW)
    assert superseded is False
    second, superseded = await repo.submit(user, image, "note", {"text": "b"}, "h2", NOW)
    assert superseded is True
    await db_session.refresh(first)
    assert (first.status, first.superseded_by, first.payload) == ("superseded", second.id, {"text": "a"})
    assert second.status == "pending" and second.created_at == NOW


async def test_other_kind_user_and_image_are_not_touched(db_session):
    repo = ContributionRepository(db_session)
    user, image = uuid.uuid4(), uuid.uuid4()
    a, _ = await repo.submit(user, image, "note", {"text": "a"}, "h", NOW)
    f, _ = await repo.submit(user, image, "flag", {"reason": "other"}, "h", NOW)
    o, _ = await repo.submit(uuid.uuid4(), image, "note", {"text": "a"}, "h", NOW)
    i, _ = await repo.submit(user, uuid.uuid4(), "note", {"text": "a"}, "h", NOW)
    for row in (a, f, o, i):
        await db_session.refresh(row)
        assert row.status == "pending"


async def test_count_since_and_list_mine_on_real_rows(db_session):
    repo = ContributionRepository(db_session)
    user = uuid.uuid4()
    for n in range(3):
        await repo.submit(user, uuid.uuid4(), "note", {"text": str(n)}, "h", NOW.replace(minute=n))
    assert await repo.count_since(user, NOW.replace(minute=1)) == 2
    rows = await repo.list_mine(user, None, None, 2)
    assert [r.created_at.minute for r in rows] == [2, 1]
    rest = await repo.list_mine(user, "note", (rows[-1].created_at, rows[-1].id), 5)
    assert [r.created_at.minute for r in rest] == [0]


async def test_concurrent_submit_leaves_one_pending(db_engine):
    user, image = uuid.uuid4(), uuid.uuid4()
    results = []

    async def tab(text, hold):
        async with AsyncSession(db_engine, expire_on_commit=False) as session:
            repo = ContributionRepository(session)
            if hold:
                await asyncio.sleep(hold)
            row, _ = await repo.submit(user, image, "note", {"text": text}, text, NOW)
            await asyncio.sleep(0.2)   # keep the transaction open so the other tab hits the index or the row lock
            await session.commit()
            results.append(row.id)

    try:
        # no pending row exists yet: nothing to lock, so both tabs insert and one loses on the unique index
        await asyncio.gather(tab("one", 0), tab("two", 0.05))
        async with AsyncSession(db_engine) as session:
            rows = (await session.execute(select(Contribution).where(Contribution.user_id == user))).scalars().all()
            pending = [r for r in rows if r.status == "pending"]
            assert len(rows) == 2 and len(pending) == 1
            loser = next(r for r in rows if r.status == "superseded")
            assert loser.superseded_by == pending[0].id

        # a pending row exists: both tabs lock it; the second must see the first's replacement, not the old row
        await asyncio.gather(tab("three", 0), tab("four", 0.05))
        async with AsyncSession(db_engine) as session:
            rows = (await session.execute(select(Contribution).where(Contribution.user_id == user))).scalars().all()
            assert len(rows) == 4 and sum(1 for r in rows if r.status == "pending") == 1
            by_id = {r.id: r for r in rows}
            for r in rows:
                if r.status == "superseded":
                    assert by_id[r.superseded_by].created_at >= r.created_at
    finally:
        async with AsyncSession(db_engine) as session:
            await session.execute(delete(Contribution).where(Contribution.user_id == user))
            await session.commit()
