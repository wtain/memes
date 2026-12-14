"""Owner review of pulled contributions on dev (auth A5, Task 3): ContributionReviewService over in-memory fakes, and the three
/api/admin/contributions routes through a mini app. No database, no network. The real-database behaviour (note write, flag, popularity
edge, the two-tab race) is in tests/integration/test_contribution_review.py; the prod 404 of the routes in test_prod_stage.py.

Design: docs/superpowers/plans/2026-12-06-a5-review-on-dev-and-sync.md (Revalidation D4, D5, D7, D11-D14, D16).
"""
import contextlib
import json
import logging
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import config.stage
from Backend.app import stage_policy
from Backend.app.api import admin_contributions as review_api
from Backend.app.contributions.constants import COMMENT_MAX_CHARS, note_max_chars, payload_sha256
from Backend.app.error_handlers import validation_error_handler
from Backend.app.repositories.contribution_review_repository import REVIEW_KINDS, ReviewRow
from Backend.app.services.contribution_review_service import (
    ContributionReviewError, ContributionReviewService, check_payload,
)
from Backend.app.stage_policy import DEV_ONLY, DEV_ONLY_ROUTER_MODULES, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .test_people_endpoints import FakeDb

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
SCHEMAS = Path(__file__).resolve().parents[2] / "shared" / "schemas"
UPLOAD = {"fileName": "cat picture.jpg", "sha256": "ab" * 32, "size": "204800"}   # the payload the prod upload route writes (A6 D2)
ROUTES = {("GET", "/api/admin/contributions"), ("GET", "/api/admin/contributions/contributors"),
          ("POST", "/api/admin/contributions/{contribution_id}/decide")}


# --- fakes ------------------------------------------------------------------------------------------------------------------------

class FakeImages:
    """ImageRepository's two reads the review needs, plus the state the fake ImageService writes."""

    def __init__(self):
        self.status, self.flagged, self.notes = {}, {}, {}

    def add(self, status="active", flagged=False, note=None):
        image_id = uuid.uuid4()
        self.status[str(image_id)], self.flagged[str(image_id)] = status, flagged
        if note is not None:
            self.notes[str(image_id)] = note
        return image_id

    async def get_status(self, image_id):
        return self.status.get(image_id)

    async def get_is_flagged(self, image_id):
        return self.flagged.get(image_id, False)


class FakeImageService:
    def __init__(self, images: FakeImages, fail: bool = False):
        self.images, self.fail, self.calls = images, fail, []

    async def set_description_note(self, image_id, text):
        self.calls.append(("note", image_id, text))
        if self.fail:
            raise HTTPException(status_code=422, detail="free text from ImageService")
        self.images.notes[image_id] = text

    async def mark_flagged(self, image_id, reason=None, duplicate_of=None):
        self.calls.append(("flag", image_id, reason, duplicate_of))
        if self.fail:
            raise HTTPException(status_code=409, detail={"code": "comics_source_flag"})
        self.images.flagged[image_id] = True


class FakeRepo:
    """ContributionReviewRepository in memory: rows as the pull left them, decisions keyed by contribution id."""

    def __init__(self, images: FakeImages):
        self.images, self.rows, self.decisions, self.users = images, [], {}, {}
        self.insert_answers = []   # a forced answer of insert_decision (False = another tab won the insert)
        self.savepoints = []       # "committed" or "rolled_back"

    def user(self, name="Alice", status="active"):
        user_id = uuid.uuid4()
        self.users[user_id] = SimpleNamespace(display_name=name, status=status, email=f"{name.lower()}@example.invalid")
        return user_id

    def add(self, kind="note", payload=None, user_id=None, image_id=None, status="pending", at=NOW, sha=None, too_large=False):
        payload = payload if payload is not None else ({"text": "a better note"} if kind != "upload" else dict(UPLOAD))
        if image_id is None and kind != "upload":   # an upload row has no image (A6)
            image_id = self.images.add()
        row = SimpleNamespace(id=uuid.uuid4(), user_id=user_id or self.user(), kind=kind, image_id=image_id,
                              status=status, payload=None if too_large else payload, payload_too_large=too_large,
                              payload_sha256=sha or payload_sha256(payload), created_at=at)
        self.rows.append(row)
        return row

    def _view(self, row) -> ReviewRow:
        any_d = self.decisions.get(row.id)
        d = any_d if any_d is not None and any_d.payload_sha256 == row.payload_sha256 else None
        flat = row.payload_too_large or (isinstance(row.payload, dict) and all(isinstance(v, str) for v in row.payload.values()))
        earlier = sorted((self.decisions[o.id] for o in self.rows
                          if o.id in self.decisions and row.image_id is not None   # SQL: a null image_id equals nothing
                          and (o.user_id, o.image_id, o.kind) == (row.user_id, row.image_id, row.kind)
                          and (o.created_at, o.id) < (row.created_at, row.id)), key=lambda x: x.decided_at)
        user = self.users.get(row.user_id)
        image = str(row.image_id) if row.image_id is not None else None
        return ReviewRow(id=row.id, user_id=row.user_id, kind=row.kind, image_id=row.image_id, status=row.status,
                         payload=row.payload if flat else None,
                         payload_too_large=row.payload_too_large, payload_flat=flat,
                         payload_sha256=row.payload_sha256, created_at=row.created_at,
                         contributor_name=user.display_name if user else None, contributor_status=user.status if user else None,
                         decision=d.decision if d else None, decision_comment=d.comment if d else None,
                         decided_at=d.decided_at if d else None,
                         earlier_result=earlier[-1].decision if earlier else None,
                         earlier_decided_at=earlier[-1].decided_at if earlier else None,
                         image_status=self.images.status.get(image), current_note=self.images.notes.get(image),
                         currently_flagged=self.images.flagged.get(image, False),
                         rank=0 if row.status == "pending" and any_d is None else 1)

    async def get(self, contribution_id):
        row = next((r for r in self.rows if r.id == contribution_id and r.kind in REVIEW_KINDS), None)
        return None if row is None else self._view(row)

    async def has_decision(self, contribution_id):
        return contribution_id in self.decisions

    async def insert_decision(self, contribution_id, decision, sha, comment, decided_at):
        if self.insert_answers:
            return self.insert_answers.pop(0)
        if contribution_id in self.decisions:
            return False
        self.decisions[contribution_id] = SimpleNamespace(decision=decision, payload_sha256=sha, comment=comment, decided_at=decided_at)
        return True

    @contextlib.asynccontextmanager
    async def savepoint(self):
        before = dict(self.decisions)
        try:
            yield
        except BaseException:
            self.decisions = before
            self.savepoints.append("rolled_back")
            raise
        self.savepoints.append("committed")

    async def queue(self, kind, user_id, state, after, limit):
        views = [self._view(r) for r in self.rows if r.kind in REVIEW_KINDS]
        views = [v for v in views if (kind is None or v.kind == kind) and (user_id is None or v.user_id == user_id)]
        if state == "pending":
            views = [v for v in views if v.rank == 0]
        elif state == "decided":
            views = [v for v in views if v.id in self.decisions]
        views.sort(key=lambda v: (v.rank, v.created_at, v.id))
        if after is not None:
            views = [v for v in views if (v.rank, v.created_at, v.id) > after]
        return views[:limit]

    async def contributors(self):
        out = []
        for user_id in sorted({r.user_id for r in self.rows}, key=str):
            user = self.users.get(user_id)
            pending = sum(1 for r in self.rows if r.user_id == user_id and self._view(r).rank == 0)
            out.append(SimpleNamespace(user_id=user_id, display_name=user.display_name if user else None,
                                       disabled=bool(user and user.status == "disabled"), pending=pending))
        return out


@pytest.fixture
def world():
    images = FakeImages()
    repo = FakeRepo(images)
    service_images = FakeImageService(images)
    return repo, images, service_images, ContributionReviewService(repo, service_images, images)


async def code_of(awaitable):
    with pytest.raises(ContributionReviewError) as raised:
        await awaitable
    return raised.value.code


# --- payload shape (D5) -----------------------------------------------------------------------------------------------------------

def test_check_payload_accepts_the_shapes_the_prod_service_writes():
    img, other = uuid.uuid4(), uuid.uuid4()
    for kind, payload in (("note", {"text": "x"}), ("note", {"text": "y" * note_max_chars()}), ("flag", {"reason": "offensive"}),
                          ("flag", {"reason": "other", "comment": "c" * COMMENT_MAX_CHARS}),
                          ("flag", {"reason": "duplicate", "duplicateOf": str(other)}),
                          ("flag", {"reason": "duplicate", "duplicateOf": str(other), "comment": "same"})):
        assert check_payload(kind, payload, img) is None, payload


def test_check_payload_accepts_the_upload_shapes_the_prod_route_writes():
    """A6 D18: keys exactly fileName, sha256, size; all strings; size 1..20 MiB in ASCII digits; an upload has no image."""
    for payload in (UPLOAD, {**UPLOAD, "size": "1"}, {**UPLOAD, "size": "20971520"}, {**UPLOAD, "fileName": "n" * 116 + ".jpg"},
                    {**UPLOAD, "fileName": "кот на крыше.png"}, {**UPLOAD, "sha256": "0123456789abcdef" * 4}):
        assert check_payload("upload", payload, None) is None, payload


@pytest.mark.parametrize("payload", [
    {}, {"fileName": "a.jpg", "sha256": "ab" * 32}, {**UPLOAD, "extra": "x"}, {**UPLOAD, "text": "x"},
    {**UPLOAD, "size": 204800}, {**UPLOAD, "size": "0"}, {**UPLOAD, "size": "20971521"}, {**UPLOAD, "size": "-5"},
    {**UPLOAD, "size": "1e5"}, {**UPLOAD, "size": " 5"}, {**UPLOAD, "size": "5.0"}, {**UPLOAD, "size": ""},
    {**UPLOAD, "size": "\u0665"}, {**UPLOAD, "size": "9" * 5000}, {**UPLOAD, "size": None}, {**UPLOAD, "size": {"n": "1"}},
    {**UPLOAD, "sha256": "AB" * 32}, {**UPLOAD, "sha256": "ab" * 31}, {**UPLOAD, "sha256": "ab" * 33}, {**UPLOAD, "sha256": "zz" * 32},
    {**UPLOAD, "sha256": 5}, {**UPLOAD, "fileName": ""}, {**UPLOAD, "fileName": "   "}, {**UPLOAD, "fileName": "a\x00b.jpg"},
    {**UPLOAD, "fileName": "n" * 117 + ".jpg"}, {**UPLOAD, "fileName": "x" * 100_000}, {**UPLOAD, "fileName": ["a.jpg"]},
    {**UPLOAD, "fileName": {"nested": "a.jpg"}}, "just a string", None, ["fileName"],
    # characters prod's sanitize_filename drops (Cc, Cf, Cs, Co, Zl, Zp): a pulled name holding one was not written by prod
    {**UPLOAD, "fileName": "cat\u202egpj.exe"}, {**UPLOAD, "fileName": "cat\npicture.jpg"}, {**UPLOAD, "fileName": "cat\tpicture.jpg"},
    {**UPLOAD, "fileName": "cat\x00.jpg"}, {**UPLOAD, "fileName": "cat\ud800.jpg"}, {**UPLOAD, "fileName": "cat\u200b.jpg"},
    {**UPLOAD, "fileName": "cat\ue000.jpg"}, {**UPLOAD, "fileName": "cat\u2028.jpg"}, {**UPLOAD, "fileName": "cat\u2029.jpg"},
    {**UPLOAD, "fileName": "cat\x7f.jpg"}, {**UPLOAD, "fileName": " cat.jpg"}, {**UPLOAD, "fileName": "cat.jpg "},
    {**UPLOAD, "fileName": "n" * 121}, {**UPLOAD, "fileName": " " + "n" * 116 + ".jpg"}, {**UPLOAD, "fileName": ".hidden.jpg"},
])
def test_check_payload_refuses_any_other_upload_shape(payload):
    assert check_payload("upload", payload, None) == "invalid"


@pytest.mark.parametrize("original", [
    "cat picture.jpg", "  spaced  .jpg", "cat\u202egpj.exe", "a\nb\tc.png", "x\x00y.jpg", "\u200bzero.jpg", "line\u2028sep.jpg",
    "../../etc/passwd", "CON.jpg", "...", "", None, "n" * 500 + ".jpg", "\u043a\u043e\u0442" * 100 + ".png", "a<b>c:d.jpg",
    "\u3000ideographic.jpg", "nbsp\u00a0.jpg", " .. dots ..jpg", "n" * 116 + " .jpg",
])
def test_every_name_the_prod_route_writes_passes_the_review_check(original):
    """The dev check equals what prod writes: upload_file_name's output is always readable, whatever the client sent."""
    from Backend.app.services.contribution_upload_service import upload_file_name
    ext = ".png" if original and original.endswith(".png") else ".jpg"
    assert check_payload("upload", {**UPLOAD, "fileName": upload_file_name(original, ext)}, None) is None, repr(original)


def test_check_payload_refuses_an_unknown_kind():
    assert check_payload("bogus", {"text": "x"}, uuid.uuid4()) == "invalid"


@pytest.mark.parametrize("kind,payload", [
    ("note", {}), ("note", {"text": ""}), ("note", {"text": "   "}), ("note", {"text": 5}), ("note", {"text": ["x"]}),
    ("note", {"text": {"nested": "x"}}), ("note", {"text": "x", "extra": "y"}), ("note", {"text": "a\x00b"}),
    ("note", {"text": "y" * 1001}), ("note", "just a string"), ("note", None), ("note", ["text"]),
    ("flag", {}), ("flag", {"reason": "bogus"}), ("flag", {"reason": 5}), ("flag", {"reason": "offensive", "comment": 5}),
    ("flag", {"reason": "offensive", "comment": "c" * 301}), ("flag", {"reason": "offensive", "extra": "x"}),
    ("flag", {"reason": "duplicate"}), ("flag", {"reason": "offensive", "duplicateOf": "SAME_AS_OTHER"}),
    ("flag", {"reason": "duplicate", "duplicateOf": "not-a-uuid"}), ("flag", {"reason": "duplicate", "duplicateOf": "SELF"}),
    ("upload", {"anything": "x"}), ("note", UPLOAD), ("flag", UPLOAD),
])
def test_check_payload_refuses_anything_else(kind, payload):
    img, other = uuid.uuid4(), uuid.uuid4()
    if isinstance(payload, dict) and payload.get("duplicateOf") in ("SELF", "SAME_AS_OTHER"):
        payload = {**payload, "duplicateOf": str(img) if payload["duplicateOf"] == "SELF" else str(other)}
    assert check_payload(kind, payload, img) == "invalid"


# --- accept and reject ------------------------------------------------------------------------------------------------------------

async def test_accept_note_writes_the_proposal_and_records_the_decision_with_the_rows_hash(world):
    repo, images, service_images, svc = world
    row = repo.add(payload={"text": "a better note"})
    result = await svc.decide(row.id, "accepted", None, None, None, NOW)
    assert service_images.calls == [("note", str(row.image_id), "a better note")]
    decision = repo.decisions[row.id]
    assert (decision.decision, decision.payload_sha256, decision.comment, decision.decided_at) == ("accepted", row.payload_sha256, None, NOW)
    assert result.item.row.decision == "accepted" and result.item.row.current_note == "a better note" and result.already_flagged is False
    assert repo.savepoints == ["committed"]


async def test_accept_note_with_an_edited_text_writes_the_cleaned_edit(world):
    repo, images, service_images, svc = world
    row = repo.add(payload={"text": "a better note"})
    await svc.decide(row.id, "accepted", "  thanks!  ", "  the owner's\r\nedit  ", None, NOW)
    assert service_images.calls == [("note", str(row.image_id), "the owner's\nedit")]
    assert repo.decisions[row.id].comment == "thanks!" and repo.decisions[row.id].payload_sha256 == row.payload_sha256


async def test_reject_records_only_the_decision_and_ignores_final_text_and_duplicate_of(world):
    repo, images, service_images, svc = world
    note, flag = repo.add(), repo.add("flag", {"reason": "offensive"})
    await svc.decide(note.id, "rejected", "not this time", "ignored edit", None, NOW)
    await svc.decide(flag.id, "rejected", "   ", None, uuid.uuid4(), NOW)
    assert service_images.calls == []
    assert (repo.decisions[note.id].decision, repo.decisions[note.id].comment) == ("rejected", "not this time")
    assert (repo.decisions[flag.id].decision, repo.decisions[flag.id].comment) == ("rejected", None)   # an empty comment is null


@pytest.mark.parametrize("reason,mark", [("not_a_meme", "not_a_meme"), ("offensive", "offensive"), ("broken_image", "broken_image"),
                                         ("other", "other")])
async def test_accept_flag_uses_the_reason_mapping(world, reason, mark):
    repo, images, service_images, svc = world
    payload = {"reason": reason, "comment": "why"} if reason == "other" else {"reason": reason}
    row = repo.add("flag", payload)
    result = await svc.decide(row.id, "accepted", None, None, None, NOW)
    assert service_images.calls == [("flag", str(row.image_id), mark, None)]
    assert result.item.row.currently_flagged is True and result.already_flagged is False


async def test_accept_duplicate_flag_passes_the_keeper_and_the_owner_may_override_it(world):
    repo, images, service_images, svc = world
    keeper, other = images.add(), images.add()
    row = repo.add("flag", {"reason": "duplicate", "duplicateOf": str(keeper)})
    await svc.decide(row.id, "accepted", None, None, None, NOW)
    second = repo.add("flag", {"reason": "duplicate", "duplicateOf": str(keeper)})
    await svc.decide(second.id, "accepted", None, None, other, NOW)
    assert service_images.calls == [("flag", str(row.image_id), "duplicate_review", str(keeper)),
                                    ("flag", str(second.image_id), "duplicate_review", str(other))]


async def test_accepting_a_flag_on_an_already_flagged_image_is_idempotent(world):
    repo, images, service_images, svc = world
    row = repo.add("flag", {"reason": "offensive"}, image_id=images.add(flagged=True))
    result = await svc.decide(row.id, "accepted", None, None, None, NOW)
    assert service_images.calls == [] and result.already_flagged is True
    assert repo.decisions[row.id].decision == "accepted"


# --- refusals ---------------------------------------------------------------------------------------------------------------------

async def test_not_found_for_a_missing_row(world):
    repo, images, service_images, svc = world
    assert await code_of(svc.decide(uuid.uuid4(), "accepted", None, None, None, NOW)) == "not_found"


# --- uploads (A6 D18) -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("decision", ["accepted", "rejected"])
async def test_an_upload_decision_is_the_whole_effect(world, decision):
    """The file reaches the ingestion inbox with a pull whatever the decision says: decide never looks for it or for an image."""
    repo, images, service_images, svc = world
    row = repo.add("upload")
    assert row.image_id is None
    result = await svc.decide(row.id, decision, "  fine  ", None, None, NOW)
    assert service_images.calls == [] and images.status == {}
    stored = repo.decisions[row.id]
    assert (stored.decision, stored.payload_sha256, stored.comment) == (decision, row.payload_sha256, "fine")
    assert result.item.row.decision == decision and result.item.payload == UPLOAD and result.already_flagged is False
    assert repo.savepoints == ["committed"]
    assert await code_of(svc.decide(row.id, decision, None, None, None, NOW)) == "already_decided"


async def test_an_upload_accept_takes_no_final_text_and_no_keeper(world):
    repo, images, service_images, svc = world
    row = repo.add("upload")
    assert await code_of(svc.decide(row.id, "accepted", None, "a text", None, NOW)) == "bad_final_text"
    assert await code_of(svc.decide(row.id, "accepted", None, None, uuid.uuid4(), NOW)) == "bad_duplicate"
    assert repo.decisions == {}
    await svc.decide(row.id, "rejected", None, "ignored on a reject", uuid.uuid4(), NOW)
    assert repo.decisions[row.id].decision == "rejected"


async def test_an_unreadable_upload_payload_can_only_be_rejected(world):
    """Hostile pulled payloads: a numeric size, a nested value, a huge string, a hash that does not match. Refused like a note."""
    repo, images, service_images, svc = world
    rows = [repo.add("upload", {**UPLOAD, "size": 204800}), repo.add("upload", {**UPLOAD, "fileName": {"x": "y"}}),
            repo.add("upload", too_large=True), repo.add("upload", {**UPLOAD, "fileName": "x" * 5000}),
            repo.add("upload", dict(UPLOAD), sha="0" * 64)]
    problems = {e.row.id: e.payload_problem for e in (await svc.queue("upload", None, "pending", None, 50)).items}
    assert [problems[r.id] for r in rows] == ["invalid", "invalid", "too_large", "invalid", "hash_mismatch"]
    for row in rows:
        assert await code_of(svc.decide(row.id, "accepted", None, None, None, NOW)) == "bad_payload"
    for row in rows:
        await svc.decide(row.id, "rejected", None, None, None, NOW)
        assert repo.decisions[row.id].payload_sha256 == row.payload_sha256
    assert service_images.calls == []


async def test_uploads_join_the_queue_and_the_kind_filter_and_never_carry_an_earlier_decision(world):
    repo, images, service_images, svc = world
    user = repo.user("Uploader")
    first = repo.add("upload", user_id=user, at=NOW - timedelta(hours=2))
    second = repo.add("upload", {**UPLOAD, "sha256": "cd" * 32}, user_id=user, at=NOW - timedelta(hours=1))
    note = repo.add(at=NOW)
    await svc.decide(first.id, "accepted", None, None, None, NOW)
    pending = await svc.queue(None, None, "pending", None, 50)
    assert [e.row.id for e in pending.items] == [second.id, note.id]
    assert [e.row.id for e in (await svc.queue("upload", None, "all", None, 50)).items] == [second.id, first.id]
    assert (await svc.repo.get(second.id)).earlier_result is None   # D18: uploads have no image, the earlier join never matches
    assert {p.user_id: p.pending for p in await svc.contributors()}[user] == 1


@pytest.mark.parametrize("status", ["withdrawn", "superseded"])
async def test_a_row_pulled_as_not_pending_cannot_be_decided(world, status):
    """Review Focus 1: the contributor withdrew or replaced it before the pull."""
    repo, images, service_images, svc = world
    row = repo.add(status=status)
    for decision in ("accepted", "rejected"):
        assert await code_of(svc.decide(row.id, decision, None, None, None, NOW)) == "not_pending"
    assert repo.decisions == {} and service_images.calls == []


async def test_already_decided_before_anything_else(world):
    repo, images, service_images, svc = world
    row = repo.add()
    await svc.decide(row.id, "rejected", None, None, None, NOW)
    images.status.pop(str(row.image_id))   # even with the image gone, the second click learns it was decided
    for decision in ("accepted", "rejected"):
        assert await code_of(svc.decide(row.id, decision, None, None, None, NOW)) == "already_decided"
    assert repo.decisions[row.id].decision == "rejected"


async def test_losing_the_insert_race_answers_already_decided_and_applies_nothing(world):
    """Review Focus 2: the other tab inserted its decision between this tab's check and its insert."""
    repo, images, service_images, svc = world
    row = repo.add()
    repo.insert_answers = [False]
    assert await code_of(svc.decide(row.id, "accepted", None, None, None, NOW)) == "already_decided"
    assert service_images.calls == [] and images.notes == {}


async def test_image_gone_for_a_note_on_a_missing_flagged_or_inactive_image_but_reject_is_allowed(world):
    """Review Focus 3."""
    repo, images, service_images, svc = world
    gone = repo.add()
    images.status.pop(str(gone.image_id))
    flagged = repo.add(image_id=images.add(flagged=True))
    pending = repo.add(image_id=images.add(status="pending"))
    flag_gone = repo.add("flag", {"reason": "offensive"})
    images.status.pop(str(flag_gone.image_id))
    for row in (gone, flagged, pending, flag_gone):
        assert await code_of(svc.decide(row.id, "accepted", None, None, None, NOW)) == "image_gone"
    assert service_images.calls == [] and repo.decisions == {}
    await svc.decide(gone.id, "rejected", None, None, None, NOW)
    assert repo.decisions[gone.id].decision == "rejected"


async def test_bad_final_text_and_too_long(world):
    repo, images, service_images, svc = world
    note, flag = repo.add(), repo.add("flag", {"reason": "offensive"})
    for text, code in (("", "bad_final_text"), ("   \n ", "bad_final_text"), ("a\x00b", "bad_final_text"), ("\ud800", "bad_final_text"),
                       ("x" * (note_max_chars() + 1), "too_long")):
        assert await code_of(svc.decide(note.id, "accepted", None, text, None, NOW)) == code, repr(text)
    assert await code_of(svc.decide(flag.id, "accepted", None, "text for a flag", None, NOW)) == "bad_final_text"
    assert service_images.calls == [] and repo.decisions == {}


async def test_bad_duplicate_and_duplicate_gone(world):
    repo, images, service_images, svc = world
    keeper = images.add()
    note = repo.add()
    offensive = repo.add("flag", {"reason": "offensive"})
    dup = repo.add("flag", {"reason": "duplicate", "duplicateOf": str(keeper)})
    assert await code_of(svc.decide(note.id, "accepted", None, None, keeper, NOW)) == "bad_duplicate"
    assert await code_of(svc.decide(offensive.id, "accepted", None, None, keeper, NOW)) == "bad_duplicate"
    assert await code_of(svc.decide(dup.id, "accepted", None, None, dup.image_id, NOW)) == "bad_duplicate"
    assert await code_of(svc.decide(dup.id, "accepted", None, None, uuid.uuid4(), NOW)) == "duplicate_gone"
    images.status.pop(str(keeper))
    assert await code_of(svc.decide(dup.id, "accepted", None, None, None, NOW)) == "duplicate_gone"
    assert service_images.calls == [] and repo.decisions == {}


async def test_bad_comment(world):
    repo, images, service_images, svc = world
    row = repo.add()
    for comment in ("a\x00b", "c" * (COMMENT_MAX_CHARS + 1)):
        assert await code_of(svc.decide(row.id, "rejected", comment, None, None, NOW)) == "bad_comment"
    await svc.decide(row.id, "rejected", "c" * COMMENT_MAX_CHARS, None, None, NOW)


async def test_an_unreadable_payload_can_only_be_rejected(world):
    repo, images, service_images, svc = world
    big = repo.add(too_large=True)
    odd = repo.add(payload={"text": "x", "script": "<b>"})
    tampered = repo.add(payload={"text": "x"}, sha="0" * 64)
    for row in (big, odd, tampered):
        assert await code_of(svc.decide(row.id, "accepted", None, "a fine edit", None, NOW)) == "bad_payload"
    assert service_images.calls == []
    for row in (big, odd, tampered):
        await svc.decide(row.id, "rejected", None, None, None, NOW)
        assert repo.decisions[row.id].payload_sha256 == row.payload_sha256   # the stored hash, the one prod compares (D4)


async def test_an_image_service_refusal_becomes_apply_failed_and_rolls_the_decision_back(world):
    repo, images, service_images, svc = world
    failing = FakeImageService(images, fail=True)
    svc = ContributionReviewService(repo, failing, images)
    note, flag = repo.add(), repo.add("flag", {"reason": "offensive"})
    for row in (note, flag):
        with pytest.raises(ContributionReviewError) as raised:
            await svc.decide(row.id, "accepted", None, None, None, NOW)
        assert raised.value.code == "apply_failed" and "free text" not in str(raised.value)
    assert repo.decisions == {} and repo.savepoints == ["rolled_back", "rolled_back"]


# --- queue ------------------------------------------------------------------------------------------------------------------------

async def test_queue_puts_undecided_pending_first_oldest_first_and_pages(world):
    repo, images, service_images, svc = world
    old_withdrawn = repo.add(status="withdrawn", at=NOW - timedelta(days=9))
    decided = repo.add(at=NOW - timedelta(days=8))
    a = repo.add(at=NOW - timedelta(days=2))
    b = repo.add("flag", {"reason": "offensive"}, at=NOW - timedelta(days=1))
    await svc.decide(decided.id, "rejected", None, None, None, NOW)
    pending = await svc.queue(None, None, "pending", None, 50)
    assert [e.row.id for e in pending.items] == [a.id, b.id] and pending.next_cursor is None
    every = await svc.queue(None, None, "all", None, 2)
    assert [e.row.id for e in every.items] == [a.id, b.id] and every.next_cursor
    rest = await svc.queue(None, None, "all", every.next_cursor, 2)
    assert [e.row.id for e in rest.items] == [old_withdrawn.id, decided.id] and rest.next_cursor is None
    assert [e.row.id for e in (await svc.queue(None, None, "decided", None, 50)).items] == [decided.id]
    assert [e.row.id for e in (await svc.queue("flag", None, "pending", None, 50)).items] == [b.id]
    assert [e.row.id for e in (await svc.queue(None, a.user_id, "all", None, 50)).items] == [a.id]


async def test_queue_marks_unreadable_payloads(world):
    repo, images, service_images, svc = world
    big = repo.add(too_large=True)
    odd = repo.add(payload={"text": {"nested": "x"}})
    tampered = repo.add(payload={"text": "x"}, sha="0" * 64)
    fine = repo.add()
    got = {e.row.id: (e.payload, e.payload_problem) for e in (await svc.queue(None, None, "all", None, 50)).items}
    assert got[big.id] == (None, "too_large") and got[odd.id] == (None, "invalid")
    assert got[tampered.id] == ({"text": "x"}, "hash_mismatch") and got[fine.id] == ({"text": "a better note"}, None)


async def test_queue_validates_its_inputs(world):
    repo, images, service_images, svc = world
    for cursor in ("###", "bm90IGEgY3Vyc29y", "Mnwyb2RheXx4"):   # garbage, "not a cursor", a rank outside 0..1
        assert await code_of(svc.queue(None, None, "all", cursor, 10)) == "bad_cursor"
    with pytest.raises(ValueError):
        await svc.queue("bogus", None, "all", None, 10)
    with pytest.raises(ValueError):
        await svc.queue(None, None, "everything", None, 10)


# --- routes -----------------------------------------------------------------------------------------------------------------------

def check_schema(value, file):
    """Structural check against shared/schemas (required, no extras, nested objects)."""
    schema = json.loads((SCHEMAS / file).read_text(encoding="utf-8"))
    assert set(schema["required"]) <= set(value) <= set(schema["properties"]), (sorted(value), file)
    for key, prop in schema["properties"].items():
        item = value[key]
        if item is None:
            assert "null" in prop["type"], (key, file)
        elif isinstance(item, dict) and "properties" in prop:
            assert set(prop["required"]) <= set(item) <= set(prop["properties"]), (key, file)


def make_client(monkeypatch, world, stage="dev"):
    repo, images, service_images, svc = world
    monkeypatch.setattr(config.stage, "STAGE", stage)
    clear_policy_cache()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(review_api.router, prefix="/api")
    app.dependency_overrides[get_async_db] = lambda: FakeDb()
    app.dependency_overrides[review_api.get_review_service] = lambda: svc
    return TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_policy():
    clear_policy_cache()
    yield
    clear_policy_cache()


def test_policy_has_three_dev_only_lines_and_the_router_is_dev_only():
    mine = {key: verdict for key, verdict in ROUTE_POLICY.items() if key[1].startswith("/api/admin/contributions")}
    assert set(mine) == ROUTES and set(mine.values()) == {DEV_ONLY}
    assert "admin_contributions" in DEV_ONLY_ROUTER_MODULES
    assert all(isinstance(r, stage_policy.StageRoute) for r in review_api.router.routes)


def test_list_and_contributors_match_the_schemas_and_never_carry_an_email(monkeypatch, world):
    repo, images, service_images, svc = world
    alice, gone = repo.user("Alice"), uuid.uuid4()
    repo.add(user_id=alice)
    repo.add("flag", {"reason": "offensive"}, user_id=repo.user("Bob", status="disabled"))
    repo.add(user_id=gone)
    client = make_client(monkeypatch, world)
    page = client.get("/api/admin/contributions")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    body = page.json()
    check_schema(body, "contribution-review-page.schema.json")
    for item in body["items"]:
        check_schema(item, "contribution-review-item.schema.json")
        assert item["imageUrl"] == f"/api/images/{item['imageId']}" and item["alreadyFlagged"] is False
    names = {i["contributorName"]: i["contributorDisabled"] for i in body["items"]}
    assert names == {"Alice": False, "Bob": True, None: False}
    people = client.get("/api/admin/contributions/contributors")
    assert people.status_code == 200 and people.headers["cache-control"] == "no-store"
    for person in people.json():
        check_schema(person, "contribution-contributor.schema.json")
    assert {(p["displayName"], p["disabled"], p["pending"]) for p in people.json()} == {("Alice", False, 1), ("Bob", True, 1), (None, False, 1)}
    assert "example.invalid" not in page.text and "example.invalid" not in people.text


def test_list_filters_and_validates(monkeypatch, world):
    repo, images, service_images, svc = world
    for i in range(3):
        repo.add(at=NOW + timedelta(minutes=i))
    client = make_client(monkeypatch, world)
    first = client.get("/api/admin/contributions", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["nextCursor"]
    rest = client.get("/api/admin/contributions", params={"limit": 2, "cursor": first["nextCursor"]}).json()
    assert len(rest["items"]) == 1 and rest["nextCursor"] is None
    assert client.get("/api/admin/contributions", params={"kind": "flag"}).json()["items"] == []
    for query in ({"limit": 0}, {"limit": 101}, {"kind": "bogus"}, {"state": "bogus"}, {"user": "not-a-uuid"}):
        assert client.get("/api/admin/contributions", params=query).status_code == 422, query
    bad = client.get("/api/admin/contributions", params={"cursor": "###"})
    assert bad.status_code == 422 and bad.json() == {"detail": "bad_cursor"}


def test_decide_answers_the_item_and_maps_every_refusal_to_a_fixed_code(monkeypatch, world):
    repo, images, service_images, svc = world
    row = repo.add()
    flagged = repo.add("flag", {"reason": "offensive"}, image_id=images.add(flagged=True))
    client = make_client(monkeypatch, world)
    post = lambda rid, **body: client.post(f"/api/admin/contributions/{rid}/decide", json=body)
    ok = post(row.id, decision="accepted", finalText="edited")
    assert ok.status_code == 200 and ok.headers["cache-control"] == "no-store", ok.text
    check_schema(ok.json(), "contribution-review-item.schema.json")
    assert ok.json()["decision"]["result"] == "accepted" and ok.json()["currentNote"] == "edited"
    assert post(flagged.id, decision="accepted").json()["alreadyFlagged"] is True
    again = post(row.id, decision="accepted")
    assert (again.status_code, again.json()) == (409, {"detail": "already_decided"})
    assert again.headers["cache-control"] == "no-store"
    missing = post(uuid.uuid4(), decision="rejected")
    assert (missing.status_code, missing.json()) == (404, {"detail": "not_found"})
    other = repo.add()
    for body, status, code in (({"decision": "accepted", "finalText": " "}, 422, "bad_final_text"),
                               ({"decision": "accepted", "finalText": "x" * 1001}, 422, "too_long"),
                               ({"decision": "accepted", "duplicateOf": str(uuid.uuid4())}, 422, "bad_duplicate"),
                               ({"decision": "rejected", "comment": "c" * 301}, 422, "bad_comment")):
        refused = post(other.id, **body)
        assert (refused.status_code, refused.json()) == (status, {"detail": code}), body
    images.status.pop(str(other.image_id))
    gone = post(other.id, decision="accepted")
    assert (gone.status_code, gone.json()) == (409, {"detail": "image_gone"})
    withdrawn = repo.add(status="withdrawn")
    assert post(withdrawn.id, decision="rejected").json() == {"detail": "not_pending"}
    assert client.post(f"/api/admin/contributions/{other.id}/decide", json={"decision": "maybe"}).status_code == 422
    assert client.post("/api/admin/contributions/not-a-uuid/decide", json={"decision": "rejected"}).status_code == 422
    assert client.post(f"/api/admin/contributions/{other.id}/decide", json={"decision": "rejected", "extra": 1}).status_code == 422


def test_an_upload_item_has_no_image_and_matches_the_schema(monkeypatch, world):
    repo, images, service_images, svc = world
    user = repo.user("Uploader")
    first = repo.add("upload", user_id=user, at=NOW - timedelta(minutes=2))
    second = repo.add("upload", {**UPLOAD, "sha256": "cd" * 32}, user_id=user, at=NOW - timedelta(minutes=1))
    repo.add()
    client = make_client(monkeypatch, world)
    decided = client.post(f"/api/admin/contributions/{first.id}/decide", json={"decision": "accepted"})
    assert decided.status_code == 200, decided.text
    check_schema(decided.json(), "contribution-review-item.schema.json")
    assert (decided.json()["kind"], decided.json()["imageId"], decided.json()["imageUrl"]) == ("upload", None, None)
    assert decided.json()["decision"]["result"] == "accepted" and decided.json()["payload"] == UPLOAD
    page = client.get("/api/admin/contributions", params={"kind": "upload", "state": "all"})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    items = page.json()["items"]
    assert [i["id"] for i in items] == [str(second.id), str(first.id)]
    for item in items:
        check_schema(item, "contribution-review-item.schema.json")
        assert (item["imageId"], item["imageUrl"], item["earlierDecision"], item["imageStatus"]) == (None, None, None, None)
    people = {p["displayName"]: p["pending"] for p in client.get("/api/admin/contributions/contributors").json()}
    assert people["Uploader"] == 1
    for body, code in (({"decision": "accepted", "finalText": "x"}, "bad_final_text"),
                       ({"decision": "accepted", "duplicateOf": str(uuid.uuid4())}, "bad_duplicate")):
        refused = client.post(f"/api/admin/contributions/{second.id}/decide", json=body)
        assert (refused.status_code, refused.json()) == (422, {"detail": code})


def test_the_review_item_schema_allows_uploads():
    schema = json.loads((SCHEMAS / "contribution-review-item.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["kind"]["enum"] == ["note", "flag", "upload"]
    assert "null" in schema["properties"]["imageId"]["type"] and "null" in schema["properties"]["imageUrl"]["type"]


def test_apply_failed_is_a_fixed_409(monkeypatch, world):
    repo, images, service_images, svc = world
    failing = (repo, images, service_images, ContributionReviewService(repo, FakeImageService(images, fail=True), images))
    row = repo.add()
    client = make_client(monkeypatch, failing)
    refused = client.post(f"/api/admin/contributions/{row.id}/decide", json={"decision": "accepted"})
    assert (refused.status_code, refused.json()) == (409, {"detail": "apply_failed"})


def test_a_422_never_echoes_the_text(monkeypatch, world):
    repo, images, service_images, svc = world
    row = repo.add()
    client = make_client(monkeypatch, world)
    r = client.post(f"/api/admin/contributions/{row.id}/decide",
                    json={"decision": "zq-bogus-decision", "finalText": "zq-secret-text", "comment": "zq-secret-comment"})
    assert r.status_code == 422 and "zq-" not in r.text and r.headers["cache-control"] == "no-store"
    r = client.post(f"/api/admin/contributions/{row.id}/decide", json={"decision": "accepted", "finalText": ["zq-list-text"]})
    assert r.status_code == 422 and "zq-" not in r.text


def test_no_text_name_or_id_in_the_logs(monkeypatch, world, caplog):
    repo, images, service_images, svc = world
    caplog.set_level(logging.DEBUG)
    secret_user = repo.user("zq-Private-Name")
    note = repo.add(payload={"text": "zq-private-note"}, user_id=secret_user)
    flag = repo.add("flag", {"reason": "other", "comment": "zq-private-flag-comment"}, user_id=secret_user)
    upload = repo.add("upload", {**UPLOAD, "fileName": "zq-private-file.jpg"}, user_id=secret_user)
    client = make_client(monkeypatch, world)
    client.post(f"/api/admin/contributions/{upload.id}/decide", json={"decision": "accepted", "comment": "zq-private-c3"})
    client.get("/api/admin/contributions")
    client.get("/api/admin/contributions/contributors")
    client.post(f"/api/admin/contributions/{note.id}/decide", json={"decision": "accepted", "finalText": "zq-private-final", "comment": "zq-private-c"})
    client.post(f"/api/admin/contributions/{flag.id}/decide", json={"decision": "rejected", "comment": "zq-private-c2" + "\x00"})
    client.post(f"/api/admin/contributions/{flag.id}/decide", json={"decision": "nope", "finalText": "zq-private-422"})
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    for secret in ("zq-", str(note.id), str(flag.id), str(upload.id), UPLOAD["sha256"], str(secret_user), str(note.image_id)):
        assert secret not in logs, secret


def test_the_review_row_dataclass_is_frozen():
    row = FakeRepo(FakeImages())
    view = row._view(row.add())
    assert replace(view, status="withdrawn").status == "withdrawn"
    with pytest.raises(Exception):
        view.status = "x"
