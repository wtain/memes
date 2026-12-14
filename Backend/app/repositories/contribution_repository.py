"""Contribution rows (auth epic A4). Never commits: the request's `get_async_db` session does.

`submit` writes new note and flag rows, `insert_upload` the upload rows (auth A6: a plain insert, never a supersede). The partial unique indexes allow one pending note and one pending flag per (user, image), so
the old pending row is closed (`superseded`, `superseded_by` = the new id) before the new one is inserted, both inside one savepoint;
a second tab racing the first loses on the index, and retries after reading the winner (the `try_create_invite` pattern).
"""
import uuid
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from Storage.models import Contribution, ContributionDecision

MAX_ATTEMPTS = 4


class SubmitConflict(Exception):
    """Every attempt lost the race on the pending-row unique index (practically unreachable)."""


def _decision_join():
    """A decision belongs to a row only when its id AND its payload hash match (the owner decided exactly this payload)."""
    return (ContributionDecision.contribution_id == Contribution.id) & (ContributionDecision.payload_sha256 == Contribution.payload_sha256)


class ContributionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def count_since(self, user_id: uuid.UUID, since: datetime, kinds: tuple[str, ...] | None = None) -> int:
        """Contributions of the given kinds (None = every kind), any later status, created at or after `since` (a withdrawn one
        still counts)."""
        stmt = select(func.count()).select_from(Contribution).where(Contribution.user_id == user_id, Contribution.created_at >= since)
        if kinds is not None:
            stmt = stmt.where(Contribution.kind.in_(list(kinds)))
        return (await self.session.execute(stmt)).scalar_one()

    async def lock_upload_digests(self, user_id: uuid.UUID, digests: list[str], lock_timeout_ms: int | None = None) -> None:
        """Transaction-scoped advisory locks of one upload request (auth A6, D5): first the uploader's own key (so two requests of one
        person count the daily allowance one after the other), then one key per content digest IN SORTED ORDER (two multi-file
        requests never wait on each other in a cycle). Held until the request's commit or rollback, so a second worker sees the first
        one's row (or its inbox file) once it gets the lock. `lock_timeout_ms` bounds every wait of this transaction (SET LOCAL); a
        wait past it raises the driver's lock-timeout error (SQLSTATE 55P03)."""
        if lock_timeout_ms is not None:
            await self.session.execute(text(f"SET LOCAL lock_timeout = '{max(1, int(lock_timeout_ms))}ms'"))
        await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                                   {"key": f"contribution-upload-user:{user_id}"})
        for digest in sorted(set(digests)):
            await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                                       {"key": f"contribution-upload:{digest}"})

    async def upload_hashes_present(self, digests: list[str]) -> set[str]:
        """The subset of `digests` already named by an upload contribution of any user and any status (the file may have been pulled
        off the prod inbox already, and prod `images` does not hold it before a promote)."""
        if not digests:
            return set()
        sha = Contribution.payload["sha256"].astext
        rows = await self.session.execute(
            select(sha).where(Contribution.kind == "upload", sha.in_(list(set(digests)))).distinct())
        return {row[0] for row in rows.all()}

    async def insert_upload(self, user_id: uuid.UUID, payload: dict, sha: str, now: datetime,
                            row_id: uuid.UUID | None = None) -> Contribution:
        """Insert one pending row of kind `upload` (image_id null). A plain insert: an upload never supersedes anything (D3)."""
        row = Contribution(id=row_id or uuid.uuid4(), user_id=user_id, kind="upload", image_id=None, status="pending",
                           payload=payload, payload_sha256=sha, created_at=now, status_changed_at=now)
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_pending(self, user_id: uuid.UUID, image_id: uuid.UUID, kind: str) -> Contribution | None:
        return (await self.session.execute(
            select(Contribution).where(Contribution.user_id == user_id, Contribution.image_id == image_id,
                                       Contribution.kind == kind, Contribution.status == "pending")
            .execution_options(populate_existing=True))).scalar_one_or_none()

    async def get_for_update(self, contribution_id: uuid.UUID) -> Contribution | None:
        return (await self.session.execute(
            select(Contribution).where(Contribution.id == contribution_id).with_for_update()
            .execution_options(populate_existing=True))).scalar_one_or_none()

    async def submit(self, user_id: uuid.UUID, image_id: uuid.UUID, kind: str, payload: dict, sha: str,
                     now: datetime) -> tuple[Contribution, bool]:
        """Insert a pending row, superseding the user's pending row of the same kind for the image. Returns (row, superseded)."""
        new_id = uuid.uuid4()
        for _ in range(MAX_ATTEMPTS):
            try:
                async with self.session.begin_nested():
                    old = (await self.session.execute(
                        select(Contribution).where(Contribution.user_id == user_id, Contribution.image_id == image_id,
                                                   Contribution.kind == kind, Contribution.status == "pending")
                        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
                    if old is not None:
                        old.status = "superseded"
                        old.superseded_by = new_id
                        old.status_changed_at = now
                        await self.session.flush()
                    row = Contribution(id=new_id, user_id=user_id, kind=kind, image_id=image_id, status="pending",
                                       payload=payload, payload_sha256=sha, created_at=now, status_changed_at=now)
                    self.session.add(row)
                    await self.session.flush()
                return row, old is not None
            except IntegrityError:
                continue  # another request inserted its pending row first: read it and supersede it
        raise SubmitConflict()

    async def withdraw(self, row: Contribution, now: datetime) -> None:
        row.status = "withdrawn"
        row.status_changed_at = now
        await self.session.flush()

    async def list_mine(self, user_id: uuid.UUID, kind: str | None, after: tuple[datetime, uuid.UUID] | None,
                        limit: int) -> list[tuple[Contribution, ContributionDecision | None]]:
        """Newest first, keyset on (created_at, id); `after` is the last row of the previous page. Each row comes with the owner's
        decision when one matches it (A5), else None; another user's decision can never match (decision rows are keyed by row id)."""
        stmt = select(Contribution, ContributionDecision).outerjoin(ContributionDecision, _decision_join()) \
            .where(Contribution.user_id == user_id)
        if kind is not None:
            stmt = stmt.where(Contribution.kind == kind)
        if after is not None:
            stmt = stmt.where((Contribution.created_at < after[0])
                              | ((Contribution.created_at == after[0]) & (Contribution.id < after[1])))
        stmt = stmt.order_by(Contribution.created_at.desc(), Contribution.id.desc()).limit(limit)
        return [(row, decision) for row, decision in (await self.session.execute(stmt)).all()]

    async def decision_for(self, row: Contribution) -> ContributionDecision | None:
        """The owner's decision on this row, only when it was made on this exact payload (hash equal)."""
        return (await self.session.execute(
            select(ContributionDecision).where(ContributionDecision.contribution_id == row.id,
                                               ContributionDecision.payload_sha256 == row.payload_sha256)
            .execution_options(populate_existing=True))).scalar_one_or_none()
