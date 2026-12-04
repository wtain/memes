"""Who makes a prod request (auth A1): the session-backed caller resolver.

`stage_policy` calls `resolve_caller` on prod only (dev never resolves; every caller is DEV_CALLER): from the route gate
for routes needing a role, and lazily from the `current_caller` dependency on ANON routes.

- The token comes from `Authorization: Bearer` (Android) or the `__Host-memes_session` cookie (web); bearer wins.
- CSRF (`sessions.check_origin`): the gate runs it on every route before anything else; repeated here before the
  lookup so the resolver is safe on its own. Bearer requests are exempt.
- The session is looked up by the token's sha256 in a database session of its own (the handler's session is not
  open yet); a revoked or expired session, or a disabled user, is anonymous on the very next request.
- `last_seen_at` is written at most every `auth.last_seen_write_minutes`; once the session was issued more than
  `auth.session_renew_after_hours` ago its expiry slides to now + `auth.session_days` and, for a cookie, the gate re-sets
  the cookie with the same token on the response (`request.state.renew_cookie`). The write is best effort.

Privacy: the token, its hash, the session id, the user id and the display name are never logged.
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Request

from Backend.app.auth.roles import ANONYMOUS_CALLER, Caller, Role
from Backend.app.auth.sessions import check_origin, token_from_request
from Backend.app.auth.tokens import hash_token
from Backend.app.repositories.auth_repository import AuthRepository
from config.settings import settings
from Storage.db import AsyncSessionLocal

logger = logging.getLogger(__name__)

ROLE_OF = {"user": Role.USER, "contributor": Role.CONTRIBUTOR, "admin": Role.ADMIN}
MAX_TOKEN_CHARS = 256   # a real token is 43 characters; anything far longer is not worth hashing or looking up


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _auth_int(key: str) -> int:
    return int(settings.get(f"auth.{key}"))


def session_lifetime() -> timedelta:
    return timedelta(days=_auth_int("session_days"))


async def resolve_caller(request: Request) -> Caller:
    token, via = token_from_request(request)
    if token is None:
        return ANONYMOUS_CALLER
    # The gate already ran this check (on every route); repeated here so the resolver is safe on its own.
    check_origin(request, request.method)
    if len(token) > MAX_TOKEN_CHARS:
        return ANONYMOUS_CALLER

    now = _now()
    lifetime = session_lifetime()
    async with AsyncSessionLocal() as db:
        repository = AuthRepository(db)
        found = await repository.find_active_session(hash_token(token), now)
        if found is None:
            return ANONYMOUS_CALLER
        session, user = found
        role = ROLE_OF.get(user.role)
        if role is None:
            return ANONYMOUS_CALLER

        # issued (or last renewed) at expires_at - lifetime
        renew = session.expires_at < now + lifetime - timedelta(hours=_auth_int("session_renew_after_hours"))
        stale = now - session.last_seen_at >= timedelta(minutes=_auth_int("last_seen_write_minutes"))
        if renew or stale:
            try:
                await repository.touch_session(session.id, now, now + lifetime if renew else None)
                await db.commit()
            except Exception as exc:   # best effort: a failed touch never refuses an authenticated request
                renew = False
                logger.warning("session touch failed type=%s", type(exc).__name__)
                try:
                    await db.rollback()
                except Exception:   # pragma: no cover - the connection is already gone
                    pass
        if renew and via == "cookie":
            request.state.renew_cookie = (token, int(lifetime.total_seconds()))

    return Caller(user_id=user.id, role=role, display_name=user.display_name, session_id=session.id, via=via)
