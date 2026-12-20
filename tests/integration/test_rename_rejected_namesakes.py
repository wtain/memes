"""
Integration tests for batch/rename_rejected_namesakes.py against a real database (see tests/integration/conftest.py).
Filenames carry a random prefix so rows of other tests never collide with them.
"""
import uuid

import pytest
from sqlalchemy import select

from batch.rename_rejected_namesakes import apply_plan, find_colliding_rows, plan_renames
from Storage.models import Image


def _name():
    return f"{uuid.uuid4().hex}.jpg"


async def _filename(session, image_id):
    return (await session.execute(select(Image.filename).where(Image.id == image_id))).scalar_one()


async def _mine(session, names):
    lowered = {n.lower() for n in names}
    return [r for r in await find_colliding_rows(session) if r.filename.lower() in lowered]


@pytest.mark.asyncio(loop_scope="session")
async def test_renames_the_rejected_row_and_leaves_the_live_one(db_session):
    name = _name()
    rejected = Image(filename=name, status="rejected")
    live = Image(filename=name.upper(), status="pending")  # same name, other case
    db_session.add_all([rejected, live])
    await db_session.flush()

    plan = plan_renames(await _mine(db_session, [name]))
    assert await apply_plan(db_session, plan) == 1
    await db_session.flush()

    assert await _filename(db_session, live.id) == name.upper()
    assert await _filename(db_session, rejected.id) == f"{name[:-4]}.rejected-{rejected.id.hex[:8]}.jpg"
    assert await _mine(db_session, [name]) == []  # nothing collides any more
    assert plan_renames(await _mine(db_session, [name])).renames == []  # idempotent


@pytest.mark.asyncio(loop_scope="session")
async def test_a_stale_plan_does_not_touch_a_row_that_is_no_longer_rejected(db_session):
    name = _name()
    was_rejected = Image(filename=name, status="rejected")
    live = Image(filename=name, status="active")
    db_session.add_all([was_rejected, live])
    await db_session.flush()
    plan = plan_renames(await _mine(db_session, [name]))

    was_rejected.status = "active"
    await db_session.flush()

    assert await apply_plan(db_session, plan) == 0
    assert await _filename(db_session, was_rejected.id) == name


@pytest.mark.asyncio(loop_scope="session")
async def test_two_live_rows_are_left_alone(db_session):
    name = _name()
    db_session.add_all([Image(filename=name, status="active"), Image(filename=name, status="pending"),
                        Image(filename=name, status="rejected")])
    await db_session.flush()

    plan = plan_renames(await _mine(db_session, [name]))

    assert plan.renames == [] and len(plan.ambiguous) == 1
