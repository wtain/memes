"""Contributor uploads on prod (auth A6): validated files go to the prod contributions inbox (CONTRIBUTIONS_INBOX_PATH, outside
BASE_PATH) as `<contribution id>.<ext>`, with one pending `contributions` row of kind `upload` per stored file, in the request's
transaction. The owner's pull moves the files into dev's ingestion inbox (sync/pull); the rows are reviewed on dev (A5).

Duplicates across the two gunicorn workers (plan D5): the request first takes transaction-scoped advisory locks (the uploader, then one
per content digest in sorted order, ContributionRepository.lock_upload_digests), then a file is a duplicate when its sha256 is in prod
`images` (any status), in any upload contribution (any user, any status: the pull may have taken the file already) or in the inbox (a
content scan), or earlier in the same request. The locks are released at commit, so a second worker with the same picture waits and
then sees the first one's row. The waits are bounded (SET LOCAL lock_timeout, contributions.upload_lock_timeout_seconds); a wait past
it answers 503 duplicate_check_unavailable.

Refusals are fixed codes (ContributionError): daily_cap (429; the would-be-stored files exceed today's allowance, checked before any
write), inbox_unavailable (503), duplicate_check_unavailable (503), inbox_full (507: the volume's free-space floor or the inbox caps),
inbox_write_failed (500). A failed write, or any other exception or a cancellation while the files are published or the rows
recorded, removes the files this request published (BaseException, so a cancelled request cleans up too; a publish still running in
its worker thread when the request is cancelled can finish after the cleanup and leave an orphan file, see below).
The commit is NOT made here: `get_async_db` commits in its dependency teardown, after this service returned and the route built its
answer. A commit that fails there can leave an accepted answer with no row and an orphan file in the inbox; that is benign (plan D5):
the pull takes every inbox file like any other (it never requires a row for a file), and the owner reviews the picture on dev.
Privacy: no file name, digest, contribution id or path of an upload in a log line or a metric label.
Plan: docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md (Revalidation D1-D10, D21).
"""
import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone  # noqa: F401 (tests build timestamps through this module)
from pathlib import Path

from Backend.app.auth.roles import Caller
from Backend.app.contributions import constants
from Backend.app.services import inbox_upload_service as inbox_io
from Backend.app.services.contribution_service import ContributionError, ContributionService, _record
from Backend.app.services.inbox_upload_service import (
    ACCEPTED, DUPLICATE, InboxOutOfSpaceError, InboxUnavailableError, InboxWriteError, UploadCandidate, sanitize_filename)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StoredUpload:
    candidate: UploadCandidate
    status: str                          # ACCEPTED | DUPLICATE
    saved_as: str                        # `<contribution id>.<ext>` for ACCEPTED, the sanitised original name for DUPLICATE
    contribution_id: uuid.UUID | None    # ACCEPTED only


def upload_file_name(original: str | None, ext: str) -> str:
    """The `fileName` of an upload payload: the sanitised original name, cut to UPLOAD_FILE_NAME_MAX_CHARS keeping the extension.
    Kept only in the payload, never used as a path."""
    name = sanitize_filename(original, ext)
    limit = constants.UPLOAD_FILE_NAME_MAX_CHARS
    if len(name) > limit:
        name = name[: limit - len(ext)].rstrip(". ") + ext
    return name


def upload_payload(candidate: UploadCandidate, digest: str) -> dict:
    """A flat object of strings (D2): A5's review gate and the generated `dict[str, str]` payload type accept nothing else."""
    return {"fileName": upload_file_name(candidate.original_filename, candidate.ext), "sha256": digest, "size": str(len(candidate.data))}


def count_upload_refusal(count: int = 1) -> None:
    for _ in range(count):
        _record("upload", "refused")


def count_upload_body_refusal() -> None:
    """The body-limit middleware refused a POST /api/contributions/uploads (413 too_large)."""
    count_upload_refusal()


def _refuse(code: str) -> ContributionError:
    count_upload_refusal()
    return ContributionError(code)


def _remove(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.error("Could not remove a file of a failed upload request (%s)", type(exc).__name__)


class ContributionUploadService:
    """`repo` needs lock_upload_digests and upload_hashes_present (ContributionRepository); `images_repo` existing_content_hashes."""

    def __init__(self, contributions: ContributionService, repo, images_repo, inbox_resolver=None):
        self.contributions = contributions
        self.repo = repo
        self.images_repo = images_repo
        self._resolver = inbox_resolver   # None: the prod contributions inbox (looked up at call time)

    async def _known_digests(self, user_id: uuid.UUID, digests: list[str]) -> set[str]:
        unique = sorted(set(digests))
        try:
            # the repository orders them (one place, one rule); a wait past the lock timeout raises and is refused below
            await self.repo.lock_upload_digests(user_id, digests, lock_timeout_ms=constants.upload_lock_timeout_ms())
            return set(await self.images_repo.existing_content_hashes(set(unique))) | set(await self.repo.upload_hashes_present(unique))
        except Exception as exc:
            logger.error("Upload duplicate lookup failed (%s)", type(exc).__name__)
            raise _refuse("duplicate_check_unavailable") from None

    def _open_inbox(self, total_bytes: int):
        inbox, staging = inbox_io.prepare_inbox(total_bytes, self._resolver or inbox_io.resolve_contributions_inbox)
        return inbox, staging, inbox_io._InboxIndex(inbox)

    async def store(self, caller: Caller, now: datetime, candidates: list[UploadCandidate]) -> list[StoredUpload]:
        if not candidates:
            return []
        user_id = ContributionService._user(caller)
        digests = await asyncio.to_thread(lambda: [hashlib.sha256(c.data).hexdigest() for c in candidates])
        known = await self._known_digests(user_id, digests)
        try:
            inbox, staging, index = await asyncio.to_thread(self._open_inbox, sum(len(c.data) for c in candidates))
        except InboxOutOfSpaceError:
            raise _refuse("inbox_full") from None
        except InboxUnavailableError:
            raise _refuse("inbox_unavailable") from None
        except OSError as exc:   # the inbox listing failed
            logger.error("Could not list the contributions inbox (%s)", type(exc).__name__)
            raise _refuse("inbox_unavailable") from None

        def classify() -> list[bool]:
            seen: set[str] = set()
            duplicate = []
            for candidate, digest in zip(candidates, digests):
                duplicate.append(digest in known or digest in seen or index.contains(digest, len(candidate.data)))
                seen.add(digest)
            return duplicate

        duplicate = await asyncio.to_thread(classify)
        new = [(c, d) for c, d, dup in zip(candidates, digests, duplicate) if not dup]
        if new:
            if len(new) > await self.contributions.upload_allowance(caller, now):
                raise _refuse("daily_cap")
            max_files, max_bytes = constants.upload_inbox_caps()
            new_bytes = sum(len(c.data) for c, _d in new)
            if (max_files and index.file_count + len(new) > max_files) or (max_bytes and index.total_bytes + new_bytes > max_bytes):
                logger.warning("The contributions inbox is at its cap (%d files, %d bytes)", index.file_count, index.total_bytes)
                raise _refuse("inbox_full")

        ids: dict[int, uuid.UUID] = {}
        published: list[Path] = []
        try:
            for candidate, _digest in new:
                row_id = uuid.uuid4()
                name = f"{row_id}{candidate.ext}"
                published.append(inbox / name)   # before the publish: a cancellation mid-publish still removes it (missing_ok)
                await asyncio.to_thread(inbox_io.publish_new, inbox, staging, candidate.data, name)
                ids[candidate.index] = row_id
        except BaseException as exc:   # cancel-safe, like the record phase below
            await asyncio.shield(asyncio.to_thread(_remove, published))
            if isinstance(exc, InboxWriteError):
                raise _refuse("inbox_write_failed") from None
            raise
        try:
            for candidate, digest in new:
                await self.contributions.record_upload(caller, now, upload_payload(candidate, digest), ids[candidate.index])
        except BaseException:
            await asyncio.shield(asyncio.to_thread(_remove, published))
            raise

        result = []
        for candidate, dup in zip(candidates, duplicate):
            if dup:
                _record("upload", "duplicate")
                result.append(StoredUpload(candidate, DUPLICATE, sanitize_filename(candidate.original_filename, candidate.ext), None))
            else:
                row_id = ids[candidate.index]
                result.append(StoredUpload(candidate, ACCEPTED, f"{row_id}{candidate.ext}", row_id))
        return result
