"""Contributions (auth A4): a contributor's note replacement or flag suggestion, withdrawal and listing; the upload rows of auth A6
(`upload_allowance`, `record_upload`; the files themselves: contribution_upload_service.py).

Runs in the request's transaction (the repository never commits). Payloads are immutable: a new submission supersedes the pending one.
Privacy: note text and comments are stored and returned, never logged and never a metric label; errors carry a fixed code only.
Design: docs/superpowers/specs/2026-12-03-auth-and-roles/.
"""
import base64
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Generic, TypeVar

from Backend.app import observability
from Backend.app.auth.roles import Caller
from Backend.app.contributions import constants
from Backend.app.contributions.constants import COMMENT_MAX_CHARS, FLAG_REASONS, KINDS, daily_cap, payload_sha256
from Backend.app.contributions.text import TextRefused, clean_text
from Backend.app.repositories.contribution_repository import ContributionRepository, SubmitConflict

T = TypeVar("T")
MAX_PAGE = 100
DEFAULT_PAGE = 50


class ContributionError(Exception):
    """`code` is one of not_found, no_change, bad_reason, bad_duplicate, daily_cap, not_pending, bad_text, too_long (note over
    note_max_chars or flag comment over COMMENT_MAX_CHARS), comment_required (reason `other` without a comment), bad_cursor,
    conflict (fixed, no text). `not_pending` also answers a withdraw of a row the owner already decided; `not_withdrawable` a withdraw
    of an upload (auth A6). The upload route's request-level codes: too_many_files, inbox_unavailable, duplicate_check_unavailable,
    inbox_full, inbox_write_failed (contribution_upload_service.UploadRefused)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Page(Generic[T]):
    items: list[T]
    next_cursor: str | None


@dataclass(frozen=True)
class ContributionContext:
    note: str | None
    pending_note: object | None
    pending_flag: object | None
    pending_note_decision: object | None = None   # the owner's decision on that row, if it was decided before the withdraw could happen
    pending_flag_decision: object | None = None


def _record(kind: str, outcome: str) -> None:
    if observability.enabled():   # the metrics module is not imported at all while metrics are off
        from Backend.app.observability.metrics import record_contribution
        record_contribution(kind, outcome)


def _clean_text(raw, required: bool, max_chars: int | None = None) -> str | None:
    """Backend/app/contributions/text.py's clean_text, its refusal as a ContributionError with the same code."""
    try:
        return clean_text(raw, required, max_chars)
    except TextRefused as refused:
        raise ContributionError(refused.code) from None


def _encode_cursor(row) -> str:
    return base64.urlsafe_b64encode(f"{row.created_at.isoformat()}|{row.id}".encode()).decode()


def _decode_cursor(cursor: str):
    try:
        stamp, _, ident = base64.urlsafe_b64decode(cursor.encode()).decode().partition("|")
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None:
            raise ValueError
        return at, uuid.UUID(ident)
    except Exception:
        raise ContributionError("bad_cursor") from None


class ContributionService:
    def __init__(self, repo: ContributionRepository, images_repo):
        self.repo = repo
        self.images_repo = images_repo

    @staticmethod
    def _user(caller: Caller) -> uuid.UUID:
        if caller.user_id is None:
            raise ValueError("contributions need a signed-in user")
        return caller.user_id

    async def _require_active_image(self, image_id: uuid.UUID) -> None:
        if await self.images_repo.get_status(str(image_id)) != "active":
            raise ContributionError("not_found")

    @staticmethod
    def _day_start(now: datetime) -> datetime:
        return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)

    async def _check_cap(self, user_id: uuid.UUID, now: datetime) -> None:
        """contributions.daily_cap counts notes and flags only; uploads have their own cap (auth A6, D9)."""
        if await self.repo.count_since(user_id, self._day_start(now), kinds=("note", "flag")) >= daily_cap():
            raise ContributionError("daily_cap")

    async def upload_allowance(self, caller: Caller, now: datetime) -> int:
        """How many more files the caller may store today (contributions.upload_daily_cap minus today's upload rows, at least 0)."""
        used = await self.repo.count_since(self._user(caller), self._day_start(now), kinds=("upload",))
        return max(0, constants.upload_daily_cap() - used)

    async def record_upload(self, caller: Caller, now: datetime, payload: dict, row_id: uuid.UUID | None = None):
        """One pending row of kind `upload` for a file the caller stored (a plain insert, never through `_store`: an upload never
        supersedes another, D3). The allowance is checked once per request, before any write (`upload_allowance`)."""
        row = await self.repo.insert_upload(self._user(caller), payload, payload_sha256(payload), now, row_id)
        _record("upload", "created")
        return row

    async def _store(self, caller: Caller, now: datetime, image_id: uuid.UUID, kind: str, payload: dict):
        user_id = self._user(caller)
        sha = payload_sha256(payload)
        pending = await self.repo.get_pending(user_id, image_id, kind)
        # A row the owner already decided stays "pending" on prod; an identical new suggestion is a fresh one for review, not "no change".
        if pending is not None and pending.payload_sha256 == sha and await self.repo.decision_for(pending) is None:
            raise ContributionError("no_change")
        await self._check_cap(user_id, now)
        try:
            row, superseded = await self.repo.submit(user_id, image_id, kind, payload, sha, now)
        except SubmitConflict:
            raise ContributionError("conflict") from None
        _record(kind, "superseded" if superseded else "created")
        return row

    async def submit_note(self, caller: Caller, now: datetime, image_id: uuid.UUID, text: str):
        try:
            self._user(caller)
            text = _clean_text(text, required=True)
            await self._require_active_image(image_id)
            current = await self.images_repo.get_description_note(str(image_id))
            if current is not None and current.replace("\r\n", "\n").replace("\r", "\n").strip() == text:
                raise ContributionError("no_change")
            return await self._store(caller, now, image_id, "note", {"text": text})
        except ContributionError:
            _record("note", "refused")
            raise

    async def submit_flag(self, caller: Caller, now: datetime, image_id: uuid.UUID, reason: str, comment: str | None,
                          duplicate_of: uuid.UUID | None):
        try:
            self._user(caller)
            if not isinstance(reason, str) or reason not in FLAG_REASONS:
                raise ContributionError("bad_reason")
            if (duplicate_of is not None and (reason != "duplicate" or duplicate_of == image_id)) or (
                    reason == "duplicate" and duplicate_of is None):
                raise ContributionError("bad_duplicate")
            comment = _clean_text(comment, required=False, max_chars=COMMENT_MAX_CHARS) if comment is not None else None
            if reason == "other" and comment is None:
                raise ContributionError("comment_required")
            await self._require_active_image(image_id)
            if duplicate_of is not None:
                try:
                    await self._require_active_image(duplicate_of)
                except ContributionError:
                    raise ContributionError("bad_duplicate") from None
            payload = {"reason": reason}
            if comment is not None:
                payload["comment"] = comment
            if duplicate_of is not None:
                payload["duplicateOf"] = str(duplicate_of)
            return await self._store(caller, now, image_id, "flag", payload)
        except ContributionError:
            _record("flag", "refused")
            raise

    async def withdraw(self, caller: Caller, now: datetime, contribution_id: uuid.UUID):
        user_id = self._user(caller)
        row = await self.repo.get_for_update(contribution_id)
        kind = row.kind if row is not None and row.kind in KINDS else "other"
        try:
            if row is None or row.user_id != user_id:   # another person's row looks the same as a missing one
                raise ContributionError("not_found")
            if row.kind == "upload":   # the file is in the prod inbox and the pull takes it whatever the row says (auth A6, D4)
                raise ContributionError("not_withdrawable")
            if row.status != "pending":
                raise ContributionError("not_pending")
            if await self.repo.decision_for(row) is not None:   # decided on dev, the promote has not changed the status: the decision wins
                raise ContributionError("not_pending")
        except ContributionError:
            _record(kind, "refused")
            raise
        await self.repo.withdraw(row, now)
        _record(kind, "withdrawn")
        return row

    async def list_mine(self, caller: Caller, now: datetime, kind: str | None, cursor: str | None,
                        limit: int = DEFAULT_PAGE) -> Page:
        """Items are (row, decision or None) pairs; the cursor is built from the row."""
        user_id = self._user(caller)
        if kind is not None and kind not in KINDS:
            raise ContributionError("not_found")
        after = _decode_cursor(cursor) if cursor else None
        limit = max(1, min(int(limit), MAX_PAGE))
        rows = await self.repo.list_mine(user_id, kind, after, limit + 1)
        items = rows[:limit]
        return Page(items, _encode_cursor(items[-1][0]) if len(rows) > limit else None)

    async def context(self, caller: Caller, now: datetime, image_id: uuid.UUID) -> ContributionContext:
        user_id = self._user(caller)
        await self._require_active_image(image_id)
        note = await self.repo.get_pending(user_id, image_id, "note")
        flag = await self.repo.get_pending(user_id, image_id, "flag")
        return ContributionContext(
            note=await self.images_repo.get_description_note(str(image_id)), pending_note=note, pending_flag=flag,
            pending_note_decision=await self.repo.decision_for(note) if note is not None else None,
            pending_flag_decision=await self.repo.decision_for(flag) if flag is not None else None)
