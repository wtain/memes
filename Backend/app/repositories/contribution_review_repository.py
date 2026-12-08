"""The owner's dev review of pulled contributions (auth epic A5). Never commits: the request's `get_async_db` session does.

`contributions` and `users` are class P (pulled from prod by mirror replace): their text is untrusted data written by other people. The
payload is returned only when its JSON text is at most PAYLOAD_MAX_BYTES (the pull caps text columns but not the jsonb payload), and the
display name is cut at NAME_MAX_CHARS; the email is never selected. A decision belongs to a row only when its id AND payload hash match
(as on prod). Upload rows (auth A6) have no image: their image columns come back null, and the earlier-decision join (which compares
image_id) never matches one.
"""
import uuid
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Integer, Text, case, cast, exists, func, literal, null, select, true, tuple_, type_coerce
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from Storage.models import Contribution, ContributionDecision, DescriptionNote, Image, ImageExtras, User

REVIEW_KINDS = ("note", "flag", "upload")
STATES = ("pending", "decided", "all")
PAYLOAD_MAX_BYTES = 16384
NAME_MAX_CHARS = 2000


@dataclass(frozen=True)
class ReviewRow:
    id: uuid.UUID
    user_id: uuid.UUID
    kind: str
    image_id: uuid.UUID | None     # None for an upload (A6)
    status: str
    payload: object                # the stored jsonb when small and flat, else None; otherwise unvalidated
    payload_too_large: bool
    payload_flat: bool             # False: not an object of strings (unreadable, never decoded); True when payload_too_large
    payload_sha256: str
    created_at: datetime
    contributor_name: str | None   # None: the users row is gone
    contributor_status: str | None
    decision: str | None           # the matching decision (id and hash), else None
    decision_comment: str | None
    decided_at: datetime | None
    earlier_result: str | None     # the latest matching decision on an older row of the same user, image and kind
    earlier_decided_at: datetime | None
    image_status: str | None       # None: no image row on dev
    current_note: str | None
    currently_flagged: bool
    rank: int                      # 0 = pending with no decision row, 1 = everything else (the queue's first sort key)


@dataclass(frozen=True)
class ContributorRow:
    user_id: uuid.UUID
    display_name: str | None
    disabled: bool
    pending: int


def _decision_join(c, d):
    return (d.contribution_id == c.id) & (d.payload_sha256 == c.payload_sha256)


def _rank(c, any_d):
    """0 = pending with no decision row at all. A decision row of another hash (only from a tampered or reused row, D1) makes the row
    undecidable (`already_decided`), so it ranks with the decided ones instead of sitting forever in the pending queue."""
    return case(((c.status == "pending") & any_d.contribution_id.is_(None), 0), else_=1)


def _flat_object(payload):
    """True when the jsonb is an object whose top-level values are all strings (both valid payload shapes are; check_payload accepts
    nothing else, not even null). Decided in SQL so a hostile value is never sent to the client driver, whose json decoder raises on
    some of them: RecursionError on deep nesting, ValueError on a number of more than 4300 digits (jsonb prints 1e10000 in full). The
    CASE keeps jsonb_each away from a non-object."""
    entry = func.jsonb_each(payload).table_valued("value").alias("entry")
    not_string = exists(select(1).select_from(entry).where(func.jsonb_typeof(entry.c.value) != "string"))
    return case((func.jsonb_typeof(payload) == "object", ~not_string), else_=False)


def _review_select():
    c, d, any_d = Contribution, ContributionDecision, aliased(ContributionDecision)
    c2, d2 = aliased(Contribution), aliased(ContributionDecision)
    earlier = (select(d2.decision.label("result"), d2.decided_at.label("decided_at"))
               .select_from(c2).join(d2, _decision_join(c2, d2))
               .where(c2.user_id == c.user_id, c2.image_id == c.image_id, c2.kind == c.kind,
                      tuple_(c2.created_at, c2.id) < tuple_(c.created_at, c.id))
               .order_by(d2.decided_at.desc(), c2.id.desc()).limit(1)
               .lateral("earlier"))
    size = func.octet_length(cast(c.payload, Text))   # bytes of the JSON text, not the (compressed) stored size
    too_large = size > PAYLOAD_MAX_BYTES
    flat = _flat_object(c.payload)
    stmt = (select(c.id, c.user_id, c.kind, c.image_id, c.status,
                   # the payload leaves the database only when it is small AND flat; checked in this order (CASE), so a large
                   # value is never walked by jsonb_each
                   type_coerce(case((too_large, null()), (flat, c.payload), else_=null()), JSONB).label("payload"),
                   too_large.label("payload_too_large"),
                   case((too_large, True), else_=flat).label("payload_flat"),
                   c.payload_sha256, c.created_at,
                   func.left(User.display_name, NAME_MAX_CHARS).label("contributor_name"),
                   User.status.label("contributor_status"),
                   d.decision, d.comment.label("decision_comment"), d.decided_at,
                   earlier.c.result.label("earlier_result"), earlier.c.decided_at.label("earlier_decided_at"),
                   Image.status.label("image_status"), DescriptionNote.text.label("current_note"),
                   func.coalesce(ImageExtras.flagged, False).label("currently_flagged"),
                   _rank(c, any_d).label("rank"))
            .select_from(c)
            .outerjoin(User, User.id == c.user_id)
            .outerjoin(d, _decision_join(c, d))
            .outerjoin(any_d, any_d.contribution_id == c.id)
            .outerjoin(earlier, true())
            .outerjoin(Image, Image.id == c.image_id)
            .outerjoin(DescriptionNote, DescriptionNote.image_id == c.image_id)
            .outerjoin(ImageExtras, ImageExtras.image_id == c.image_id)
            .where(c.kind.in_(REVIEW_KINDS)))
    return stmt, c, any_d


def _row(found) -> ReviewRow:
    return ReviewRow(**{name: getattr(found, name) for name in ReviewRow.__dataclass_fields__})


class ContributionReviewRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def queue(self, kind: str | None, user_id: uuid.UUID | None, state: str,
                    after: tuple[int, datetime, uuid.UUID] | None, limit: int) -> list[ReviewRow]:
        """Undecided pending rows first, then the rest; oldest first inside each; keyset on (rank, created_at, id)."""
        stmt, c, any_d = _review_select()
        if kind is not None:
            stmt = stmt.where(c.kind == kind)
        if user_id is not None:
            stmt = stmt.where(c.user_id == user_id)
        if state == "pending":
            stmt = stmt.where(c.status == "pending", any_d.contribution_id.is_(None))
        elif state == "decided":   # any decision row; `decision` is filled only when its hash matches
            stmt = stmt.where(any_d.contribution_id.is_not(None))
        rank = _rank(c, any_d)
        if after is not None:
            stmt = stmt.where(tuple_(rank, c.created_at, c.id) > tuple_(literal(after[0], Integer), after[1], after[2]))
        stmt = stmt.order_by(rank, c.created_at, c.id).limit(limit)
        return [_row(found) for found in (await self.session.execute(stmt)).all()]

    async def get(self, contribution_id: uuid.UUID) -> ReviewRow | None:
        stmt, c, _d = _review_select()
        found = (await self.session.execute(stmt.where(c.id == contribution_id))).first()
        return None if found is None else _row(found)

    async def contributors(self) -> list[ContributorRow]:
        """Everyone with a reviewable row, with the count of their undecided pending rows. Display name only, never the email."""
        c, d = Contribution, ContributionDecision
        pending = func.count().filter((c.status == "pending") & d.contribution_id.is_(None))   # no decision row at all (as _rank)
        name = func.left(User.display_name, NAME_MAX_CHARS)
        stmt = (select(c.user_id, name.label("display_name"), func.coalesce(User.status == "disabled", False).label("disabled"),
                       pending.label("pending"))
                .select_from(c).outerjoin(User, User.id == c.user_id).outerjoin(d, d.contribution_id == c.id)
                .where(c.kind.in_(REVIEW_KINDS))
                .group_by(c.user_id, User.display_name, User.status)
                .order_by(name.nulls_last(), c.user_id))
        return [ContributorRow(user_id=r.user_id, display_name=r.display_name, disabled=bool(r.disabled), pending=int(r.pending))
                for r in (await self.session.execute(stmt)).all()]

    async def has_decision(self, contribution_id: uuid.UUID) -> bool:
        """Any decision row for this id, whatever its hash (the id can be decided once)."""
        return (await self.session.execute(
            select(ContributionDecision.contribution_id).where(ContributionDecision.contribution_id == contribution_id))).first() is not None

    async def insert_decision(self, contribution_id: uuid.UUID, decision: str, payload_sha256: str, comment: str | None,
                              decided_at: datetime) -> bool:
        """Insert the decision unless one exists. A concurrent insert of the same id waits on the first one's unique key and then
        inserts nothing: False means another request decided this row first."""
        stmt = (insert(ContributionDecision)
                .values(contribution_id=contribution_id, decision=decision, payload_sha256=payload_sha256, comment=comment,
                        decided_at=decided_at)
                .on_conflict_do_nothing(index_elements=["contribution_id"])
                .returning(ContributionDecision.contribution_id))
        return (await self.session.execute(stmt)).first() is not None

    def savepoint(self) -> AbstractAsyncContextManager:
        """The decision insert and its effect are one unit: an exception inside rolls both back."""
        return self.session.begin_nested()
