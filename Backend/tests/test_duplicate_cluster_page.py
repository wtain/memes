"""The duplicate-cluster keyset pages of ImageRepository: mocked session, the SQL is inspected, no DB.

The rows each direction returns from a real database are covered by
tests/integration/test_backend_image_repository.py.
"""
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from Backend.app.repositories.image_repository import ImageRepository

IMAGE_ID = uuid.uuid4()
METHODS = ["get_duplicates_clustered", "get_duplicates_clustered_before"]


@pytest.fixture
def session():
    mock = AsyncMock()
    mock.execute.return_value = []
    return mock


async def _run(session, method, cluster_id, image_id, limit=10):
    rows = await getattr(ImageRepository(session), method)(cluster_id, image_id, limit)
    compiled = session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    where, order_by = " ".join(str(compiled).split()).split(" WHERE ")[1].split(" ORDER BY ")
    return rows, where, order_by.split(" LIMIT ")[0], compiled.params


async def test_forward_page_takes_rows_after_the_cursor_in_ascending_order(session):
    _, where, order_by, params = await _run(session, "get_duplicates_clustered", 7, IMAGE_ID)
    assert ") > (" in where
    assert "DESC" not in order_by
    assert order_by.index("cluster_id") < order_by.index(".id")
    assert {7, IMAGE_ID, "active"} <= set(params.values())


async def test_backward_page_takes_rows_before_the_cursor_nearest_first(session):
    _, where, order_by, params = await _run(session, "get_duplicates_clustered_before", 7, IMAGE_ID)
    assert ") < (" in where
    assert order_by.count("DESC") == 2
    assert order_by.index("cluster_id") < order_by.index(".id")
    assert {7, IMAGE_ID, "active"} <= set(params.values())


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("cluster_id, image_id", [(None, None), (7, None), (None, IMAGE_ID)])
async def test_an_incomplete_cursor_does_not_filter(session, method, cluster_id, image_id):
    _, where, _, _ = await _run(session, method, cluster_id, image_id)
    assert ") > (" not in where and ") < (" not in where


@pytest.mark.parametrize("method", METHODS)
async def test_one_extra_row_is_asked_for_and_rows_come_back_as_tuples(session, method):
    session.execute.return_value = [[IMAGE_ID, "a.jpg", None, 7, True]]
    rows, _, _, params = await _run(session, method, None, None, limit=25)
    assert 26 in params.values()
    assert rows == [(IMAGE_ID, "a.jpg", None, 7, True)]
