"""The owner's review of pulled contributions on dev (auth epic A5): the queue, the contributor list and the decide step.

Accepting a note writes it through ImageService.set_description_note (the same path as an owner edit); accepting a flag runs
ImageService.mark_flagged with the A4 reason mapping, which records the popularity edge for a duplicate. An upload (auth A6) is only
recorded: its file reaches the ingestion inbox with a pull whatever the decision says, so the decision row is the whole effect and
decide never looks for the file or an image. The decision row is inserted
FIRST (ON CONFLICT DO NOTHING) and only then is the effect applied, both inside one savepoint, so of two tabs deciding the same row one
wins and the other gets `already_decided` without writing anything. Runs in the request's transaction; never commits.

Pulled payloads and names are untrusted data from prod: payloads are shape-checked per kind before use; nothing here logs, and every
refusal is a fixed code (an ImageService HTTPException becomes `apply_failed`, its free-text detail dropped).
Design: docs/superpowers/plans/2026-12-06-a5-review-on-dev-and-sync.md (Revalidation D4, D5, D7, D11-D14, D16) and, for uploads,
docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md (Revalidation D17, D18).
"""
import base64
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException

from Backend.app.contributions.constants import (
    COMMENT_MAX_CHARS, FLAG_REASON_TO_MARK_REASON, FLAG_REASONS, UPLOAD_FILE_NAME_MAX_CHARS, payload_sha256,
)
from Backend.app.contributions.text import TextRefused, clean_text
from Backend.app.repositories.contribution_review_repository import (
    REVIEW_KINDS, STATES, ContributionReviewRepository, ContributorRow, ReviewRow,
)
from Backend.app.services.inbox_upload_service import DROPPED_CATEGORIES
from Backend.app.services.upload_validation import MAX_FILE_SIZE

MAX_PAGE = 100
DEFAULT_PAGE = 50
DECISIONS = ("accepted", "rejected")
FLAG_KEYS = frozenset({"reason", "comment", "duplicateOf"})
UPLOAD_KEYS = frozenset({"fileName", "sha256", "size"})
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SIZE = re.compile(r"[0-9]{1,8}")          # ASCII digits only (str.isdigit would take other scripts' digits); 8 covers 20971520


class ContributionReviewError(Exception):
    """`code` is one of not_found, not_pending, already_decided, image_gone, bad_payload, duplicate_gone, apply_failed (404/409) or
    bad_final_text, too_long, bad_duplicate, bad_comment, bad_cursor (422). Fixed, no text."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ReviewEntry:
    row: ReviewRow
    payload: dict | None           # the checked payload, None when unreadable
    payload_problem: str | None    # None, too_large, invalid or hash_mismatch


@dataclass(frozen=True)
class ReviewPage:
    items: list[ReviewEntry]
    next_cursor: str | None


@dataclass(frozen=True)
class DecideResult:
    item: ReviewEntry
    already_flagged: bool          # an accepted flag found the image already flagged and left it as it was


def _is_text(value, max_chars: int | None) -> bool:
    try:
        return clean_text(value, required=True, max_chars=max_chars) is not None
    except TextRefused:
        return False


def _is_upload_name(name) -> bool:
    """What prod's upload_file_name can write: 1..120 characters counted on the stored value as it is (prod cuts the final name, nothing
    is trimmed here), not starting with a space or a dot and not ending with a space (sanitize_filename strips ". " around the stem and
    appends the extension), and no character of the categories sanitize_filename drops (control, newline and tab included, format such
    as U+202E, surrogate, private use, line and paragraph separators). Other Unicode spaces (U+3000) may survive on prod, so they pass."""
    return (isinstance(name, str) and 1 <= len(name) <= UPLOAD_FILE_NAME_MAX_CHARS
            and name[0] not in " ." and name[-1] != " "
            and not any(unicodedata.category(ch) in DROPPED_CATEGORIES for ch in name))


def _is_upload(payload: dict) -> bool:
    """The A6 upload payload: fileName (see _is_upload_name), sha256 (64 lowercase hex), size (bytes, ASCII digits, 1..20 MiB). All
    strings, as the prod route writes them (A6 D2)."""
    name, digest, size = payload.get("fileName"), payload.get("sha256"), payload.get("size")
    return (set(payload) == UPLOAD_KEYS and _is_upload_name(name)
            and isinstance(digest, str) and _SHA256.fullmatch(digest) is not None
            and isinstance(size, str) and _SIZE.fullmatch(size) is not None and 1 <= int(size) <= MAX_FILE_SIZE)


def check_payload(kind: str, payload, image_id: uuid.UUID | None) -> str | None:
    """None when `payload` has exactly the shape the prod service writes for `kind`, else "invalid" (D5)."""
    if not isinstance(payload, dict):
        return "invalid"
    if kind == "note":
        return None if set(payload) == {"text"} and _is_text(payload["text"], None) else "invalid"
    if kind == "upload":
        return None if _is_upload(payload) else "invalid"
    if kind != "flag" or not set(payload) <= FLAG_KEYS or payload.get("reason") not in FLAG_REASONS:
        return "invalid"
    if "comment" in payload and not _is_text(payload["comment"], COMMENT_MAX_CHARS):
        return "invalid"
    if ("duplicateOf" in payload) != (payload["reason"] == "duplicate"):
        return "invalid"
    if "duplicateOf" in payload:
        try:
            keeper = uuid.UUID(payload["duplicateOf"]) if isinstance(payload["duplicateOf"], str) else None
        except ValueError:
            keeper = None
        if keeper is None or keeper == image_id:
            return "invalid"
    return None


def _entry(row: ReviewRow) -> ReviewEntry:
    if row.payload_too_large:
        return ReviewEntry(row, None, "too_large")
    if not row.payload_flat:   # not an object of strings: the repository never let the driver decode it
        return ReviewEntry(row, None, "invalid")
    if check_payload(row.kind, row.payload, row.image_id) is not None:
        return ReviewEntry(row, None, "invalid")
    if payload_sha256(row.payload) != row.payload_sha256:   # an inconsistent pulled row: shown, but it can only be rejected (D4)
        return ReviewEntry(row, row.payload, "hash_mismatch")
    return ReviewEntry(row, row.payload, None)


def _clean(raw, max_chars: int | None, refused_code: str, too_long_code: str, required: bool) -> str | None:
    try:
        return clean_text(raw, required=required, max_chars=max_chars)
    except TextRefused as refused:
        raise ContributionReviewError(too_long_code if refused.code == "too_long" else refused_code) from None


def _encode_cursor(row: ReviewRow) -> str:
    return base64.urlsafe_b64encode(f"{row.rank}|{row.created_at.isoformat()}|{row.id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[int, datetime, uuid.UUID]:
    try:
        rank, stamp, ident = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None or rank not in ("0", "1"):
            raise ValueError
        return int(rank), at, uuid.UUID(ident)
    except Exception:
        raise ContributionReviewError("bad_cursor") from None


class ContributionReviewService:
    def __init__(self, repo: ContributionReviewRepository, image_service, images_repo):
        self.repo = repo
        self.image_service = image_service
        self.images_repo = images_repo

    async def queue(self, kind: str | None, user_id: uuid.UUID | None, state: str, cursor: str | None,
                    limit: int = DEFAULT_PAGE) -> ReviewPage:
        if kind is not None and kind not in REVIEW_KINDS:
            raise ValueError("kind")
        if state not in STATES:
            raise ValueError("state")
        after = _decode_cursor(cursor) if cursor else None
        limit = max(1, min(int(limit), MAX_PAGE))
        rows = await self.repo.queue(kind, user_id, state, after, limit + 1)
        items = rows[:limit]
        return ReviewPage([_entry(r) for r in items], _encode_cursor(items[-1]) if len(rows) > limit else None)

    async def contributors(self) -> list[ContributorRow]:
        return await self.repo.contributors()

    async def decide(self, contribution_id: uuid.UUID, decision: str, comment: str | None, final_text: str | None,
                     duplicate_of: uuid.UUID | None, now: datetime) -> DecideResult:
        """`final_text` (accepted notes) and `duplicate_of` (accepted duplicate flags) are ignored on a reject."""
        if decision not in DECISIONS:
            raise ValueError("decision")
        row = await self.repo.get(contribution_id)
        if row is None:
            raise ContributionReviewError("not_found")
        if await self.repo.has_decision(contribution_id):
            raise ContributionReviewError("already_decided")
        if row.status != "pending":   # withdrawn or superseded before the pull (Review Focus 1)
            raise ContributionReviewError("not_pending")
        comment = _clean(comment, COMMENT_MAX_CHARS, "bad_comment", "bad_comment", required=False) if comment is not None else None
        apply = None
        already_flagged = False
        if decision == "accepted":
            entry = _entry(row)
            if entry.payload_problem is not None:
                raise ContributionReviewError("bad_payload")
            apply, already_flagged = await self._prepare_accept(row, entry.payload, final_text, duplicate_of)
        async with self.repo.savepoint():
            if not await self.repo.insert_decision(contribution_id, decision, row.payload_sha256, comment, now):
                raise ContributionReviewError("already_decided")   # another tab decided it between our check and our insert
            if apply is not None:
                try:
                    await apply()
                except HTTPException:
                    raise ContributionReviewError("apply_failed") from None
        return DecideResult(_entry(await self.repo.get(contribution_id)), already_flagged)

    async def _prepare_accept(self, row: ReviewRow, payload: dict, final_text, duplicate_of):
        """Validate an accept and return (the effect to run after the decision insert, or None; already_flagged)."""
        if row.kind == "upload":   # the decision row is the whole effect (A6 D18): no image, no file lookup
            if final_text is not None:
                raise ContributionReviewError("bad_final_text")
            if duplicate_of is not None:
                raise ContributionReviewError("bad_duplicate")
            return None, False
        image = str(row.image_id)
        if row.kind == "note":
            if duplicate_of is not None:
                raise ContributionReviewError("bad_duplicate")
            text = _clean(final_text if final_text is not None else payload["text"], None, "bad_final_text", "too_long", required=True)
            # a flagged or inactive image never reaches prod: "Accepted" would promise a note that never ships (D14)
            if await self.images_repo.get_status(image) != "active" or await self.images_repo.get_is_flagged(image):
                raise ContributionReviewError("image_gone")
            return (lambda: self.image_service.set_description_note(image, text)), False
        if final_text is not None:
            raise ContributionReviewError("bad_final_text")
        reason = payload["reason"]
        if duplicate_of is not None and (reason != "duplicate" or duplicate_of == row.image_id):
            raise ContributionReviewError("bad_duplicate")
        if await self.images_repo.get_status(image) is None:
            raise ContributionReviewError("image_gone")
        if await self.images_repo.get_is_flagged(image):
            return None, True   # idempotent: the existing flag and its reason stay (a comics_source flag would refuse a change)
        keeper = duplicate_of if duplicate_of is not None else (uuid.UUID(payload["duplicateOf"]) if reason == "duplicate" else None)
        if keeper is not None and await self.images_repo.get_status(str(keeper)) is None:
            raise ContributionReviewError("duplicate_gone")
        mark = FLAG_REASON_TO_MARK_REASON[reason]
        return (lambda: self.image_service.mark_flagged(image, mark, str(keeper) if keeper is not None else None)), False


def review_service_for(session) -> ContributionReviewService:
    """The service on one session: the review repository, and ImageService with its usual three repositories."""
    from Backend.app.repositories.duplicate_decisions_repository import DuplicateDecisionsRepository
    from Backend.app.repositories.image_repository import ImageRepository
    from Backend.app.services.image_service import ImageService
    from repository.ocr_lemmas import OCRLemmasRepository

    images = ImageRepository(session)
    return ContributionReviewService(ContributionReviewRepository(session),
                                     ImageService(images, DuplicateDecisionsRepository(session), OCRLemmasRepository(session)), images)
