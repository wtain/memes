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


def note_max_chars() -> int:
    """Longest note text a contribution may carry, after trimming."""
    return int(settings.get("contributions.note_max_chars", 1000))


def payload_sha256(payload: dict) -> str:
    """sha256 hex of the canonical JSON of a contribution payload.

    Definition (A5's decision hash check depends on this exact form, do not change it):
    `json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`.
    Note payload `{"text": <trimmed>}`; flag payload `{"reason", "comment", "duplicateOf"}` with absent keys omitted (no nulls).
    Payload values are strings only, so recomputing from the stored jsonb gives the same hash.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
