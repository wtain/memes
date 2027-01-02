"""App-level error handlers."""
from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

PRIVATE_PREFIX = "/api/meme-from-text"
# The token exchange body is a Google ID token and a people body an email: a 422 must not echo either back (client-side error logs).
# contributions and the dev review of them (admin/contributions): note text, final text and comments
PRIVATE_PREFIXES = (PRIVATE_PREFIX, "/api/auth", "/api/people", "/api/contributions", "/api/admin/contributions")
NO_STORE_PREFIXES = ("/api/contributions", "/api/admin/contributions")   # every answer under them is Cache-Control: no-store, a 422 included


def sanitised_errors(errors) -> list[dict]:
    """Keep only loc, msg and type: the default `input` (and `ctx`) would echo the user's message text."""
    return [{"loc": list(error.get("loc", ())), "msg": str(error.get("msg", "")), "type": str(error.get("type", ""))}
            for error in errors]


async def validation_error_handler(request: Request, exc: RequestValidationError):
    """422 without the rejected input for the meme-from-text and auth routes; FastAPI's default everywhere else."""
    path = request.url.path
    # The hide route (#343) takes a private note, but it sits among the public image routes: matched by its ends.
    takedown = path.startswith("/api/images/meme/") and path.endswith("/hide")
    if takedown or any(path == prefix or path.startswith(prefix + "/") for prefix in PRIVATE_PREFIXES):
        no_store = any(path == prefix or path.startswith(prefix + "/") for prefix in NO_STORE_PREFIXES)
        headers = {"Cache-Control": "no-store"} if no_store else None
        return JSONResponse(status_code=422, content={"detail": sanitised_errors(exc.errors())}, headers=headers)
    return await request_validation_exception_handler(request, exc)
