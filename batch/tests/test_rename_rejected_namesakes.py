"""Pure planning of batch/rename_rejected_namesakes.py: which row of a group of same-named rows is renamed, and to what."""
import uuid
from datetime import datetime

from batch.rename_rejected_namesakes import Row, plan_renames, tombstone_name


def _row(name, status, day=1, id=None):
    return Row(id or uuid.uuid4(), name, status, datetime(2026, 12, day))


def test_rejected_row_is_renamed_and_the_live_one_keeps_the_name():
    rejected, live = _row("a.jpg", "rejected"), _row("a.jpg", "pending", day=20)

    plan = plan_renames([rejected, live])

    assert [(r.id, r.old) for r in plan.renames] == [(rejected.id, "a.jpg")]
    assert plan.renames[0].new == f"a.rejected-{rejected.id.hex[:8]}.jpg"
    assert plan.ambiguous == []


def test_the_fold_ignores_case():
    rejected, live = _row("Meme.JPG", "rejected"), _row("meme.jpg", "active")

    plan = plan_renames([rejected, live])

    assert [r.id for r in plan.renames] == [rejected.id]
    assert plan.renames[0].new.endswith(".JPG")


def test_among_rejected_rows_only_the_oldest_keeps_the_name():
    old, newer = _row("a.jpg", "rejected", day=1), _row("a.jpg", "rejected", day=5)

    plan = plan_renames([newer, old])

    assert [r.id for r in plan.renames] == [newer.id]


def test_two_live_rows_are_reported_and_nothing_in_the_group_is_renamed():
    a, b, rejected = _row("a.jpg", "active"), _row("a.jpg", "pending"), _row("a.jpg", "rejected")

    plan = plan_renames([a, b, rejected])

    assert plan.renames == []
    assert len(plan.ambiguous) == 1


def test_rows_without_a_namesake_are_ignored():
    assert plan_renames([_row("a.jpg", "rejected"), _row("b.jpg", "active")]).renames == []


def test_new_names_are_unique_even_when_a_tombstone_name_is_taken():
    rejected_id = uuid.uuid4()
    taken = _row(tombstone_name("a.jpg", rejected_id), "active")
    # a tombstone name already in the input set must not be produced again
    rejected, live = _row("a.jpg", "rejected", id=rejected_id), _row("a.jpg", "active")
    other = _row(tombstone_name("a.jpg", rejected_id), "active")  # same folded name as `taken`

    plan = plan_renames([rejected, live, taken, other])

    new_names = {r.new.lower() for r in plan.renames}
    assert tombstone_name("a.jpg", rejected_id).lower() not in new_names


def test_the_plan_is_idempotent_once_applied():
    rejected, live = _row("a.jpg", "rejected"), _row("a.jpg", "active")
    first = plan_renames([rejected, live])
    renamed = Row(rejected.id, first.renames[0].new, "rejected", rejected.created_at)

    assert plan_renames([renamed, live]).renames == []
