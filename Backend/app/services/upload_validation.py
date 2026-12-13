"""Per-file validation and the answer shape of the two upload routes: `POST /api/uploads` (dev only, the ingestion inbox) and
`POST /api/contributions/uploads` (auth A6, a contributor on prod, the prod contributions inbox).

Not a router module, so the prod route can use it without importing the dev-only `Backend.app.api.uploads`. A per-file problem here is
permanent for that file (type, extension, size, magic bytes, content): the Android sync marks a `failed[]` entry rejected for good.
"""
import asyncio
from pathlib import Path

from fastapi import UploadFile
from pydantic import BaseModel, Field

from Backend.app.services.inbox_upload_service import UploadCandidate, real_extension, validate_image_content

ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/tiff",
}

_MIME_BY_EXT = {".jpg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
                ".tif": "image/tiff"}

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"
}

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB
MAX_FILES = 50
READ_CHUNK_SIZE = 1024 * 1024  # an upload is read in chunks of this size and never past MAX_FILE_SIZE + 1

# (magic_bytes, byte_offset) pairs covering all types in ALLOWED_MIME_TYPES
_MAGIC_SIGNATURES: list[tuple[bytes, int]] = [
    (b"\xff\xd8\xff", 0),        # JPEG
    (b"\x89PNG\r\n\x1a\n", 0),  # PNG
    (b"GIF87a", 0),               # GIF87
    (b"GIF89a", 0),               # GIF89
    (b"RIFF", 0),                 # WebP (verified below with offset-8 check)
    (b"BM", 0),                   # BMP
    (b"II\x2a\x00", 0),          # TIFF little-endian
    (b"MM\x00\x2a", 0),          # TIFF big-endian
]


def has_valid_image_magic(data: bytes) -> bool:
    for magic, offset in _MAGIC_SIGNATURES:
        if data[offset: offset + len(magic)] == magic:
            if magic == b"RIFF":
                return data[8:12] == b"WEBP"
            return True
    return False


async def read_bounded(file: UploadFile, limit: int, chunk_size: int = READ_CHUNK_SIZE) -> bytes | None:
    """The whole upload, or None as soon as it is known to be longer than `limit` (nothing past limit + 1 is read)."""
    buffer = bytearray()
    while True:
        chunk = await file.read(min(chunk_size, limit + 1 - len(buffer)))
        if not chunk:
            return bytes(buffer)
        buffer += chunk
        if len(buffer) > limit:
            return None


class UploadedFile(BaseModel):
    index: int = Field(description="0-based position of the file in the request's `files` parts.")
    original_filename: str
    saved_as: str
    size_bytes: int
    content_type: str
    status: str = Field(
        description='"accepted": written to the inbox (POST /api/uploads: the ingestion inbox; POST /api/contributions/uploads: '
                    'the prod contributions inbox, with a pending upload contribution). "duplicate": the same content is already in '
                    'the library (any status), in an earlier upload contribution (contributions route) or in the inbox; nothing was '
                    'written. Both mean the file is done.',
    )
    contribution_id: str | None = Field(
        default=None,
        description="POST /api/contributions/uploads only, on accepted files: the id of the contribution row recorded for the file.",
    )


class FailedFile(BaseModel):
    index: int = Field(description="0-based position of the file in the request's `files` parts.")
    original_filename: str
    reason: str


class UploadResponse(BaseModel):
    uploaded: list[UploadedFile]
    failed: list[FailedFile]
    total_accepted: int
    total_failed: int


async def check_files(files: list[UploadFile], *, max_file_size: int | None = None, chunk_size: int | None = None,
                      content_check=None) -> tuple[list[UploadCandidate], list[str], list[FailedFile]]:
    """Validate every part: (candidates, their content types, failed). A failure is permanent for that file and carries a fixed
    reason text (an unsupported type or extension echoes the client's own value, as the dev route always did). The keyword
    arguments let a caller pass its own module-level values at call time (the dev route's tests patch them there); None = this
    module's values, read at call time."""
    max_file_size = MAX_FILE_SIZE if max_file_size is None else max_file_size
    chunk_size = READ_CHUNK_SIZE if chunk_size is None else chunk_size
    content_check = validate_image_content if content_check is None else content_check
    failed: list[FailedFile] = []
    candidates: list[UploadCandidate] = []
    content_types: list[str] = []

    for index, file in enumerate(files):
        original_filename = file.filename or "unknown"
        content_type = file.content_type or ""

        def reject(reason: str) -> None:
            failed.append(FailedFile(index=index, original_filename=original_filename, reason=reason))

        if content_type not in ALLOWED_MIME_TYPES:
            reject(f"Unsupported file type: {content_type}")
            continue

        ext = Path(original_filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            reject(f"Unsupported file extension: {ext}")
            continue

        data = await read_bounded(file, max_file_size, chunk_size)
        if data is None:
            reject(f"File too large: more than {max_file_size} bytes (max {max_file_size})")
            continue

        if not has_valid_image_magic(data):
            reject("File content does not match a supported image format")
            continue

        real = await asyncio.to_thread(real_extension, data, ext)
        if real != ext:  # a mislabelled file is stored, and served, under what it really is
            ext, content_type = real, _MIME_BY_EXT[real]

        content_problem = await asyncio.to_thread(content_check, data, ext)
        if content_problem is not None:
            reject(content_problem)
            continue

        candidates.append(UploadCandidate(original_filename=original_filename, ext=ext, data=data, index=index))
        content_types.append(content_type)
    return candidates, content_types, failed
