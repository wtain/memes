"""The web upload page tells a too-large file apart by the start of its `failed[].reason` (TOO_LARGE_REASON_PREFIX in
Frontend/memes-frontend/src/upload/messages.ts). This ties that prefix to the reason `check_files` really produces, so a wording
change on either side fails here (A6 final review)."""
import asyncio
import io
import re
from pathlib import Path

from fastapi import UploadFile
from starlette.datastructures import Headers

from Backend.app.services import upload_validation

MESSAGES_TS = Path(__file__).resolve().parents[2] / "Frontend" / "memes-frontend" / "src" / "upload" / "messages.ts"


def _web_prefix() -> str:
    match = re.search(r'export const TOO_LARGE_REASON_PREFIX = "([^"]+)"', MESSAGES_TS.read_text(encoding="utf-8"))
    assert match, "TOO_LARGE_REASON_PREFIX not found in messages.ts"
    return match.group(1)


def _upload(data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename="big.png", headers=Headers({"content-type": "image/png"}))


def test_the_web_too_large_prefix_matches_the_reason_of_check_files():
    _, _, failed = asyncio.run(upload_validation.check_files([_upload(b"\x89PNG\r\n\x1a\n" + b"0" * 64)], max_file_size=16))
    assert len(failed) == 1
    assert failed[0].reason.startswith(_web_prefix())


def test_no_other_reason_starts_with_the_prefix():
    """A file of a wrong type must not be shown as too large."""
    bad = UploadFile(file=io.BytesIO(b"x"), filename="a.txt", headers=Headers({"content-type": "text/plain"}))
    _, _, failed = asyncio.run(upload_validation.check_files([bad]))
    assert not failed[0].reason.startswith(_web_prefix())
