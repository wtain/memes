"""
One-off maintenance: gives every `rejected` image whose filename another image row also has (ignoring case) a name of its own,
so that `images.filename` can later get a unique index (docs/superpowers/specs/2026-12-20-unique-image-filename.md, 4.5).

A rejected image's file has left BASE_PATH but its row kept the name, and a re-ingested file was then registered under it.
Only the database changes, no file is touched: the colliding rejected row is renamed to `<stem>.rejected-<first 8 hex of
its id><ext>` (the original name of a rejected row says nothing, decision of 2026-12-20).

Which row of a group keeps the name: a row that is not rejected (its file is the one in BASE_PATH); among rejected rows only,
the oldest. A group with more than one non-rejected row is a different problem (two live images, one name): reported and left
alone, nothing in it is renamed.

    python -m batch.rename_rejected_namesakes --env general           # dry run: prints the plan, writes nothing
    python -m batch.rename_rejected_namesakes --env general --apply   # writes it, in one transaction

Idempotent: once applied, a second run finds nothing. Manual only, not run-tracked, not admin-triggerable. Names printed to the
console are image file names, as in the other batch logs.
"""
import argparse
import asyncio
import os
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, update

from config.settings import load_env
from Storage.models import Image

REJECTED = "rejected"


@dataclass(frozen=True)
class Row:
    id: uuid.UUID
    filename: str
    status: str
    created_at: datetime | None


@dataclass(frozen=True)
class Rename:
    id: uuid.UUID
    old: str
    new: str


@dataclass(frozen=True)
class Plan:
    renames: list[Rename]
    ambiguous: list[list[Row]]  # groups with several non-rejected rows: left alone


def tombstone_name(filename: str, image_id: uuid.UUID, length: int = 8) -> str:
    stem, ext = os.path.splitext(filename)
    return f"{stem}.rejected-{image_id.hex[:length]}{ext}"


def plan_renames(rows: list[Row]) -> Plan:
    """rows: every image row that shares its (case-folded) filename with another row. Pure, no I/O."""
    groups: dict[str, list[Row]] = {}
    for row in rows:
        groups.setdefault(row.filename.lower(), []).append(row)

    taken = {row.filename.lower() for row in rows}
    renames: list[Rename] = []
    ambiguous: list[list[Row]] = []
    for key in sorted(groups):
        group = groups[key]
        if len(group) < 2:
            continue
        live = [r for r in group if r.status != REJECTED]
        if len(live) > 1:
            ambiguous.append(group)
            continue
        if live:
            keeper = live[0]
        else:
            keeper = min(group, key=lambda r: (r.created_at is None, r.created_at, str(r.id)))
        for row in sorted(group, key=lambda r: str(r.id)):
            if row.id == keeper.id:
                continue
            length = 8
            new = tombstone_name(row.filename, row.id, length)
            while new.lower() in taken and length < 32:
                length += 4
                new = tombstone_name(row.filename, row.id, length)
            taken.add(new.lower())
            renames.append(Rename(row.id, row.filename, new))
    return Plan(renames=renames, ambiguous=ambiguous)


async def find_colliding_rows(session) -> list[Row]:
    folded = func.lower(Image.filename)
    dup_names = select(folded).group_by(folded).having(func.count() > 1)
    result = await session.execute(
        select(Image.id, Image.filename, Image.status, Image.created_at).where(folded.in_(dup_names))
    )
    return [Row(*r) for r in result.all()]


async def apply_plan(session, plan: Plan) -> int:
    """Rename the planned rows. Each update re-checks that the row is still rejected and still has the old name, so a plan that
    went stale between the dry run and the apply changes nothing for that row. Never commits. Returns the rows renamed."""
    renamed = 0
    for item in plan.renames:
        result = await session.execute(
            update(Image)
            .where(Image.id == item.id, Image.status == REJECTED, Image.filename == item.old)
            .values(filename=item.new)
        )
        renamed += result.rowcount or 0
    return renamed


def print_plan(plan: Plan) -> None:
    print(f"rename_rejected_namesakes: {len(plan.renames)} rejected row(s) to rename, "
          f"{len(plan.ambiguous)} group(s) with several non-rejected rows left alone")
    for item in plan.renames:
        print(f"  {item.id}: {item.old!r} -> {item.new!r}")
    for group in plan.ambiguous:
        print(f"  NOT RENAMED, {len(group)} rows, several of them not rejected, share {group[0].filename!r}: "
              + ", ".join(f"{r.id} ({r.status})" for r in group))


async def main(apply: bool = False) -> Plan:
    from Storage.db import AsyncSessionLocal  # DATABASE_URL must be in the shell first (CLAUDE.md, Configuration)

    async with AsyncSessionLocal() as session:
        plan = plan_renames(await find_colliding_rows(session))
        print_plan(plan)
        if not apply:
            print("dry run: nothing written; pass --apply to rename")
            return plan
        renamed = await apply_plan(session, plan)
        await session.commit()
        print(f"renamed {renamed} of {len(plan.renames)}")
        return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=["metal", "general", "it"], default=None)
    parser.add_argument("--apply", action="store_true", help="write the renames (default: dry run)")
    args = parser.parse_args()
    load_env(args.env)
    asyncio.run(main(apply=args.apply))
