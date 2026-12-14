from fastapi import Depends, File, HTTPException, Request, UploadFile
from Backend.app.stage_policy import make_router
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services.inbox_upload_service import (
    DuplicateCheckUnavailableError, InboxOutOfSpaceError, InboxUnavailableError, InboxUploadService, InboxWriteError,
    validate_image_content)
from Backend.app.services.rate_limit import upload_limiter
# The validation and the answer shape are shared with POST /api/contributions/uploads (auth A6); this module stays dev only.
from Backend.app.services.upload_validation import (  # noqa: F401 (names this module always exposed)
    ALLOWED_EXTENSIONS, ALLOWED_MIME_TYPES, MAX_FILE_SIZE, MAX_FILES, READ_CHUNK_SIZE, FailedFile, UploadedFile, UploadResponse,
    check_files)
from Storage.db import get_async_db

router = make_router(prefix="/uploads", tags=["uploads"])


async def get_upload_image_repository(db: AsyncSession = Depends(get_async_db)):
    yield ImageRepository(db)


async def get_inbox_upload_service(repo: ImageRepository = Depends(get_upload_image_repository)):
    return InboxUploadService(repo)


@router.post("", response_model=UploadResponse, response_model_exclude_none=True)
async def upload_images(
    request: Request,
    files: list[UploadFile] = File(...),
    service: InboxUploadService = Depends(get_inbox_upload_service),
):
    client_ip = request.client.host if request.client else "unknown"
    if not await upload_limiter.is_allowed(client_ip):
        raise HTTPException(status_code=429, detail="Too many upload requests — try again in a minute")

    if len(files) > MAX_FILES:
        raise HTTPException(status_code=422, detail=f"Too many files: max {MAX_FILES} per request")

    candidates, content_types, failed = await check_files(files, max_file_size=MAX_FILE_SIZE, chunk_size=READ_CHUNK_SIZE,
                                                          content_check=validate_image_content)

    try:
        stored = await service.store(candidates)
    except InboxOutOfSpaceError as error:
        raise HTTPException(status_code=507, detail=str(error)) from None
    except (InboxUnavailableError, DuplicateCheckUnavailableError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    except InboxWriteError as error:
        raise HTTPException(status_code=500, detail=str(error)) from None

    uploaded = [
        UploadedFile(
            index=item.candidate.index,
            original_filename=item.candidate.original_filename,
            saved_as=item.saved_as,
            size_bytes=len(item.candidate.data),
            content_type=content_type,
            status=item.status,
        )
        for item, content_type in zip(stored, content_types)
    ]

    return UploadResponse(
        uploaded=uploaded,
        failed=failed,
        total_accepted=len(uploaded),
        total_failed=len(failed),
    )
