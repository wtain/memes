"""ContributionService (auth A4, Task 2) against an in-memory repository: immutability and supersede, limits, reasons, daily cap, privacy."""
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Backend.app.auth.roles import Caller, Role
from Backend.app.contributions import constants
from Backend.app.services.contribution_service import ContributionError, ContributionService

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


class FakeRepo:
    def __init__(self):
        self.rows = []
        self.decisions = []   # SimpleNamespace(contribution_id, decision, payload_sha256, comment, decided_at)

    def decide(self, row, result="accepted", comment=None, sha=None, at=NOW):
        """The owner's decision, as the promote would have written it (a different `sha` makes it a mismatching one)."""
        d = SimpleNamespace(contribution_id=row.id, decision=result, payload_sha256=sha or row.payload_sha256, comment=comment, decided_at=at)
        self.decisions.append(d)
        return d

    async def decision_for(self, row):
        return next((d for d in self.decisions if d.contribution_id == row.id and d.payload_sha256 == row.payload_sha256), None)

    async def count_since(self, user_id, since, kinds=None):
        return sum(1 for r in self.rows if r.user_id == user_id and r.created_at >= since and (kinds is None or r.kind in kinds))

    async def get_pending(self, user_id, image_id, kind):
        return next((r for r in self.rows if (r.user_id, r.image_id, r.kind, r.status) == (user_id, image_id, kind, "pending")), None)

    async def get_for_update(self, contribution_id):
        return next((r for r in self.rows if r.id == contribution_id), None)

    async def submit(self, user_id, image_id, kind, payload, sha, now):
        old = await self.get_pending(user_id, image_id, kind)
        new_id = uuid.uuid4()
        if old is not None:
            old.status, old.superseded_by, old.status_changed_at = "superseded", new_id, now
        row = SimpleNamespace(id=new_id, user_id=user_id, kind=kind, image_id=image_id, status="pending", payload=payload,
                              payload_sha256=sha, superseded_by=None, created_at=now, status_changed_at=now)
        self.rows.append(row)
        return row, old is not None

    async def withdraw(self, row, now):
        row.status, row.status_changed_at = "withdrawn", now

    async def list_mine(self, user_id, kind, after, limit):
        rows = [r for r in self.rows if r.user_id == user_id and (kind is None or r.kind == kind)]
        rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        if after is not None:
            rows = [r for r in rows if (r.created_at, r.id) < after]
        return [(r, await self.decision_for(r)) for r in rows[:limit]]


class FakeImages:
    def __init__(self):
        self.status, self.notes = {}, {}

    def add(self, status="active", note=None):
        image_id = uuid.uuid4()
        self.status[str(image_id)] = status
        if note is not None:
            self.notes[str(image_id)] = note
        return image_id

    async def get_status(self, image_id):
        return self.status.get(image_id)

    async def get_description_note(self, image_id):
        return self.notes.get(image_id)


@pytest.fixture
def world():
    repo, images = FakeRepo(), FakeImages()
    caller = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Reader")
    return repo, images, ContributionService(repo, images), caller


async def codes(coro):
    with pytest.raises(ContributionError) as info:
        await coro
    return info.value.code


async def test_note_is_stored_trimmed_with_hash(world):
    repo, images, svc, who = world
    img = images.add()
    row = await svc.submit_note(who, NOW, img, "  A better note \n")
    assert row.payload == {"text": "A better note"} and row.status == "pending" and row.kind == "note" and row.created_at == NOW
    assert row.payload_sha256 == hashlib.sha256(b'{"text":"A better note"}').hexdigest()


async def test_payload_sha256_is_the_documented_definition():
    payload = {"reason": "duplicate", "comment": "заметка é", "duplicateOf": "x"}
    expected = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    assert constants.payload_sha256(payload) == expected


async def test_resubmit_creates_new_row_and_supersedes_old_without_editing_it(world):
    repo, images, svc, who = world
    img = images.add()
    first = await svc.submit_note(who, NOW, img, "one")
    second = await svc.submit_note(who, NOW + timedelta(minutes=1), img, "two")
    assert first.id != second.id
    assert (first.status, first.superseded_by, first.payload) == ("superseded", second.id, {"text": "one"})
    assert (second.status, second.payload) == ("pending", {"text": "two"})
    assert sum(1 for r in repo.rows if r.status == "pending") == 1


async def test_same_text_as_pending_or_as_live_note_is_no_change(world):
    repo, images, svc, who = world
    img = images.add(note="live note")
    assert await codes(svc.submit_note(who, NOW, img, " live note ")) == "no_change"
    await svc.submit_note(who, NOW, img, "mine")
    assert await codes(svc.submit_note(who, NOW, img, "mine")) == "no_change"
    assert len(repo.rows) == 1


async def test_same_payload_after_a_decision_is_a_new_pending_row(world):
    repo, images, svc, who = world
    img = images.add()
    note = await svc.submit_note(who, NOW, img, "mine")
    repo.decide(note)
    again = await svc.submit_note(who, NOW + timedelta(minutes=1), img, "mine")
    assert again.id != note.id and again.status == "pending"
    assert (note.status, note.superseded_by) == ("superseded", again.id)
    assert await repo.decision_for(note) is not None
    flag = await svc.submit_flag(who, NOW, img, "offensive", None, None)
    repo.decide(flag, "rejected")
    again_flag = await svc.submit_flag(who, NOW + timedelta(minutes=2), img, "offensive", None, None)
    assert again_flag.id != flag.id and flag.status == "superseded"
    # an undecided identical pending row is still "no change"
    assert await codes(svc.submit_flag(who, NOW, img, "offensive", None, None)) == "no_change"


async def test_crlf_is_stored_as_lf_and_compared_as_lf(world):
    repo, images, svc, who = world
    img = images.add(note="line one\nline two")
    assert await codes(svc.submit_note(who, NOW, img, "line one\r\nline two\r")) == "no_change"
    row = await svc.submit_note(who, NOW, img, "a\r\nb\rc")
    assert row.payload == {"text": "a\nb\nc"}


async def test_note_and_flag_pending_rows_are_independent(world):
    repo, images, svc, who = world
    img = images.add()
    n = await svc.submit_note(who, NOW, img, "text")
    f = await svc.submit_flag(who, NOW, img, "other", "why", None)
    assert (n.status, f.status) == ("pending", "pending")


async def test_two_users_each_hold_a_pending_note(world):
    repo, images, svc, who = world
    other = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Other")
    img = images.add()
    a, b = await svc.submit_note(who, NOW, img, "same"), await svc.submit_note(other, NOW, img, "same")
    assert (a.status, b.status) == ("pending", "pending")


async def test_note_limits_and_hostile_text(world):
    repo, images, svc, who = world
    img = images.add()
    assert await codes(svc.submit_note(who, NOW, img, "   ")) == "bad_text"
    assert await codes(svc.submit_note(who, NOW, img, "x" * (constants.note_max_chars() + 1))) == "too_long"
    assert (await svc.submit_note(who, NOW, img, "x" * constants.note_max_chars())).status == "pending"
    for bad in ("a\x00b", "a\ud800b", "a\x07b", None, 5):
        assert await codes(svc.submit_note(who, NOW, img, bad)) == "bad_text"
    ok = await svc.submit_note(who, NOW, img, "line1\n\tline2 <b>&\" ' é 😀 ​")
    assert ok.status == "pending"


async def test_note_for_missing_or_inactive_image_is_not_found(world):
    repo, images, svc, who = world
    assert await codes(svc.submit_note(who, NOW, uuid.uuid4(), "x")) == "not_found"
    for status in ("pending", "rejected", "cut_proposed"):
        assert await codes(svc.submit_note(who, NOW, images.add(status), "x")) == "not_found"
    assert repo.rows == []


async def test_flag_reasons(world):
    repo, images, svc, who = world
    img = images.add()
    other = images.add()
    for reason in constants.FLAG_REASONS:
        comment = "why" if reason == "other" else None
        dup = other if reason == "duplicate" else None
        expected = {"reason": reason, **({"comment": comment} if comment else {}), **({"duplicateOf": str(dup)} if dup else {})}
        assert (await svc.submit_flag(who, NOW, img, reason, comment, dup)).payload == expected
    for bad in ("nope", "", None, "DUPLICATE"):
        assert await codes(svc.submit_flag(who, NOW, img, bad, None, None)) == "bad_reason"


async def test_flag_duplicate_of_rules(world):
    repo, images, svc, who = world
    img, other = images.add(), images.add()
    row = await svc.submit_flag(who, NOW, img, "duplicate", " same meme ", other)
    assert row.payload == {"reason": "duplicate", "comment": "same meme", "duplicateOf": str(other)}
    assert await codes(svc.submit_flag(who, NOW, img, "other", None, other)) == "bad_duplicate"
    assert await codes(svc.submit_flag(who, NOW, img, "duplicate", None, img)) == "bad_duplicate"
    assert await codes(svc.submit_flag(who, NOW, img, "duplicate", None, None)) == "bad_duplicate"
    assert await codes(svc.submit_flag(who, NOW, img, "duplicate", None, uuid.uuid4())) == "bad_duplicate"
    assert await codes(svc.submit_flag(who, NOW, img, "duplicate", None, images.add("rejected"))) == "bad_duplicate"
    assert await codes(svc.submit_flag(who, NOW, uuid.uuid4(), "duplicate", None, other)) == "not_found"
    assert await codes(svc.submit_flag(who, NOW, images.add("pending"), "other", "why", None)) == "not_found"


async def test_flag_comment_rules_and_resubmit(world):
    repo, images, svc, who = world
    img = images.add()
    assert await codes(svc.submit_flag(who, NOW, img, "other", "a\x00", None)) == "bad_text"
    assert await codes(svc.submit_flag(who, NOW, img, "offensive", "a" + chr(0xD800), None)) == "bad_text"
    first = await svc.submit_flag(who, NOW, img, "offensive", "   ", None)   # whitespace-only comment is no comment
    assert first.payload == {"reason": "offensive"}
    assert await codes(svc.submit_flag(who, NOW, img, "offensive", None, None)) == "no_change"
    second = await svc.submit_flag(who, NOW, img, "other", "why", None)
    assert first.status == "superseded" and first.superseded_by == second.id


async def test_flag_comment_is_at_most_300_characters(world):
    repo, images, svc, who = world
    assert constants.COMMENT_MAX_CHARS == 300
    img = images.add()
    assert (await svc.submit_flag(who, NOW, img, "offensive", "x" * 300, None)).payload["comment"] == "x" * 300
    assert (await svc.submit_flag(who, NOW, img, "offensive", " " + "y" * 300 + " ", None)).status == "pending"   # trimmed first
    assert await codes(svc.submit_flag(who, NOW, img, "offensive", "x" * 301, None)) == "too_long"
    assert await codes(svc.submit_flag(who, NOW, img, "other", "x" * 301, None)) == "too_long"


async def test_reason_other_requires_a_comment(world):
    repo, images, svc, who = world
    img = images.add()
    assert await codes(svc.submit_flag(who, NOW, img, "other", None, None)) == "comment_required"
    assert await codes(svc.submit_flag(who, NOW, img, "other", "", None)) == "comment_required"
    assert await codes(svc.submit_flag(who, NOW, img, "other", " \n\t ", None)) == "comment_required"
    assert repo.rows == []
    for reason in ("not_a_meme", "offensive", "broken_image"):
        assert (await svc.submit_flag(who, NOW, images.add(), reason, None, None)).payload == {"reason": reason}
    assert (await svc.submit_flag(who, NOW, images.add(), "other", "needs a look", None)).payload == \
        {"reason": "other", "comment": "needs a look"}


async def test_withdraw(world):
    repo, images, svc, who = world
    img = images.add()
    row = await svc.submit_note(who, NOW, img, "text")
    later = NOW + timedelta(hours=1)
    out = await svc.withdraw(who, later, row.id)
    assert (out.status, out.status_changed_at, out.payload) == ("withdrawn", later, {"text": "text"})
    assert await codes(svc.withdraw(who, later, row.id)) == "not_pending"
    assert await codes(svc.withdraw(who, later, uuid.uuid4())) == "not_found"
    again = await svc.submit_note(who, later, img, "text")   # a withdrawn row no longer blocks the same text
    assert again.status == "pending"


async def test_cannot_withdraw_a_superseded_row_or_someone_elses(world):
    repo, images, svc, who = world
    other = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Other")
    img = images.add()
    old = await svc.submit_note(who, NOW, img, "one")
    new = await svc.submit_note(who, NOW, img, "two")
    assert await codes(svc.withdraw(who, NOW, old.id)) == "not_pending"
    assert await codes(svc.withdraw(other, NOW, new.id)) == "not_found"
    assert new.status == "pending"


async def test_daily_cap_counts_both_kinds_and_resets_at_utc_midnight(world, monkeypatch):
    repo, images, svc, who = world
    monkeypatch.setattr("Backend.app.services.contribution_service.daily_cap", lambda: 3)
    img = images.add()
    late = datetime(2026, 12, 7, 23, 59, tzinfo=timezone.utc)
    await svc.submit_note(who, late, img, "a")
    await svc.submit_flag(who, late, img, "other", "why", None)
    await svc.submit_note(who, late, img, "b")
    assert await codes(svc.submit_note(who, late, img, "c")) == "daily_cap"
    assert await codes(svc.submit_flag(who, late, img, "offensive", None, None)) == "daily_cap"
    withdrawn = await repo.get_pending(who.user_id, img, "note")
    await svc.withdraw(who, late, withdrawn.id)   # withdrawing does not give the slot back
    assert await codes(svc.submit_note(who, late, img, "d")) == "daily_cap"
    next_day = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    assert (await svc.submit_note(who, next_day, img, "d")).status == "pending"


async def test_daily_cap_is_per_user_and_uses_the_utc_day_of_a_local_now(world, monkeypatch):
    repo, images, svc, who = world
    monkeypatch.setattr("Backend.app.services.contribution_service.daily_cap", lambda: 1)
    other = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Other")
    img = images.add()
    await svc.submit_note(who, NOW, img, "a")
    assert (await svc.submit_note(other, NOW, img, "a")).status == "pending"
    # 01:00 at UTC+2 on Dec 8th is Dec 7th 23:00 UTC: still the same UTC day
    local = datetime(2026, 12, 8, 1, 0, tzinfo=timezone(timedelta(hours=2)))
    assert await codes(svc.submit_note(who, local, img, "b")) == "daily_cap"


async def test_a_caller_without_user_id_is_refused(world):
    repo, images, svc, _ = world
    dev = Caller(user_id=None, role=Role.ADMIN, display_name="Local")
    with pytest.raises(ValueError):
        await svc.submit_note(dev, NOW, images.add(), "x")
    with pytest.raises(ValueError):
        await svc.list_mine(dev, NOW, None, None)


async def test_list_mine_newest_first_with_keyset_cursor_and_kind_filter(world):
    repo, images, svc, who = world
    other = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Other")
    made = []
    for i in range(5):   # i == 3 and 4 share a timestamp: the id breaks the tie
        img = images.add()
        made.append(await svc.submit_note(who, NOW + timedelta(minutes=min(i, 3)), img, f"n{i}"))
    await svc.submit_flag(who, NOW, images.add(), "other", "why", None)
    await svc.submit_note(other, NOW, images.add(), "theirs")
    seen, cursor = [], None
    while True:
        page = await svc.list_mine(who, NOW, "note", cursor, 2)
        seen += [r.id for r, _d in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    expected = sorted(made, key=lambda r: (r.created_at, r.id), reverse=True)
    assert seen == [r.id for r in expected]
    everything = await svc.list_mine(who, NOW, None, None, 100)
    assert len(everything.items) == 6 and everything.next_cursor is None
    assert all(r.user_id == who.user_id for r, _d in everything.items)


async def test_bad_cursor_and_kind(world):
    repo, images, svc, who = world
    assert await codes(svc.list_mine(who, NOW, None, "not a cursor", 10)) == "bad_cursor"
    assert await codes(svc.list_mine(who, NOW, "bogus", None, 10)) == "not_found"


async def test_context(world):
    repo, images, svc, who = world
    img = images.add(note="live")
    empty = await svc.context(who, NOW, img)
    assert (empty.note, empty.pending_note, empty.pending_flag) == ("live", None, None)
    n = await svc.submit_note(who, NOW, img, "mine")
    f = await svc.submit_flag(who, NOW, img, "other", "why", None)
    full = await svc.context(who, NOW, img)
    assert (full.pending_note.id, full.pending_flag.id) == (n.id, f.id)
    assert (full.pending_note_decision, full.pending_flag_decision) == (None, None)
    assert await codes(svc.context(who, NOW, uuid.uuid4())) == "not_found"


async def test_metrics_carry_only_bounded_labels(world, monkeypatch):
    repo, images, svc, who = world
    calls = []
    monkeypatch.setattr("Backend.app.observability.enabled", lambda: True)
    monkeypatch.setattr("Backend.app.observability.metrics.record_contribution", lambda k, o: calls.append((k, o)))
    img = images.add()
    a = await svc.submit_note(who, NOW, img, "secret one")
    await svc.submit_note(who, NOW, img, "secret two")
    await codes(svc.submit_note(who, NOW, img, "secret two"))
    await svc.submit_flag(who, NOW, img, "other", "secret comment", None)
    await codes(svc.submit_flag(who, NOW, img, "other", None, None))   # comment_required
    await codes(svc.submit_flag(who, NOW, img, "offensive", "secret " * 60, None))   # too_long
    await svc.withdraw(who, NOW, (await repo.get_pending(who.user_id, img, "note")).id)
    assert calls == [("note", "created"), ("note", "superseded"), ("note", "refused"), ("flag", "created"), ("flag", "refused"), ("flag", "refused"), ("note", "withdrawn")]
    assert all("secret" not in repr(c) for c in calls)


async def test_metrics_helper_counts_unknown_values_as_other(monkeypatch):
    from Backend.app.observability import metrics
    seen = []

    class Counter:
        def labels(self, *values):
            seen.append(values)
            return self

        def inc(self):
            pass

    monkeypatch.setattr(metrics, "_on", lambda: True)
    monkeypatch.setitem(metrics.__dict__, "CONTRIBUTIONS_COUNTER", Counter())
    metrics.record_contribution("note", "created")
    metrics.record_contribution("secret text", "who knows")
    metrics.record_contribution(None, 5)
    assert seen == [("note", "created"), ("other", "other"), ("other", "other")]


# --- the owner's decision (auth A5, Task 2) ----------------------------------------------------------------------------------------

async def mine(svc, who):
    return (await svc.list_mine(who, NOW, None, None, 100)).items


async def test_list_mine_pairs_each_row_with_its_matching_decision(world):
    repo, images, svc, who = world
    accepted = await svc.submit_note(who, NOW, images.add(), "a")
    rejected = await svc.submit_flag(who, NOW + timedelta(minutes=1), images.add(), "other", "why", None)
    plain = await svc.submit_note(who, NOW + timedelta(minutes=2), images.add(), "c")
    repo.decide(accepted, "accepted", "thanks")
    repo.decide(rejected, "rejected", None)
    pairs = {row.id: d for row, d in await mine(svc, who)}
    assert (pairs[accepted.id].decision, pairs[accepted.id].comment) == ("accepted", "thanks")
    assert (pairs[rejected.id].decision, pairs[rejected.id].comment) == ("rejected", None)
    assert pairs[plain.id] is None


async def test_a_decision_with_a_different_hash_is_ignored(world):
    repo, images, svc, who = world
    row = await svc.submit_note(who, NOW, images.add(), "a")
    repo.decide(row, "accepted", sha="0" * 64)
    assert [d for _r, d in await mine(svc, who)] == [None]


async def test_a_withdrawn_row_still_shows_the_owners_decision(world):
    repo, images, svc, who = world
    row = await svc.submit_note(who, NOW, images.add(), "a")
    row.status = "withdrawn"   # the contributor withdrew after the pull, before the decision reached prod
    repo.decide(row, "rejected", "no")
    ((got, decision),) = await mine(svc, who)
    assert (got.status, decision.decision, decision.comment) == ("withdrawn", "rejected", "no")


async def test_another_users_decision_never_leaks(world):
    repo, images, svc, who = world
    other = Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Other")
    theirs = await svc.submit_note(other, NOW, images.add(), "theirs")
    mine_row = await svc.submit_note(who, NOW, images.add(), "mine")
    repo.decide(theirs, "accepted", "zq-their-comment")
    items = await mine(svc, who)
    assert [(r.id, d) for r, d in items] == [(mine_row.id, None)]


async def test_a_decided_row_cannot_be_withdrawn(world):
    repo, images, svc, who = world
    row = await svc.submit_note(who, NOW, images.add(), "a")
    repo.decide(row, "accepted")
    assert await codes(svc.withdraw(who, NOW, row.id)) == "not_pending"
    assert row.status == "pending"
    other = await svc.submit_note(who, NOW, images.add(), "b")
    repo.decide(other, "accepted", sha="0" * 64)   # a mismatching decision does not block the withdraw
    assert (await svc.withdraw(who, NOW, other.id)).status == "withdrawn"


async def test_context_pendings_carry_their_decision(world):
    repo, images, svc, who = world
    img = images.add(note="live")
    n = await svc.submit_note(who, NOW, img, "mine")
    f = await svc.submit_flag(who, NOW, img, "other", "why", None)
    repo.decide(n, "accepted", "ok")
    full = await svc.context(who, NOW, img)
    assert full.pending_note_decision.comment == "ok" and full.pending_flag_decision is None
