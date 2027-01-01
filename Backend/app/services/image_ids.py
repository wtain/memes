"""A malformed image id on a public route answers 422, not the 500 of the database refusing it."""
import uuid
from contextlib import contextmanager

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError


def is_image_id(value: str) -> bool:
    """The two spellings PostgreSQL is given here: 32 hex digits, or the dashed 36 characters."""
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return value.lower() in (str(parsed), parsed.hex)


@contextmanager
def malformed_id_is_422(image_id: str):
    """Around the handling of one request for `image_id`: a database error caused by a malformed id becomes 422. Any
    other database error is raised as it is. No query is made or changed for a well-formed id."""
    try:
        yield
    except DBAPIError:
        if is_image_id(image_id):
            raise
        raise HTTPException(status_code=422, detail="image id is not valid") from None
