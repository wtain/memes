"""Data access for ingestion bulks (see docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md).

Never commits: the caller's session handling does.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from Storage.models import BatchRun, Image, IngestionBulk, RunStatus

# Forward-only order of a bulk's stages.
STAGES = ("hash_dedup", "format_validation", "tier_a_review", "tier_b_review", "promoted")

# A bulk can be promoted only once Tier B discovery has run on it (`promoted` = a partial promote happened
# and more images cleared review since).
PROMOTABLE_STAGES = ("tier_b_review", "promoted")


class BulkResolutionError(Exception):
    """A bulk could not be chosen or used. `code` is no_open_bulk | bulk_required | unknown_bulk | not_open |
    busy (another job holds the bulk) | not_ready (the bulk has not reached the stage the action needs)."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


async def acquire_bulk_lock(session: AsyncSession, bulk_id: uuid.UUID) -> bool:
    """Try to take the transaction-level advisory lock of one ingestion bulk.

    Returns False when another transaction holds it. The lock is released when the current transaction ends
    (commit or rollback). Lives here (not only in batch/) because the backend's merge takes it too.
    """
    result = await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext('ingestion_bulk:' || :id)::bigint)"),
        {"id": str(bulk_id)},
    )
    return bool(result.scalar_one())


def ensure_promotable(bulk: IngestionBulk) -> None:
    """Raises BulkResolutionError not_ready unless Tier B discovery has run on the bulk."""
    if bulk.stage not in PROMOTABLE_STAGES:
        raise BulkResolutionError(
            "not_ready",
            f"bulk {bulk.id} is at stage {bulk.stage}: run Tier B duplicate discovery "
            "(ingest_find_duplicates_tier_b) on it and review it before promoting",
        )


def _add_numbers(stored: dict | None, new: dict) -> dict:
    out = dict(stored or {})
    for key, value in new.items():
        old = out.get(key)
        numeric = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
        out[key] = old + value if numeric(old) and numeric(value) else value
    return out


class IngestionBulkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self, name: str | None, *, bulk_id: uuid.UUID | None = None, stage: str = STAGES[0], status: str = "open",
    ) -> IngestionBulk:
        """Creates a bulk plus a companion `ingestion_bulk` batch_runs row with run_id == bulk id.

        process_events.batch_run_id and popularity_absorptions.batch_run_id are FKs to batch_runs and
        the metrics panels join BatchRun.run_id, so writers keep passing the bulk id as the run id.
        The row is metadata only (status `completed`, so it never counts as an active run and never
        collides with the one-started-run-per-kind index); stage, status and stats live on the bulk.
        An existing batch_runs row with that id (a backfilled or test-made run) is reused.
        """
        now = datetime.now(timezone.utc)
        if not name:
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            count = (await self._session.execute(
                select(func.count()).select_from(IngestionBulk).where(IngestionBulk.created_at >= start)
            )).scalar_one()
            name = f"bulk-{start.date().isoformat()}-{count + 1}"
        bulk = IngestionBulk(id=bulk_id or uuid.uuid4(), name=name, status=status, stage=stage, created_at=now)
        self._session.add(bulk)
        if await self._session.get(BatchRun, bulk.id) is None:
            self._session.add(BatchRun(
                run_id=bulk.id, kind="ingestion_bulk", trigger="manual", status=str(RunStatus.completed),
                created_at=now, completed_at=now, stage=None, stats=None,
            ))
        await self._session.flush()
        return bulk

    async def get(self, bulk_id: uuid.UUID) -> IngestionBulk | None:
        return (await self._session.execute(
            select(IngestionBulk).where(IngestionBulk.id == bulk_id)
        )).scalar_one_or_none()

    async def list_recent(self, include_closed: bool = False, limit: int = 50) -> list[IngestionBulk]:
        stmt = select(IngestionBulk)
        if not include_closed:
            stmt = stmt.where(IngestionBulk.status == "open")
        stmt = stmt.order_by(IngestionBulk.created_at.desc(), IngestionBulk.id).limit(limit)
        return list((await self._session.execute(stmt)).scalars())

    async def running_bulk_ids(self, bulk_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """The bulks (of `bulk_ids`) that have a started batch run of any kind attached; what a merge refuses on."""
        if not bulk_ids:
            return set()
        rows = await self._session.execute(
            select(BatchRun.bulk_id).where(
                BatchRun.status == str(RunStatus.started), BatchRun.bulk_id.in_(bulk_ids)
            ).distinct()
        )
        return set(rows.scalars())

    async def pending_counts(self, bulk_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Images with status pending per bulk (a bulk with none maps to 0)."""
        counts = {bid: 0 for bid in bulk_ids}
        if not bulk_ids:
            return counts
        rows = await self._session.execute(
            select(Image.ingestion_batch_id, func.count()).where(
                Image.ingestion_batch_id.in_(bulk_ids), Image.status == "pending"
            ).group_by(Image.ingestion_batch_id)
        )
        counts.update({bid: n for bid, n in rows.all()})
        return counts

    async def resolve(self, bulk_id: uuid.UUID | None) -> IngestionBulk:
        if bulk_id is not None:
            bulk = await self.get(bulk_id)
            if bulk is None:
                raise BulkResolutionError("unknown_bulk", f"no ingestion bulk {bulk_id}")
            if bulk.status != "open":
                raise BulkResolutionError("not_open", f"bulk {bulk_id} is {bulk.status}, not open")
            return bulk
        open_bulks = await self.list_recent(include_closed=False, limit=2)
        if not open_bulks:
            raise BulkResolutionError("no_open_bulk", "there is no open ingestion bulk")
        if len(open_bulks) > 1:
            raise BulkResolutionError("bulk_required", "several bulks are open; pass the bulk id")
        return open_bulks[0]

    async def _locked(self, bulk_id: uuid.UUID) -> IngestionBulk | None:
        # populate_existing: after waiting on the row lock the identity-map copy may predate what the lock
        # holder wrote, and the writers below act on this object.
        return (await self._session.execute(
            select(IngestionBulk).where(IngestionBulk.id == bulk_id).with_for_update()
            .execution_options(populate_existing=True)
        )).scalar_one_or_none()

    async def set_stage(self, bulk_id: uuid.UUID, stage: str) -> bool:
        """Moves the bulk forward to `stage`; False when it is not ahead of the current stage."""
        bulk = await self._locked(bulk_id)
        if bulk is None or STAGES.index(stage) <= STAGES.index(bulk.stage):
            return False
        bulk.stage = stage
        await self._session.flush()
        return True

    async def add_stats(self, bulk_id: uuid.UUID, stats: dict) -> None:
        """Sums numeric values onto the stored ones; non-numeric values overwrite."""
        bulk = await self._locked(bulk_id)
        if bulk is None:
            return
        bulk.stats = _add_numbers(bulk.stats, stats)
        await self._session.flush()

    async def set_stats(self, bulk_id: uuid.UUID, stats: dict) -> None:
        """Sets the given keys to the given values (a value of None removes the key), unlike add_stats, which sums. For a
        figure that describes the bulk's current state and is recomputed by each run (a retry that fixes it must be able to
        clear it)."""
        bulk = await self._locked(bulk_id)
        if bulk is None:
            return
        out = dict(bulk.stats or {})
        for key, value in stats.items():
            if value is None:
                out.pop(key, None)
            else:
                out[key] = value
        bulk.stats = out
        await self._session.flush()

    async def _close(self, bulk_id: uuid.UUID, status: str) -> None:
        """Only an open bulk can be closed: a completed, aborted or merged one keeps its completed_at."""
        bulk = await self._locked(bulk_id)
        if bulk is None:
            raise BulkResolutionError("unknown_bulk", f"no ingestion bulk {bulk_id}")
        if bulk.status != "open":
            raise BulkResolutionError("not_open", f"bulk {bulk_id} is {bulk.status}, not open")
        bulk.status = status
        bulk.completed_at = datetime.now(timezone.utc)
        await self._session.flush()

    async def complete(self, bulk_id: uuid.UUID) -> None:
        await self._close(bulk_id, "completed")

    async def abort(self, bulk_id: uuid.UUID) -> None:
        await self._close(bulk_id, "aborted")

    async def merge(self, source_id: uuid.UUID, target_id: uuid.UUID) -> IngestionBulk:
        """Folds the source bulk into the target; returns the target.

        Both must be open at the same stage (not `promoted`), distinct, with no started batch run of any
        kind on either and neither bulk's advisory lock held by another job (hash dedup, abort, discovery,
        promote work under it): a merge in the middle of an abort or a join would re-point rows that job is
        about to delete, or leave its new images in the merged source. Busy -> BulkResolutionError `busy`.
        Pair rows (tmp_duplicates) are per image and stay untouched.
        """
        if source_id == target_id:
            raise BulkResolutionError("not_open", "a bulk cannot be merged into itself")
        ordered = sorted({source_id, target_id}, key=str)  # fixed order avoids lock cycles
        for bid in ordered:
            if not await acquire_bulk_lock(self._session, bid):
                raise BulkResolutionError("busy", f"bulk {bid} is busy with another job -- try again shortly")
        locked = {}
        for bid in ordered:
            bulk = await self._locked(bid)
            if bulk is None:
                raise BulkResolutionError("unknown_bulk", f"no ingestion bulk {bid}")
            locked[bid] = bulk
        source, target = locked[source_id], locked[target_id]
        for bulk in (source, target):
            if bulk.status != "open":
                raise BulkResolutionError("not_open", f"bulk {bulk.id} is {bulk.status}, not open")
        if source.stage != target.stage:
            raise BulkResolutionError(
                "not_open", f"bulks are at different stages ({source.stage} and {target.stage})")
        if source.stage == "promoted":
            raise BulkResolutionError("not_open", "bulks that reached the promoted stage cannot be merged")
        if await self.running_bulk_ids([source_id, target_id]):
            raise BulkResolutionError("busy", "a job is running on one of the bulks")

        await self._session.execute(
            update(Image).where(Image.ingestion_batch_id == source_id)
            .values(ingestion_batch_id=target_id)
            .execution_options(synchronize_session=False)
        )
        target.stats = _add_numbers(target.stats, source.stats or {})
        source.status = "merged"
        source.merged_into = target_id
        source.completed_at = datetime.now(timezone.utc)
        await self._session.flush()
        return target
