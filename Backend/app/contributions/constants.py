"""Vocabulary and limits of contributions (auth epic A4). Pure: no database, no I/O beyond reading tracked settings."""
import hashlib
import json

from config.settings import settings

KINDS = ("note", "flag", "upload")
STATUSES = ("pending", "withdrawn", "superseded")
FLAG_REASONS = ("duplicate", "not_a_meme", "offensive", "broken_image", "other")

# A5 handoff: the reason `mark_flagged` receives when the owner accepts a flag suggestion. A `duplicate` suggestion carries
# `duplicateOf` and is accepted as `duplicate_review` (the only reason that takes `duplicateOf`); the others keep their name.
FLAG_REASON_TO_MARK_REASON = {
    "duplicate": "duplicate_review",
    "not_a_meme": "not_a_meme",
    "offensive": "offensive",
    "broken_image": "broken_image",
    "other": "other",
}


COMMENT_MAX_CHARS = 300   # fixed (not a setting): longest flag comment, after trimming


def daily_cap() -> int:
    """Contributions (notes and flags together) one user may create per UTC day."""
    return int(settings.get("contributions.daily_cap", 200))


def upload_daily_cap() -> int:
    """Uploaded files (contributions of kind `upload`) one user may store per UTC day (auth A6; separate from `daily_cap`)."""
    return int(settings.get("contributions.upload_daily_cap", 200))


def upload_max_files() -> int:
    """Most files one POST /api/contributions/uploads may carry; more is refused whole (422 too_many_files)."""
    return int(settings.get("contributions.upload_max_files", 50))


def upload_max_body_bytes() -> int:
    """contributions.upload_max_body_mb as bytes: the request body bound of POST /api/contributions/uploads (0 = no bound)."""
    return int(float(settings.get("contributions.upload_max_body_mb", 0)) * 1024 * 1024)


def upload_inbox_caps() -> tuple[int, int]:
    """(contributions.upload_inbox_max_files, contributions.upload_inbox_max_total_mb in bytes) of the prod contributions inbox;
    0 = no cap. A request that would pass either answers 507 inbox_full."""
    return (int(settings.get("contributions.upload_inbox_max_files", 0)),
            int(float(settings.get("contributions.upload_inbox_max_total_mb", 0)) * 1024 * 1024))


def upload_lock_timeout_ms() -> int:
    """contributions.upload_lock_timeout_seconds in milliseconds (at least 1): how long one upload request waits for the advisory
    locks of another before it answers 503 duplicate_check_unavailable."""
    return max(1, int(float(settings.get("contributions.upload_lock_timeout_seconds", 30)) * 1000))


UPLOAD_FILE_NAME_MAX_CHARS = 120   # fixed: the original file name kept in an upload payload (`fileName`), extension included


def note_max_chars() -> int:
    """Longest note text a contribution may carry, after trimming."""
    return int(settings.get("contributions.note_max_chars", 1000))


def payload_sha256(payload: dict) -> str:
    """sha256 hex of the canonical JSON of a contribution payload.

    Definition (A5's decision hash check depends on this exact form, do not change it):
    `json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`.
    Note payload `{"text": <trimmed>}`; flag payload `{"reason", "comment", "duplicateOf"}` with absent keys omitted (no nulls);
    upload payload `{"fileName", "sha256", "size"}` (auth A6: size is the byte count as a decimal string).
    Payload values are strings only, so recomputing from the stored jsonb gives the same hash.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
