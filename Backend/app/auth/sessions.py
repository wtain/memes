"""The session cookie and reading the session token of a request (auth A1).

Web clients carry the token in the `__Host-memes_session` cookie (Secure, HttpOnly, SameSite=Lax, Path=/); Android
sends `Authorization: Bearer <token>`. When both are present the bearer token wins.
"""
from typing import Literal

from fastapi import HTTPException
from starlette.requests import HTTPConnection
from starlette.responses import Response

from config.settings import settings

SESSION_COOKIE = "__Host-memes_session"

TokenSource = Literal["cookie", "bearer", "none"]


def set_session_cookie(response: Response, token: str, max_age_s: int) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age_s, path="/", secure=True, httponly=True,
                        samesite="lax")


def clear_session_cookie(response: Response) -> None:
    # A __Host- cookie is only replaced by one with the same Secure and Path=/ attributes.
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


def token_from_request(request: HTTPConnection) -> tuple[str | None, TokenSource]:
    """The session token of the request and where it came from; a bearer token wins over the cookie."""
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip(), "bearer"
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie, "cookie"
    return None, "none"


def carried_tokens(request: HTTPConnection) -> list[str]:
    """Every session token the request carries (bearer and cookie, without repeats): sign-in and logout revoke them all."""
    tokens: list[str] = []
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        tokens.append(value.strip())
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie and cookie not in tokens:
        tokens.append(cookie)
    return tokens


SAFE_METHODS = frozenset({"GET", "HEAD"})


def _own_origins() -> set[str]:
    """The environment's own browser origins (`cors.origins`); empty refuses every cookie write (fail closed)."""
    return {o for o in (settings.get("cors.origins") or []) if o}


def check_origin(request: HTTPConnection, method: str) -> None:
    """CSRF rule (prod): a cookie-authenticated request other than GET/HEAD needs an `Origin` in `cors.origins`.

    Raises 403 {"detail": "Bad origin"}. Applies whenever the request carries the session cookie and no bearer token,
    whether the cookie names a valid session or not; database-free, so the gate runs it on every route.
    """
    if method.upper() in SAFE_METHODS:
        return
    _token, via = token_from_request(request)
    if via != "cookie":
        return
    origin = request.headers.get("origin")
    if origin is None or origin not in _own_origins():
        raise HTTPException(status_code=403, detail="Bad origin")


def has_session_cookie(response: Response) -> bool:
    """True when the response already sets (or clears) the session cookie, e.g. a sign-in or a sign-out."""
    prefix = SESSION_COOKIE.encode("latin-1") + b"="
    return any(key == b"set-cookie" and value.startswith(prefix) for key, value in response.raw_headers)
