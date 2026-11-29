"""Data access for meme popularity (epic meme-popularity, P1): the absorption tree and its cached counts.
Never commits: the caller controls commit timing."""
import logging
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from typing import TypeVar

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from Storage.models import Image, PopularityAbsorption, PopularityKind, PopularityReason, PopularitySource

logger = logging.getLogger(__name__)

T = TypeVar("T")

MAX_HOPS = 10000
MAX_ATTEMPTS = 3

# The one definition of an "open" absorb edge, for statements that alias popularity_absorptions as `a`.
OPEN_EDGE_SQL = "a.kind = 'absorb' AND a.reversed_by_id IS NULL"

_TREE_WEIGHT_SQL = text(f"""
    WITH RECURSIVE tree(id) AS (
        SELECT CAST(:root AS uuid)
        UNION
        SELECT a.loser_image_id FROM popularity_absorptions a JOIN tree t ON a.winner_image_id = t.id
        WHERE {OPEN_EDGE_SQL} AND a.loser_image_id IS NOT NULL
    )
    SELECT COALESCE(SUM(a.weight), 0) FROM popularity_absorptions a JOIN tree t ON a.winner_image_id = t.id
    WHERE {OPEN_EDGE_SQL}
""")

_BREAKDOWN_SQL = text(f"""
    WITH RECURSIVE tree(id) AS (
        SELECT CAST(:root AS uuid)
        UNION
        SELECT a.loser_image_id FROM popularity_absorptions a JOIN tree t ON a.winner_image_id = t.id
        WHERE {OPEN_EDGE_SQL} AND a.loser_image_id IS NOT NULL
    )
    SELECT a.source, SUM(a.weight) FROM popularity_absorptions a JOIN tree t ON a.winner_image_id = t.id
    WHERE {OPEN_EDGE_SQL}
    GROUP BY a.source
""")


@dataclass(frozen=True)
class Drift:
    image_id: uuid.UUID
    cached: int
    expected: int


@dataclass(frozen=True)
class DroppedCopy:
    filename: str
    content_hash: str
    destination: str


class CycleError(ValueError):
    """The winner's tree already contains the loser."""


class AlreadyDiscardedError(Exception):
    """The loser already has an open edge into a different tree."""

    def __init__(self, existing: PopularityAbsorption):
        super().__init__(f"image {existing.loser_image_id} is already absorbed into {existing.winner_image_id}")
        self.existing = existing


class PopularityConflictError(RuntimeError):
    """The root kept changing under concurrent writers."""


class WinnerGoneError(Exception):
    """The root of the winner's tree has no images row, so there is nothing to credit."""


async def guarded(session: AsyncSession, label: str, call: Callable[[], Awaitable[T]]) -> T | None:
    """Run `call` in a savepoint; on any Exception log a warning and return None, leaving the outer
    transaction usable. Never commits. BaseException (cancellation) is not caught."""
    try:
        async with session.begin_nested():
            return await call()
    except Exception as exc:
        logger.warning("popularity recording failed (%s): %s", label, type(exc).__name__)  # never the message: SQL parameters
        return None


class PopularityRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    # ---- tree queries ----

    async def _open_edge(self, loser_id: uuid.UUID) -> PopularityAbsorption | None:
        return (await self.session.execute(
            select(PopularityAbsorption).where(
                PopularityAbsorption.loser_image_id == loser_id,
                PopularityAbsorption.kind == PopularityKind.ABSORB,
                PopularityAbsorption.reversed_by_id.is_(None),
            )
        )).scalar_one_or_none()

    async def root_of(self, image_id: uuid.UUID) -> uuid.UUID:
        """Follow open absorb edges upward; the image itself when it has none."""
        current = image_id
        for _ in range(MAX_HOPS):
            edge = await self._open_edge(current)
            if edge is None:
                return current
            current = edge.winner_image_id
        raise RuntimeError(f"absorption chain above {image_id} exceeds {MAX_HOPS} hops")

    async def tree_weight(self, image_id: uuid.UUID) -> int:
        """Sum of weights of the open edges below `image_id`; tree size is 1 + this."""
        result = await self.session.execute(_TREE_WEIGHT_SQL, {"root": image_id})
        return int(result.scalar_one())

    # ---- shared helpers for the write operations ----

    async def _lock_images(self, ids) -> None:
        """Row-lock images in id order (consistent order avoids deadlocks); missing ids are ignored."""
        # key_share=True renders FOR NO KEY UPDATE: plain FOR UPDATE conflicts with the FOR KEY SHARE lock
        # Postgres takes on every FK check, so it would block inserts into all child tables (ocr_texts, tags...).
        await self.session.execute(
            select(Image.id).where(Image.id.in_(set(ids))).order_by(Image.id).with_for_update(key_share=True)
        )

    async def _refresh_cache(self, image_id: uuid.UUID) -> None:
        """Rewrite images.popularity of a node with no open loser edge (a root, or a loser just released) from
        its tree: max(1, 1 + tree weight). The sums stay raw; only this displayed value is floored (P4, H3). A
        ghost root has no images row and the UPDATE touches nothing."""
        floored = max(1, 1 + await self.tree_weight(image_id))
        await self.session.execute(update(Image).where(Image.id == image_id).values(popularity=floored))

    async def _zero_popularity(self, image_id: uuid.UUID) -> None:
        await self.session.execute(update(Image).where(Image.id == image_id).values(popularity=0))

    async def _image(self, image_id: uuid.UUID) -> Image | None:
        return (await self.session.execute(select(Image).where(Image.id == image_id))).scalar_one_or_none()

    # ---- operations ----

    async def absorb(self, loser_id: uuid.UUID, winner_id: uuid.UUID, source: str,
                     batch_run_id: uuid.UUID | None = None) -> PopularityAbsorption:
        """Record `loser_id` as a copy of `winner_id` (credited to the root of the winner's tree) and move
        the loser's tree count into that root. Idempotent for a retry into the same tree."""
        if source not in PopularitySource.ALL:
            raise ValueError(f"unknown source {source!r}")
        if source == PopularitySource.ADJUSTMENT:
            raise ValueError("adjustment edges are written only by adjust(), not absorb()")
        # Locks from a failed attempt stay held, so id ordering is not global across retries; a deadlock
        # there is detected and aborted by Postgres, never silently wrong.
        for _ in range(MAX_ATTEMPTS):
            root = await self.root_of(winner_id)
            if root == loser_id:
                raise CycleError(f"{winner_id} is already inside the tree of {loser_id}")
            await self._lock_images({loser_id, root})
            if await self.root_of(winner_id) != root:
                continue

            loser = await self._image(loser_id)
            if loser is None:
                raise ValueError(f"image {loser_id} does not exist")

            existing = await self._open_edge(loser_id)
            if existing is not None:
                if await self.root_of(existing.winner_image_id) == root:
                    return existing
                raise AlreadyDiscardedError(existing)

            if await self._image(root) is None:
                raise WinnerGoneError(f"root {root} above {winner_id} has no image row")
            winner = await self._image(winner_id)
            weight = 0 if source == PopularitySource.RECUT else 1
            row = PopularityAbsorption(
                kind=PopularityKind.ABSORB,
                source=source,
                loser_image_id=loser_id,
                winner_image_id=winner_id,
                weight=weight,
                loser_filename=loser.filename,
                loser_content_hash=loser.content_hash,
                winner_content_hash=winner.content_hash if winner is not None else None,
                batch_run_id=batch_run_id,
            )
            self.session.add(row)
            await self.session.flush()

            await self._refresh_cache(root)
            await self._zero_popularity(loser_id)
            await self.session.flush()
            return row
        raise PopularityConflictError(f"root above {winner_id} kept changing")

    async def record_dropped_copies(self, winner_id: uuid.UUID, copies: Sequence[DroppedCopy],
                                    batch_run_id: uuid.UUID,
                                    source: str = PopularitySource.HASH_IN_BATCH,
                                    scope_is_run: bool = True) -> int:
        """Credit the root of `winner_id`'s tree with files dropped as exact duplicates (leaf edges, no loser
        image). Idempotent per (batch, content hash, destination); returns the number newly counted.
        `scope_is_run=False` when `batch_run_id` is an ingestion bulk id (no batch_runs row): it still scopes
        the dedupe key, but the batch_run_id column (FK to batch_runs) is left empty."""
        if batch_run_id is None:
            raise ValueError("batch_run_id is required")
        if source not in (PopularitySource.HASH_IN_BATCH, PopularitySource.HASH_CROSS_CORPUS):
            raise ValueError(f"source {source!r} is not valid for dropped copies")
        if not copies:
            return 0
        for _ in range(MAX_ATTEMPTS):
            root = await self.root_of(winner_id)
            await self._lock_images({root})
            if await self.root_of(winner_id) != root:
                continue
            if await self._image(root) is None:
                raise WinnerGoneError(f"root {root} above {winner_id} has no image row")
            winner = await self._image(winner_id)
            winner_hash = winner.content_hash if winner is not None else None
            inserted = 0
            for copy in copies:
                stmt = (
                    pg_insert(PopularityAbsorption)
                    .values(
                        kind=PopularityKind.ABSORB, source=source, loser_image_id=None,
                        winner_image_id=winner_id, weight=1, loser_filename=copy.filename,
                        loser_content_hash=copy.content_hash, winner_content_hash=winner_hash,
                        dedupe_key=f"{batch_run_id}:{copy.content_hash}:{copy.destination}",
                        batch_run_id=batch_run_id if scope_is_run else None,
                    )
                    .on_conflict_do_nothing(index_elements=["dedupe_key"])
                    .returning(PopularityAbsorption.id)
                )
                if (await self.session.execute(stmt)).first() is not None:
                    inserted += 1
            if inserted:
                await self.session.flush()
                await self._refresh_cache(root)
            await self.session.flush()
            return inserted
        raise PopularityConflictError(f"root above {winner_id} kept changing")

    async def reverse(self, absorb_id: uuid.UUID, reason: str) -> PopularityAbsorption:
        """Undo one open absorb edge: the loser (with its subtree) leaves the winner's tree again."""
        if reason not in PopularityReason.ALL:
            raise ValueError(f"unknown reason {reason!r}")
        for _ in range(MAX_ATTEMPTS):
            edge = (await self.session.execute(
                select(PopularityAbsorption).where(PopularityAbsorption.id == absorb_id)
            )).scalar_one_or_none()
            if edge is None or edge.kind != PopularityKind.ABSORB or edge.reversed_by_id is not None:
                raise ValueError(f"{absorb_id} is not an open absorb row")
            root = await self.root_of(edge.winner_image_id)
            # A ghost root has no images row and cannot be locked; its UPDATE below touches zero rows.
            await self._lock_images({root} | ({edge.loser_image_id} if edge.loser_image_id else set()))
            if await self.root_of(edge.winner_image_id) != root:
                continue
            await self.session.refresh(edge)
            if edge.reversed_by_id is not None:
                raise ValueError(f"{absorb_id} is not an open absorb row")

            row = PopularityAbsorption(
                kind=PopularityKind.REVERSE, source=edge.source, loser_image_id=edge.loser_image_id,
                winner_image_id=edge.winner_image_id, weight=edge.weight,
                loser_filename=edge.loser_filename, loser_content_hash=edge.loser_content_hash,
                winner_content_hash=edge.winner_content_hash, batch_run_id=edge.batch_run_id,
                reverses_id=edge.id, reason=reason,
            )
            self.session.add(row)
            await self.session.flush()
            edge.reversed_by_id = row.id
            await self.session.flush()

            await self._refresh_cache(root)
            if edge.loser_image_id is not None:
                await self._refresh_cache(edge.loser_image_id)
            await self.session.flush()
            return row
        raise PopularityConflictError(f"root above edge {absorb_id} kept changing")

    async def adjust(self, image_id: uuid.UUID, target: int) -> PopularityAbsorption | None:
        """Set the popularity of `image_id` (a root) to `target` by recording an `adjustment` edge with the signed
        difference from the raw tree value, 1 + the open edge weights (P4, H1-H3). None, writing nothing, when the
        shown (floored) popularity already reads `target`. Raises ValueError for target < 1, AlreadyDiscardedError when the image is absorbed into another
        tree, WinnerGoneError when the image row is missing. Not meant for `guarded`: errors reach the caller."""
        if target < 1:
            raise ValueError(f"target popularity must be at least 1, got {target}")
        for _ in range(MAX_ATTEMPTS):
            existing = await self._open_edge(image_id)
            if existing is not None:
                raise AlreadyDiscardedError(existing)
            await self._lock_images({image_id})
            # absorbing this image locks its row too, so after the lock the answer can no longer change
            if await self._open_edge(image_id) is not None:
                continue
            image = await self._image(image_id)
            if image is None:
                raise WinnerGoneError(f"image {image_id} has no image row")

            # "Nothing to do" is judged against the shown (floored) number; the delta is taken against the raw
            # tree value, because the cache is recomputed from the raw sum. After the check, target != shown:
            # if raw >= 0, shown == 1 + raw so delta != 0; if raw < 0, shown == 1 and target != 1, while
            # delta == 0 would need target == 1 + raw < 1, which the target >= 1 guard excludes.
            if target == await self.popularity_of(image_id):
                return None
            delta = target - (1 + await self.tree_weight(image_id))
            row = PopularityAbsorption(
                kind=PopularityKind.ABSORB,
                source=PopularitySource.ADJUSTMENT,
                loser_image_id=None,
                winner_image_id=image_id,
                weight=delta,
                winner_content_hash=image.content_hash,
            )
            self.session.add(row)
            await self.session.flush()
            await self._refresh_cache(image_id)
            await self.session.flush()
            return row
        raise PopularityConflictError(f"image {image_id} kept being absorbed")

    async def reverse_open_edge(self, loser_id: uuid.UUID, reason: str,
                                sources: Collection[str] | None = None) -> PopularityAbsorption | None:
        """Reverse the open absorb edge whose loser is `loser_id` (optionally only for the given sources);
        None when there is no such edge."""
        edge = await self._open_edge(loser_id)
        if edge is None or (sources is not None and edge.source not in sources):
            return None
        return await self.reverse(edge.id, reason)

    # ---- read-only checks ----

    async def open_winner(self, loser_id: uuid.UUID, sources: Collection[str]) -> uuid.UUID | None:
        """The winner of the loser's open absorb edge, only for an edge of one of `sources`."""
        edge = await self._open_edge(loser_id)
        return edge.winner_image_id if edge is not None and edge.source in sources else None

    async def has_open_edge_to(self, winner_id: uuid.UUID, sources: Collection[str]) -> bool:
        """Whether an open absorb edge of one of `sources` still points at `winner_id`."""
        row = (await self.session.execute(
            select(PopularityAbsorption.id).where(
                PopularityAbsorption.winner_image_id == winner_id,
                PopularityAbsorption.kind == PopularityKind.ABSORB,
                PopularityAbsorption.reversed_by_id.is_(None),
                PopularityAbsorption.source.in_(list(sources)),
            ).limit(1)
        )).first()
        return row is not None

    async def popularity_of(self, image_id: uuid.UUID) -> int:
        """Popularity derived from the edges: 0 for a discarded image, else 1 + the weight of its tree, floored
        at 1 (a negative adjustment can take the raw sum lower; P4, H3)."""
        if await self._open_edge(image_id) is not None:
            return 0
        return max(1, 1 + await self.tree_weight(image_id))

    async def breakdown(self, image_id: uuid.UUID) -> dict[str, int]:
        """`own` plus the weight per source over the open edges below the image (sources with weight 0,
        such as recut, add nothing and are left out; `adjustment` may be negative). The parts add up to the raw
        sum, which is below `popularity_of` when the floor of 1 applies. Meant for roots: on a discarded image
        `popularity_of` is 0 while this still returns the tree-based parts, so callers should call it on roots
        only."""
        result = await self.session.execute(_BREAKDOWN_SQL, {"root": image_id})
        parts = {"own": 1}
        for source, weight in result.all():
            if weight:
                parts[source] = int(weight)
        return parts

    async def verify(self, image_ids: Collection[uuid.UUID] | None = None) -> list[Drift]:
        """Compare images.popularity with the value derived from all open edges (loaded once): 0 for a
        discarded image, else max(1, 1 + its tree weight). Only existing images are compared, so trees whose
        root image is gone are ignored."""
        edges = (await self.session.execute(
            select(PopularityAbsorption.winner_image_id, PopularityAbsorption.loser_image_id,
                   PopularityAbsorption.weight).where(
                PopularityAbsorption.kind == PopularityKind.ABSORB,
                PopularityAbsorption.reversed_by_id.is_(None),
            )
        )).all()
        children: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        own_weight: dict[uuid.UUID, int] = defaultdict(int)
        losers: set[uuid.UUID] = set()
        for winner, loser, weight in edges:
            own_weight[winner] += weight
            if loser is not None:
                children[winner].append(loser)
                losers.add(loser)

        query = select(Image.id, Image.popularity)
        if image_ids is not None:
            query = query.where(Image.id.in_(set(image_ids)))
        drifts = []
        for image_id, cached in (await self.session.execute(query)).all():
            if image_id in losers:
                expected = 0
            else:
                expected, seen, stack = 1, {image_id}, [image_id]
                while stack:
                    node = stack.pop()
                    expected += own_weight.get(node, 0)
                    for child in children.get(node, ()):
                        if child not in seen:
                            seen.add(child)
                            stack.append(child)
                expected = max(1, expected)
            if cached != expected:
                drifts.append(Drift(image_id, cached, expected))
        return drifts
