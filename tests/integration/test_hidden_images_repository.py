"""Integration tests: HiddenImagesRepository (#343). Requires a live PostgreSQL (conftest.py)."""
import uuid

import pytest
from sqlalchemy import select

import config.stage
from repository.hidden_images import HiddenImagesRepository
from Storage.models import HiddenImage, Image, User

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _image(session):
    image = Image(filename=f"{uuid.uuid4()}.jpg", status="active")
    session.add(image)
    await session.flush()
    return image


async def _rows(session, image_id):
    return (await session.execute(select(HiddenImage.note, HiddenImage.unhidden_at)
                                  .where(HiddenImage.image_id == image_id))).all()


async def test_hiding_twice_keeps_one_open_row_and_the_first_note(db_session):
    repo, image, admin = HiddenImagesRepository(db_session), await _image(db_session), uuid.uuid4()
    await repo.hide(image.id, admin, "first")
    await repo.hide(image.id, admin, "second")
    assert await _rows(db_session, image.id) == [("first", None)]


async def test_unhide_closes_the_row_and_a_new_hide_opens_another(db_session):
    repo, image, admin = HiddenImagesRepository(db_session), await _image(db_session), uuid.uuid4()
    await repo.unhide(image.id, admin)  # nothing hidden: no-op
    assert await _rows(db_session, image.id) == []
    await repo.hide(image.id, admin, None)
    await repo.unhide(image.id, admin)
    await repo.hide(image.id, admin, "again")
    rows = await _rows(db_session, image.id)
    assert len(rows) == 2 and [note for note, closed in rows if closed is None] == ["again"]


async def test_unhide_leaves_the_history_of_earlier_takedowns_alone(db_session):
    repo, image = HiddenImagesRepository(db_session), await _image(db_session)
    first_admin, second_admin = uuid.uuid4(), uuid.uuid4()
    await repo.hide(image.id, first_admin, "first")
    await repo.unhide(image.id, first_admin)
    await repo.hide(image.id, first_admin, "second")
    await repo.unhide(image.id, second_admin)
    closed_by = (await db_session.execute(select(HiddenImage.note, HiddenImage.unhidden_by)
                                          .where(HiddenImage.image_id == image.id))).all()
    assert dict(closed_by) == {"first": first_admin, "second": second_admin}


async def test_image_known_and_filename_of_hidden(db_session, monkeypatch):
    monkeypatch.setattr(config.stage, "STAGE", "prod")  # the admin reads must see what prod hides
    repo, image = HiddenImagesRepository(db_session), await _image(db_session)
    assert await repo.image_known(image.id) and not await repo.image_known(uuid.uuid4())
    assert await repo.filename_of_hidden(image.id) is None  # visible: no admin thumbnail route for it
    await repo.hide(image.id, uuid.uuid4(), None)
    assert await repo.image_known(image.id)
    assert await repo.filename_of_hidden(image.id) == image.filename
    await repo.unhide(image.id, uuid.uuid4())
    assert await repo.filename_of_hidden(image.id) is None


async def test_list_pages_newest_first_with_equal_times_and_missing_images(db_session):
    repo = HiddenImagesRepository(db_session)
    admin = User(email=f"{uuid.uuid4()}@example.invalid", display_name="Boss", role="admin", status="active")
    db_session.add(admin)
    await db_session.flush()
    here, closed = await _image(db_session), await _image(db_session)
    absent = uuid.uuid4()  # pulled from prod, not on this database
    await repo.hide(here.id, admin.id, "n")
    await repo.hide(absent, uuid.uuid4(), None)
    await repo.hide(closed.id, admin.id, None)
    await repo.unhide(closed.id, admin.id)

    first = await repo.list_hidden(None, 1)  # one transaction: both have the same hidden_at, the id breaks the tie
    second = await repo.list_hidden((first[0].hidden_at, first[0].id), 10)
    rows = {r.image_id: r for r in [*first, *second]}
    assert len(first) == 1 and len(second) == 1 and set(rows) == {here.id, absent}
    assert first[0].id > second[0].id
    assert (rows[here.id].hidden_by_name, rows[here.id].filename, rows[here.id].note) == ("Boss", here.filename, "n")
    assert (rows[absent].hidden_by_name, rows[absent].filename) == (None, None)


async def test_hidden_among_is_empty_on_dev(db_session, monkeypatch):
    repo, image, other = HiddenImagesRepository(db_session), await _image(db_session), await _image(db_session)
    await repo.hide(image.id, uuid.uuid4(), None)
    monkeypatch.setattr(config.stage, "STAGE", "prod")
    assert await repo.hidden_among([image.id, other.id]) == {image.id}
    assert await repo.hidden_among([]) == set()
    monkeypatch.setattr(config.stage, "STAGE", "dev")
    assert await repo.hidden_among([image.id]) == set()
