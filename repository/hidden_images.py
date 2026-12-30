"""The takedown switch (#343): one condition that keeps hidden images out of every query that serves them on prod.

Dev filters nothing: the owner keeps seeing hidden memes there (they are listed on the Hidden screen)."""
from sqlalchemy import ColumnElement, exists, true

from config.stage import is_prod
from Storage.models import HiddenImage


def apply_hidden() -> bool:
    return is_prod()


def not_hidden(image_id_column) -> ColumnElement[bool]:
    """WHERE condition "this image is not hidden" for the given image id column; always true on dev."""
    if not apply_hidden():
        return true()
    return ~exists().where(HiddenImage.image_id == image_id_column, HiddenImage.unhidden_at.is_(None))
