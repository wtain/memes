"""Reading the base64-JSON paging cursors. A cursor is client input: one the server could not have made answers 422, never 500."""
import base64
import json

from fastapi import HTTPException


def invalid_cursor() -> HTTPException:
    return HTTPException(status_code=422, detail="cursor is not valid")


def cursor_payload(cursor: str) -> dict:
    """The JSON object inside the cursor; 422 when there is none."""
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor).decode())
    except (ValueError, RecursionError):     # base64, UTF-8 and JSON errors are ValueErrors; deeply nested JSON recurses
        raise invalid_cursor() from None
    if not isinstance(payload, dict):
        raise invalid_cursor()
    return payload
