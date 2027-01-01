"""The takedown switch (#343): one condition that keeps hidden images out of every query that serves them on prod.

Dev filters nothing: the owner keeps seeing hidden memes there (they are listed on the Hidden screen)."""
import uuid
from datetime import datetime
from typing import Collection

from sqlalchemy import ColumnElement, exists, func, select, text, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from config.stage import is_prod
from Storage.models import HiddenImage, Image, User


def apply_hidden() -> bool:
    return is_prod()


def not_hidden(image_id_column) -> ColumnElement[bool]:
    """WHERE condition "this image is not hidden" for the given image id column; always true on dev."""
    if not apply_hidden():
        return true()
    return ~exists().where(HiddenImage.image_id == image_id_column, HiddenImage.unhidden_at.is_(None))


class HiddenImagesRepository:
    """The admin side of the switch: these reads see hidden images on every stage. No commit."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def image_known(self, image_id: uuid.UUID) -> bool:
        result = await self.session.execute(select(Image.id).where(Image.id == image_id))
        return result.first() is not None

    async def hide(self, image_id: uuid.UUID, user_id: uuid.UUID, note: str | None) -> None:
        """Open a takedown; nothing when one is open already (also when two admins press at once)."""
        await self.session.execute(
            insert(HiddenImage).values(id=uuid.uuid4(), image_id=image_id, hidden_by=user_id, note=note)
            .on_conflict_do_nothing(index_elements=["image_id"], index_where=text("unhidden_at IS NULL")))

    async def unhide(self, image_id: uuid.UUID, user_id: uuid.UUID) -> None:
        await self.session.execute(
            update(HiddenImage).where(HiddenImage.image_id == image_id, HiddenImage.unhidden_at.is_(None))
            .values(unhidden_at=func.now(), unhidden_by=user_id))

    async def list_hidden(self, after: tuple[datetime, uuid.UUID] | None, limit: int) -> list:
        """Open takedowns, newest first. The joins are outer: dev may lack the image or the account."""
        query = (
            select(HiddenImage.id, HiddenImage.image_id, HiddenImage.note, HiddenImage.hidden_at,
                   User.display_name.label("hidden_by_name"), Image.filename)
            .outerjoin(User, User.id == HiddenImage.hidden_by)
            .outerjoin(Image, Image.id == HiddenImage.image_id)
            .where(HiddenImage.unhidden_at.is_(None))
        )
        if after is not None:
            query = query.where(tuple_(HiddenImage.hidden_at, HiddenImage.id) < tuple_(*after))
        result = await self.session.execute(
            query.order_by(HiddenImage.hidden_at.desc(), HiddenImage.id.desc()).limit(limit))
        return result.all()

    async def filename_of_hidden(self, image_id: uuid.UUID) -> str | None:
        """The file name of a currently hidden image, else None."""
        result = await self.session.execute(
            select(Image.filename).join(HiddenImage, HiddenImage.image_id == Image.id)
            .where(Image.id == image_id, HiddenImage.unhidden_at.is_(None)))
        return result.scalar_one_or_none()

    async def hidden_among(self, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
        """Which of `ids` prod hides; empty on dev."""
        if not ids or not apply_hidden():
            return set()
        result = await self.session.execute(
            select(HiddenImage.image_id).where(HiddenImage.image_id.in_(list(ids)), HiddenImage.unhidden_at.is_(None)))
        return set(result.scalars())
