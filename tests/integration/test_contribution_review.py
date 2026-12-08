"""Owner review of pulled contributions on a real database (auth A5, Task 3): the note write, the flag with its popularity edge, the
queue query (ordering, filters, earlier decision, unreadable payloads, names), and the two-tab race on the decision row.

Contributions, users and decisions use random ids (no foreign keys between them); rows committed by the race test are deleted by
those ids only. Requires a live PostgreSQL instance (ocrdb_test).
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.contributions.constants import payload_sha256
from Backend.app.services.contribution_review_service import ContributionReviewError, review_service_for
from Storage.models import (
    Contribution, ContributionDecision, DescriptionNote, Image, ImageExtras, PopularityAbsorption, User,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


async def make_image(session, status="active", flagged=None, reason=None):
    image = Image(filename=f"review-{uuid.uuid4()}.jpg", status=status)
    session.add(image)
    await session.flush()
    if flagged is not None:
        session.add(ImageExtras(image_id=image.id, flagged=flagged, flagged_reason=reason))
        await session.flush()
    return image.id


async def make_user(session, name="Alice", status="active"):
    user = User(id=uuid.uuid4(), email=f"review-{uuid.uuid4()}@example.invalid", display_name=name, role="contributor", status=status)
    session.add(user)
    await session.flush()
    return user.id


async def make_row(session, image_id, kind="note", payload=None, user_id=None, status="pending", at=NOW, sha=None):
    payload = payload if payload is not None else {"text": "a better note"}
    row = Contribution(id=uuid.uuid4(), user_id=user_id or uuid.uuid4(), kind=kind, image_id=image_id, status=status, payload=payload,
                       payload_sha256=sha or payload_sha256(payload), created_at=at, status_changed_at=at)
    session.add(row)
    await session.flush()
    return row


async def decision_of(session, contribution_id):
    return (await session.execute(select(ContributionDecision).where(ContributionDecision.contribution_id == contribution_id)
                                  .execution_options(populate_existing=True))).scalar_one_or_none()


async def note_of(session, image_id):
    return (await session.execute(select(DescriptionNote.text).where(DescriptionNote.image_id == image_id))).scalar_one_or_none()


async def extras_of(session, image_id):
    return (await session.execute(select(ImageExtras.flagged, ImageExtras.flagged_reason).where(ImageExtras.image_id == image_id))).first()


async def code_of(awaitable):
    with pytest.raises(ContributionReviewError) as raised:
        await awaitable
    return raised.value.code


# --- accept and reject ------------------------------------------------------------------------------------------------------------

async def test_accept_note_writes_the_note_and_the_decision_with_the_rows_hash(db_session):
    image = await make_image(db_session)
    row = await make_row(db_session, image, payload={"text": "the suggested note"})
    result = await review_service_for(db_session).decide(row.id, "accepted", "thanks", None, None, NOW)
    assert await note_of(db_session, image) == "the suggested note"
    decision = await decision_of(db_session, row.id)
    assert (decision.decision, decision.payload_sha256, decision.comment, decision.decided_at) == ("accepted", row.payload_sha256, "thanks", NOW)
    assert result.item.row.decision == "accepted" and result.item.row.current_note == "the suggested note"


async def test_accept_note_with_an_edited_text(db_session):
    image = await make_image(db_session)
    db_session.add(DescriptionNote(image_id=image, text="the old note"))
    row = await make_row(db_session, image)
    await review_service_for(db_session).decide(row.id, "accepted", None, "  the owner's edit ", None, NOW)
    assert await note_of(db_session, image) == "the owner's edit"
    assert (await decision_of(db_session, row.id)).payload_sha256 == row.payload_sha256


async def test_reject_writes_only_the_decision(db_session):
    image = await make_image(db_session)
    row = await make_row(db_session, image)
    await review_service_for(db_session).decide(row.id, "rejected", "not this time", "ignored", None, NOW)
    assert await note_of(db_session, image) is None
    assert (await decision_of(db_session, row.id)).comment == "not this time"


async def test_accept_flag_sets_the_mapped_reason(db_session):
    image = await make_image(db_session)
    row = await make_row(db_session, image, "flag", {"reason": "not_a_meme"})
    result = await review_service_for(db_session).decide(row.id, "accepted", None, None, None, NOW)
    assert tuple(await extras_of(db_session, image)) == (True, "not_a_meme")
    assert result.item.row.currently_flagged is True and result.already_flagged is False


async def test_accept_duplicate_flag_records_the_popularity_edge(db_session):
    loser, keeper = await make_image(db_session), await make_image(db_session)
    row = await make_row(db_session, loser, "flag", {"reason": "duplicate", "duplicateOf": str(keeper)})
    await review_service_for(db_session).decide(row.id, "accepted", None, None, None, NOW)
    assert tuple(await extras_of(db_session, loser)) == (True, "duplicate_review")
    edges = (await db_session.execute(select(PopularityAbsorption).where(PopularityAbsorption.loser_image_id == loser))).scalars().all()
    assert [(e.winner_image_id, e.source) for e in edges] == [(keeper, "cluster_review")]


async def test_owner_override_of_the_keeper(db_session):
    loser, suggested, chosen = await make_image(db_session), await make_image(db_session), await make_image(db_session)
    row = await make_row(db_session, loser, "flag", {"reason": "duplicate", "duplicateOf": str(suggested)})
    await review_service_for(db_session).decide(row.id, "accepted", None, None, chosen, NOW)
    edges = (await db_session.execute(select(PopularityAbsorption).where(PopularityAbsorption.loser_image_id == loser))).scalars().all()
    assert [e.winner_image_id for e in edges] == [chosen]


# --- Review Focus 1 and 3 ---------------------------------------------------------------------------------------------------------

async def test_rows_pulled_as_withdrawn_or_superseded_are_refused(db_session):
    image = await make_image(db_session)
    for status in ("withdrawn", "superseded"):
        row = await make_row(db_session, image, status=status, user_id=uuid.uuid4())
        assert await code_of(review_service_for(db_session).decide(row.id, "accepted", None, None, None, NOW)) == "not_pending"
        assert await decision_of(db_session, row.id) is None
    assert await note_of(db_session, image) is None


async def test_image_gone_and_an_already_flagged_image(db_session):
    missing = uuid.uuid4()
    row = await make_row(db_session, missing)
    svc = review_service_for(db_session)
    assert await code_of(svc.decide(row.id, "accepted", None, None, None, NOW)) == "image_gone"
    assert await decision_of(db_session, row.id) is None
    flagged = await make_image(db_session, flagged=True, reason="offensive")
    note = await make_row(db_session, flagged)
    assert await code_of(svc.decide(note.id, "accepted", None, None, None, NOW)) == "image_gone"
    flag = await make_row(db_session, flagged, "flag", {"reason": "not_a_meme"})
    result = await svc.decide(flag.id, "accepted", None, None, None, NOW)
    assert result.already_flagged is True and tuple(await extras_of(db_session, flagged)) == (True, "offensive")   # reason kept
    assert (await decision_of(db_session, flag.id)).decision == "accepted"
    comics = await make_image(db_session, flagged=True, reason="comics_source")
    on_comics = await make_row(db_session, comics, "flag", {"reason": "offensive"})
    assert (await svc.decide(on_comics.id, "accepted", None, None, None, NOW)).already_flagged is True


async def test_a_decision_row_of_another_hash_still_blocks_a_second_decision(db_session):
    """D1: a mismatching decision is ignored in the queue (the row looks undecided) but the id is taken."""
    image = await make_image(db_session)
    row = await make_row(db_session, image)
    db_session.add(ContributionDecision(contribution_id=row.id, decision="rejected", payload_sha256="0" * 64, comment=None, decided_at=NOW))
    await db_session.flush()
    svc = review_service_for(db_session)
    item = (await svc.repo.get(row.id))
    assert item.decision is None and item.rank == 1   # not matched, but it ranks with the decided rows
    assert await code_of(svc.decide(row.id, "accepted", None, None, None, NOW)) == "already_decided"
    # it never sits in the pending queue as an item nobody can clear; it is listed under decided (decision null: other hash)
    assert row.id not in [e.row.id for e in (await svc.queue(None, row.user_id, "pending", None, 100)).items]
    decided = [e for e in (await svc.queue(None, row.user_id, "decided", None, 100)).items]
    assert [e.row.id for e in decided] == [row.id] and decided[0].row.decision is None
    assert [p.pending for p in await svc.contributors() if p.user_id == row.user_id] == [0]


# --- queue ------------------------------------------------------------------------------------------------------------------------

async def test_queue_order_filters_names_and_earlier_decision(db_session):
    svc = review_service_for(db_session)
    alice, bob = await make_user(db_session, "Alice"), await make_user(db_session, "Bob", status="disabled")
    ghost = uuid.uuid4()   # the users row is gone (users is LOSSY in the pull)
    image = await make_image(db_session)
    first = await make_row(db_session, image, user_id=alice, at=NOW - timedelta(days=5), status="superseded")
    db_session.add(   # decided before it was superseded (written directly: a superseded row cannot be decided through the service)
ContributionDecision(contribution_id=first.id, decision="rejected", payload_sha256=first.payload_sha256,
                                        comment=None, decided_at=NOW - timedelta(days=4)))
    newer = await make_row(db_session, image, payload={"text": "second try"}, user_id=alice, at=NOW - timedelta(days=3))
    bobs = await make_row(db_session, await make_image(db_session), "flag", {"reason": "offensive"}, user_id=bob, at=NOW - timedelta(days=2))
    ghosts = await make_row(db_session, await make_image(db_session), user_id=ghost, at=NOW - timedelta(days=1))
    mine = {alice, bob, ghost}

    def ours(page):
        return [e for e in page.items if e.row.user_id in mine]

    pending = ours(await svc.queue(None, None, "pending", None, 100))
    assert [e.row.id for e in pending] == [newer.id, bobs.id, ghosts.id]
    by_id = {e.row.id: e.row for e in pending}
    assert (by_id[newer.id].contributor_name, by_id[newer.id].contributor_status) == ("Alice", "active")
    assert (by_id[bobs.id].contributor_name, by_id[bobs.id].contributor_status) == ("Bob", "disabled")
    assert by_id[ghosts.id].contributor_name is None
    assert (by_id[newer.id].earlier_result, by_id[newer.id].earlier_decided_at) == ("rejected", NOW - timedelta(days=4))
    assert by_id[newer.id].current_note is None and by_id[newer.id].image_status == "active"
    every = ours(await svc.queue(None, None, "all", None, 100))
    assert [e.row.id for e in every][-1] == first.id   # decided rows after the undecided pending ones
    assert [e.row.id for e in ours(await svc.queue(None, None, "decided", None, 100))] == [first.id]
    assert [e.row.id for e in ours(await svc.queue("flag", None, "all", None, 100))] == [bobs.id]
    assert [e.row.id for e in (await svc.queue(None, alice, "all", None, 100)).items] == [newer.id, first.id]


async def test_queue_keyset_pages_across_the_rank_boundary(db_session):
    svc = review_service_for(db_session)
    user = uuid.uuid4()
    rows = [await make_row(db_session, await make_image(db_session), user_id=user, at=NOW + timedelta(minutes=i),
                           status="pending" if i % 2 else "withdrawn")
            for i in range(5)]
    seen, cursor = [], None
    while True:
        page = await svc.queue(None, user, "all", cursor, 2)
        seen += [e.row.id for e in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    pending = [r.id for r in rows if r.status == "pending"]
    assert seen == pending + [r.id for r in rows if r.status != "pending"]


async def test_queue_caps_the_payload_and_marks_bad_shapes(db_session):
    svc = review_service_for(db_session)
    user = uuid.uuid4()
    image = await make_image(db_session)
    big = await make_row(db_session, image, payload={"text": os.urandom(20000).hex()}, user_id=user, at=NOW)
    repeated = await make_row(db_session, image, payload={"text": "a" * 200_000}, user_id=user, at=NOW + timedelta(seconds=1),
                              status="withdrawn")   # compresses far below 16 KiB on disk: the cap is on the text, not the stored size
    odd = await make_row(db_session, image, payload={"text": {"nested": ["x"]}}, user_id=user, at=NOW + timedelta(seconds=2),
                         status="withdrawn")
    got = {e.row.id: (e.payload, e.payload_problem) for e in (await svc.queue(None, user, "all", None, 100)).items}
    assert got[big.id] == (None, "too_large") and got[repeated.id] == (None, "too_large") and got[odd.id] == (None, "invalid")
    assert (await svc.repo.get(big.id)).payload is None
    assert await code_of(svc.decide(big.id, "accepted", None, "a fine edit", None, NOW)) == "bad_payload"
    await svc.decide(big.id, "rejected", None, None, None, NOW)
    assert (await decision_of(db_session, big.id)).payload_sha256 == big.payload_sha256


HOSTILE = {   # name -> jsonb text; all below 16 KiB as jsonb prints them ('{"": ' per object level), deeper than Python's recursion limit
    "deep_object": '{"":' * 2500 + '"x"' + '}' * 2500,
    "deep_array": '[' * 5000 + ']' * 5000,
    "deep_inside_flat_key": '{"reason": "offensive", "comment": ' + '[' * 3000 + ']' * 3000 + '}',
    "many_numbers": '[' + ','.join(['1'] * 3000) + ']',
    "top_string": '"just a string"',
    "top_number": '42',
    "top_null": 'null',
    "top_bool": 'true',
    # flat objects whose values are not strings: a big number must never reach the driver (Python refuses >4300-digit ints)
    "flat_huge_int": '{"text": ' + '9' * 5000 + '}',
    # jsonb prints a number expanded: 1e10000 becomes 10,001 digits (under the cap; the driver would parse an int). 1e100000 would print
    # 100,001 digits and is already caught by the size cap (too_large).
    "flat_huge_exponent": '{"text": 1e10000}',
    "flat_bool": '{"text": true}',
    "flat_null": '{"reason": "offensive", "comment": null}',
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
async def test_hostile_payloads_are_unreadable_and_never_decoded(db_session, case):
    """A pulled jsonb nested thousands of levels deep (PostgreSQL accepts it) would make the driver's json decoder raise RecursionError,
    a flat number of more than 4300 digits a ValueError: the queue must still answer, mark the row unreadable, show the others, and let
    the owner reject it. Only objects of strings ever reach the driver."""
    svc = review_service_for(db_session)
    user = uuid.uuid4()
    hostile = {}
    for i, (name, raw) in enumerate([(case, HOSTILE[case])]):
        row_id = uuid.uuid4()
        await db_session.execute(text(
            "INSERT INTO contributions (id, user_id, kind, image_id, status, payload, payload_sha256, created_at, status_changed_at) "
            "VALUES (:id, :user, :kind, :image, 'pending', CAST(:payload AS jsonb), :sha, :at, :at)"),
            {"id": row_id, "user": user, "kind": "flag" if '"reason"' in raw else "note", "image": await make_image(db_session),
             "payload": raw, "sha": "0" * 64, "at": NOW + timedelta(seconds=i)})
        hostile[row_id] = name
    fine = await make_row(db_session, await make_image(db_session), user_id=user, at=NOW + timedelta(minutes=5))
    page = await svc.queue(None, user, "pending", None, 100)   # the default state: undecided pending, oldest first
    got = {e.row.id: (e.payload, e.payload_problem) for e in page.items}
    assert set(got) == set(hostile) | {fine.id}
    for row_id, name in hostile.items():
        assert got[row_id] == (None, "invalid"), name   # invalid, not too_large: the shape gate, not the size cap, caught them
    assert got[fine.id] == ({"text": "a better note"}, None)
    for row_id, name in hostile.items():
        assert (await svc.repo.get(row_id)).payload is None, name
        assert await code_of(svc.decide(row_id, "accepted", None, None, None, NOW)) == "bad_payload", name
        result = await svc.decide(row_id, "rejected", "unreadable", None, None, NOW)
        assert result.item.row.decision == "rejected" and result.item.payload_problem == "invalid", name
    assert [e.row.id for e in (await svc.queue(None, user, "pending", None, 100)).items] == [fine.id]


async def test_contributors_lists_display_names_counts_and_never_emails(db_session):
    svc = review_service_for(db_session)
    alice, bob = await make_user(db_session, "Alice"), await make_user(db_session, "Bob", status="disabled")
    ghost = uuid.uuid4()
    image = await make_image(db_session)
    await make_row(db_session, image, user_id=alice)
    await make_row(db_session, image, "flag", {"reason": "offensive"}, user_id=alice)
    decided = await make_row(db_session, await make_image(db_session), user_id=bob)
    await svc.decide(decided.id, "rejected", None, None, None, NOW)
    await make_row(db_session, image, user_id=ghost)
    people = {p.user_id: p for p in await svc.contributors()}
    assert (people[alice].display_name, people[alice].disabled, people[alice].pending) == ("Alice", False, 2)
    assert (people[bob].display_name, people[bob].disabled, people[bob].pending) == ("Bob", True, 0)
    assert (people[ghost].display_name, people[ghost].disabled, people[ghost].pending) == (None, False, 1)
    assert not any("example.invalid" in repr(vars(p)) for p in people.values())


# --- uploads (auth A6, D18) -------------------------------------------------------------------------------------------------------

UPLOAD = {"fileName": "cat picture.jpg", "sha256": "ab" * 32, "size": "204800"}


async def test_upload_rows_are_reviewed_without_an_image_and_without_an_earlier_decision(db_session):
    svc = review_service_for(db_session)
    user = await make_user(db_session, "Uploader")
    first = await make_row(db_session, None, "upload", dict(UPLOAD), user_id=user, at=NOW - timedelta(hours=2))
    second = await make_row(db_session, None, "upload", {**UPLOAD, "sha256": "cd" * 32}, user_id=user, at=NOW - timedelta(hours=1))
    note = await make_row(db_session, await make_image(db_session), user_id=user, at=NOW)
    result = await svc.decide(first.id, "accepted", "thanks", None, None, NOW)
    assert result.item.row.decision == "accepted" and result.item.payload == UPLOAD and result.already_flagged is False
    assert (await decision_of(db_session, first.id)).payload_sha256 == first.payload_sha256
    pending = (await svc.queue(None, user, "pending", None, 100)).items
    assert [e.row.id for e in pending] == [second.id, note.id]
    upload = pending[0]
    assert (upload.row.image_id, upload.row.image_status, upload.row.current_note, upload.row.currently_flagged) == (None, None, None, False)
    assert (upload.row.earlier_result, upload.row.earlier_decided_at) == (None, None)   # the earlier join compares image_id
    assert upload.payload == {**UPLOAD, "sha256": "cd" * 32} and upload.payload_problem is None
    assert [e.row.id for e in (await svc.queue("upload", user, "all", None, 100)).items] == [second.id, first.id]
    assert [e.row.id for e in (await svc.queue("note", user, "all", None, 100)).items] == [note.id]
    people = {p.user_id: p for p in await svc.contributors()}
    assert people[user].pending == 2
    await svc.decide(second.id, "rejected", None, None, None, NOW)
    assert (await decision_of(db_session, second.id)).decision == "rejected"
    assert {p.user_id: p for p in await svc.contributors()}[user].pending == 1


_HASH = "ab" * 32
UPLOAD_HOSTILE = {   # name -> (jsonb text, expected problem); every one is refused on accept and can be rejected
    "numeric_size": ('{"fileName": "a.jpg", "sha256": "' + _HASH + '", "size": 204800}', "invalid"),
    "nested_name": ('{"fileName": {"x": ["y"]}, "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
    "deep_size": ('{"fileName": "a.jpg", "sha256": "' + _HASH + '", "size": ' + "[" * 3000 + "]" * 3000 + '}', "invalid"),
    "huge_name": ('{"fileName": "' + "x" * 20000 + '", "sha256": "' + _HASH + '", "size": "5"}', "too_large"),
    "long_name": ('{"fileName": "' + "x" * 500 + '.jpg", "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
    "size_out_of_range": ('{"fileName": "a.jpg", "sha256": "' + _HASH + '", "size": "20971521"}', "invalid"),
    "upper_hex": ('{"fileName": "a.jpg", "sha256": "' + "AB" * 32 + '", "size": "5"}', "invalid"),
    "hash_mismatch": ('{"fileName": "a.jpg", "sha256": "' + _HASH + '", "size": "5"}', "hash_mismatch"),
    # names prod's sanitiser can never write (jsonb itself refuses \u0000 and lone surrogates, so those cannot arrive)
    "bidi_override_name": ('{"fileName": "cat\\u202egpj.exe", "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
    "newline_name": ('{"fileName": "cat\\npicture.jpg", "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
    "tab_name": ('{"fileName": "cat\\tpicture.jpg", "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
    "name_121_chars": ('{"fileName": "' + "n" * 117 + '.jpg", "sha256": "' + _HASH + '", "size": "5"}', "invalid"),
}


@pytest.mark.parametrize("case", sorted(UPLOAD_HOSTILE))
async def test_hostile_upload_payloads_can_only_be_rejected(db_session, case):
    """Pulled upload rows are untrusted: the SQL gate and check_payload treat them exactly like notes and flags."""
    svc = review_service_for(db_session)
    user, row_id = uuid.uuid4(), uuid.uuid4()
    raw, problem = UPLOAD_HOSTILE[case]
    await db_session.execute(text(
        "INSERT INTO contributions (id, user_id, kind, image_id, status, payload, payload_sha256, created_at, status_changed_at) "
        "VALUES (:id, :user, 'upload', NULL, 'pending', CAST(:payload AS jsonb), :sha, :at, :at)"),
        {"id": row_id, "user": user, "payload": raw, "sha": "0" * 64, "at": NOW})
    fine = await make_row(db_session, None, "upload", dict(UPLOAD), user_id=user, at=NOW + timedelta(minutes=1))
    got = {e.row.id: (e.payload is None, e.payload_problem) for e in (await svc.queue("upload", user, "pending", None, 100)).items}
    assert got == {row_id: (problem != "hash_mismatch", problem), fine.id: (False, None)}
    assert await code_of(svc.decide(row_id, "accepted", None, None, None, NOW)) == "bad_payload"
    result = await svc.decide(row_id, "rejected", None, None, None, NOW)
    assert result.item.row.decision == "rejected" and (await decision_of(db_session, row_id)).payload_sha256 == "0" * 64


async def _counts(session) -> tuple[int, int, int]:
    return tuple([(await session.execute(select(func.count()).select_from(model))).scalar_one()
                  for model in (Image, DescriptionNote, ImageExtras)])


async def test_upload_decisions_change_no_image_note_or_flag_and_write_one_decision_each(db_session):
    """Accept and reject of an upload: the decision row is the whole effect (D18). The counts are of whole tables inside this test's
    transaction (nothing else writes to the test database meanwhile), so any image, note or flag write would show."""
    await make_image(db_session, flagged=False)
    svc = review_service_for(db_session)
    user = uuid.uuid4()
    accepted = await make_row(db_session, None, "upload", dict(UPLOAD), user_id=user)
    rejected = await make_row(db_session, None, "upload", {**UPLOAD, "sha256": "cd" * 32}, user_id=user, at=NOW + timedelta(seconds=1))
    before = await _counts(db_session)
    await svc.decide(accepted.id, "accepted", "thanks", None, None, NOW)
    await svc.decide(rejected.id, "rejected", None, None, None, NOW)
    await db_session.flush()
    assert await _counts(db_session) == before
    for row, result in ((accepted, "accepted"), (rejected, "rejected")):
        decisions = (await db_session.execute(select(ContributionDecision)
                                              .where(ContributionDecision.contribution_id == row.id))).scalars().all()
        assert [(d.decision, d.payload_sha256) for d in decisions] == [(result, row.payload_sha256)]


# --- Review Focus 2: two tabs decide the same row ---------------------------------------------------------------------------------

async def test_two_concurrent_decides_one_decision_one_note_write(db_engine):
    image_id, contribution_id = uuid.uuid4(), uuid.uuid4()
    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        session.add(Image(id=image_id, filename=f"review-race-{image_id}.jpg", status="active"))
        await session.flush()
        await make_row(session, image_id, payload={"text": "proposal"})
        row = (await session.execute(select(Contribution).where(Contribution.image_id == image_id))).scalar_one()
        contribution_id = row.id
        await session.commit()
    try:
        first = AsyncSession(db_engine, expire_on_commit=False)
        second = AsyncSession(db_engine, expire_on_commit=False)
        try:
            # tab one decides and keeps its transaction open
            await review_service_for(first).decide(contribution_id, "accepted", None, "tab one", None, NOW)
            # tab two starts: its checks pass (tab one's row is not committed), then it must wait on the decision row, before it
            # ever touches the note (insert first, D13): a spy on its ImageService proves it never got to the write
            svc_two = review_service_for(second)
            writes = []
            real_write = svc_two.image_service.set_description_note

            async def spy(image, text):
                writes.append(text)
                return await real_write(image, text)

            svc_two.image_service.set_description_note = spy
            second_tab = asyncio.create_task(svc_two.decide(contribution_id, "accepted", None, "tab two", None, NOW))
            await asyncio.sleep(0.5)
            assert not second_tab.done(), "the second tab should be waiting on the first tab's decision row"
            await first.commit()
            with pytest.raises(ContributionReviewError) as raised:
                await second_tab
            assert raised.value.code == "already_decided"
            assert writes == [], "the losing tab must not reach the note write"
            await second.rollback()
        finally:
            await first.close()
            await second.close()
        async with AsyncSession(db_engine) as check:
            decisions = (await check.execute(select(ContributionDecision).where(ContributionDecision.contribution_id == contribution_id))).scalars().all()
            assert len(decisions) == 1 and decisions[0].decision == "accepted"
            assert (await check.execute(select(DescriptionNote.text).where(DescriptionNote.image_id == image_id))).scalar_one() == "tab one"
    finally:
        async with AsyncSession(db_engine) as cleanup:
            await cleanup.execute(delete(ContributionDecision).where(ContributionDecision.contribution_id == contribution_id))
            await cleanup.execute(delete(Contribution).where(Contribution.image_id == image_id))
            await cleanup.execute(delete(Image).where(Image.id == image_id))   # cascades its note and lemma rows
            await cleanup.commit()


async def test_two_concurrent_decides_of_an_upload_one_decision(db_engine):
    """The A5 race for an upload: tab two waits on tab one's decision row and then answers already_decided; one decision row."""
    async with AsyncSession(db_engine, expire_on_commit=False) as session:
        row = await make_row(session, None, "upload", {**UPLOAD, "sha256": os.urandom(32).hex()})
        contribution_id = row.id
        await session.commit()
    try:
        first = AsyncSession(db_engine, expire_on_commit=False)
        second = AsyncSession(db_engine, expire_on_commit=False)
        try:
            await review_service_for(first).decide(contribution_id, "accepted", None, None, None, NOW)
            second_tab = asyncio.create_task(review_service_for(second).decide(contribution_id, "rejected", None, None, None, NOW))
            await asyncio.sleep(0.5)
            assert not second_tab.done(), "the second tab should be waiting on the first tab's decision row"
            await first.commit()
            with pytest.raises(ContributionReviewError) as raised:
                await second_tab
            assert raised.value.code == "already_decided"
            await second.rollback()
        finally:
            await first.close()
            await second.close()
        async with AsyncSession(db_engine) as check:
            decisions = (await check.execute(select(ContributionDecision)
                                             .where(ContributionDecision.contribution_id == contribution_id))).scalars().all()
            assert [d.decision for d in decisions] == ["accepted"]
    finally:
        async with AsyncSession(db_engine) as cleanup:
            await cleanup.execute(delete(ContributionDecision).where(ContributionDecision.contribution_id == contribution_id))
            await cleanup.execute(delete(Contribution).where(Contribution.id == contribution_id))
            await cleanup.commit()
