"""Sign-in routes (auth A1): Google web flow, Android token exchange, me and logout. Every route is ANON.

- `GET /api/auth/login/google?next=` -> 302 to Google with PKCE; the flow cookie `__Host-memes_oauth` (web_flow.py).
- `GET /api/auth/callback/google?code=&state=` -> sign-in, a `web` session cookie, 302 to `next`; a refusal is a 302 to
  `/signin?error=<code>`.
- `GET /api/auth/nonce` -> `{nonce}`: the server nonce of an Android sign-in (android_nonce.py, 10 minutes).
- `POST /api/auth/token/google {idToken}` -> `{sessionToken, expiresAt, user}` for Android (`android` session); the token
  must carry a nonce from `GET /api/auth/nonce` and, when GOOGLE_OAUTH_ANDROID_CLIENT_IDS is set, an `azp` in that list; a
  refusal is 401 {"detail": <message>, "code": <code>}.
- `POST /api/auth/logout` -> revokes the session of every token the request carries (bearer and cookie), clears the
  cookie, 204. A successful sign-in also revokes the sessions the request carried (shared browser).
- `GET /api/auth/me` -> `{user: {displayName, role} | null}`; never the email.

The login, callback, token and nonce routes share the per-client `auth` limit (`abuse.auth_per_min`). Each sign-in attempt
is counted in `auth_signin_total{outcome}` (a nonce call is not one). The client gets only a coarse code (claim.refusal_code):
`not_invited` (not invited or disabled) or `refused` (anything else). The operator gets the outcome and a fixed reason in one
"sign-in refused" log line.
Privacy (docs/observability.md): no email, name, subject, token, nonce, code or state in a log line or a metric.
Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md (6.2-6.5).
"""
import asyncio
import hmac
import logging
import os
import time
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app import observability
from Backend.app.auth import google, web_flow
from Backend.app.auth.android_nonce import issue_nonce, nonce_valid
from Backend.app.auth.caller import MAX_TOKEN_CHARS, session_lifetime
from Backend.app.auth.claim import SigninRefused, refusal_code, refusal_message, sign_in
from Backend.app.auth.google import GoogleIdentity, TokenInvalid
from Backend.app.auth.roles import Caller, Role
from Backend.app.auth.sessions import carried_tokens, clear_session_cookie, set_session_cookie
from Backend.app.auth.tokens import hash_token
from Backend.app.repositories.auth_repository import AuthRepository
from Backend.app.services.abuse import enforce
from Backend.app.stage_policy import current_caller, make_router
from Backend.app.types.generated.auth_me import Schema as AuthMe
from Backend.app.types.generated.auth_nonce import Schema as AuthNonce
from Backend.app.types.generated.auth_token import Schema as AuthToken
from Backend.app.types.generated.auth_token_request import Schema as AuthTokenRequest
from Storage.db import get_async_db

router = make_router(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

NO_STORE = {"Cache-Control": "no-store"}
ROLE_NAMES = {Role.USER: "user", Role.CONTRIBUTOR: "contributor", Role.ADMIN: "admin"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record(outcome: str) -> None:
    if observability.enabled():   # the metrics module is not imported at all while metrics are off
        from Backend.app.observability.metrics import record_signin
        record_signin(outcome)


def _limit(request: Request) -> None:
    """The shared `auth` limit of the three sign-in routes: 429, also counted as a `rate_limited` sign-in."""
    try:
        enforce("auth", request)
    except HTTPException as error:
        if error.status_code == 429:
            _record("rate_limited")
        raise


async def _verify(id_token: str, nonce: str | None) -> GoogleIdentity:
    client = web_flow.client_id()
    if not client:   # unset or the staging placeholder: not the user's fault (outcome other)
        raise web_flow.FlowNotConfigured("no client id")
    return await asyncio.to_thread(google.verify_id_token, id_token, client_id=client, nonce=nonce)


def _state_secret() -> str:
    """AUTH_STATE_SECRET, the key of the web flow cookie and of the Android nonce; "" when unset or blank."""
    secret = os.environ.get("AUTH_STATE_SECRET") or ""
    return secret if secret.strip() else ""


def _check_android_claims(ident: GoogleIdentity) -> None:
    """The Android-only checks: the token's nonce was issued here (GET /api/auth/nonce) within 10 minutes, and its `azp` is a
    configured Android client when GOOGLE_OAUTH_ANDROID_CLIENT_IDS is set. TokenInvalid (outcome invalid_token) otherwise."""
    secret = _state_secret()
    if not secret:   # not the user's fault (outcome other); prod refuses to start without it
        raise web_flow.FlowNotConfigured("no state secret")
    if not nonce_valid(ident.nonce, secret, time.time()):
        raise TokenInvalid("nonce not issued here")
    allowed = web_flow.android_client_ids()
    if allowed and ident.azp not in allowed:
        raise TokenInvalid("unknown azp")


async def _revoke_carried(repo: AuthRepository, request: Request, now: datetime) -> int:
    """Revoke the open sessions of every token the request carries (bearer and cookie); returns how many it found.

    A successful sign-in replaces whoever was signed in on that browser or app (a shared browser keeps no second live
    session behind the new cookie), and logout ends both when a request carries both."""
    found = 0
    for token in carried_tokens(request):
        if len(token) > MAX_TOKEN_CHARS:
            continue
        session = await repo.find_active_session(hash_token(token), now)
        if session is not None:
            await repo.revoke_session(session[0].id, now)
            found += 1
    return found


async def _open_session(db: AsyncSession, ident: GoogleIdentity, client: str, request: Request):
    """Sign in (or claim the invite), revoke the sessions the request carried and insert a new one, committed together.
    Returns (user, token, expires_at).

    An IntegrityError (two first sign-ins racing past the claim's lock, e.g. on uq_users_email) is a refusal, not a 500.
    """
    repo = AuthRepository(db)
    now = _now()
    expires_at = now + session_lifetime()
    try:
        user = await sign_in(repo, ident, now)
        await _revoke_carried(repo, request, now)
        _row, token = await repo.create_session(user.id, client, expires_at)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise SigninRefused("other") from None
    except SigninRefused:
        await db.rollback()
        raise
    except SQLAlchemyError as error:
        await _database_unavailable(db, error)
    return user, token, expires_at


async def _database_unavailable(db: AsyncSession, error: SQLAlchemyError):
    """503 for a database failure. A SQLAlchemy error's text carries the statement parameters (an email, a session id),
    so it must not reach the server's exception log: only its type is logged, and the HTTPException hides the chain."""
    logger.warning("auth database operation failed type=%s", type(error).__name__)
    try:
        await db.rollback()
    except Exception:   # pragma: no cover - the connection is already gone
        pass
    raise HTTPException(status_code=503, detail="Service unavailable") from None


def _user_body(display_name: str | None, role: str) -> dict:
    return {"displayName": display_name or "", "role": role}


def _log_refusal(client: str, refusal: TokenInvalid | SigninRefused) -> None:
    """The operator's side of a refusal. A TokenInvalid message is a fixed reason (never a claim, email or token)."""
    reason = str(refusal) if isinstance(refusal, TokenInvalid) else refusal.outcome
    logger.info("sign-in refused client=%s outcome=%s reason=%s", client, refusal.outcome, reason)


def _refusal_redirect(outcome: str) -> RedirectResponse:
    response = RedirectResponse(f"/signin?error={refusal_code(outcome)}", status_code=302, headers=NO_STORE)
    _clear_flow_cookie(response)
    return response


def _clear_flow_cookie(response: Response) -> None:
    response.delete_cookie(web_flow.FLOW_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


@router.get("/login/google", status_code=302, response_class=RedirectResponse)
async def login_google(request: Request, next: str | None = None):
    _limit(request)
    origin, client = web_flow.own_origin(), web_flow.client_id()
    try:
        if not origin or not client or not web_flow.client_secret():
            raise web_flow.FlowNotConfigured("not configured")
        flow = web_flow.new_flow(next)
        cookie = web_flow.pack_state(flow.state, flow.nonce, flow.verifier, flow.next, now=flow.issued_at)
    except web_flow.FlowNotConfigured:
        logger.warning("google sign-in is not configured (client id or secret, state secret or cors.origins missing)")
        _record("other")
        return _refusal_redirect("other")
    response = RedirectResponse(web_flow.authorize_url(flow, client, web_flow.callback_uri(origin)), status_code=302,
                                headers=NO_STORE)
    response.set_cookie(web_flow.FLOW_COOKIE, cookie, max_age=web_flow.FLOW_MAX_AGE_S, path="/", secure=True,
                        httponly=True, samesite="lax")
    return response


@router.get("/callback/google", status_code=302, response_class=RedirectResponse)
async def callback_google(request: Request, code: str | None = None, state: str | None = None,
                          db: AsyncSession = Depends(get_async_db)):
    _limit(request)
    try:
        flow = web_flow.unpack_state(request.cookies.get(web_flow.FLOW_COOKIE) or "")
        if not state or not hmac.compare_digest(state.encode("utf-8"), flow.state.encode("utf-8")):
            raise TokenInvalid("state mismatch")
        if not code:   # the user cancelled at Google (error=access_denied) or the request is not Google's
            raise TokenInvalid("no code")
        origin = web_flow.own_origin()
        if not origin:
            raise web_flow.FlowNotConfigured("no origin")
        id_token = await web_flow.exchange_code(code, flow.verifier, web_flow.callback_uri(origin))
        ident = await _verify(id_token, flow.nonce)
        _user, token, _expires_at = await _open_session(db, ident, "web", request)
    except (TokenInvalid, SigninRefused) as refusal:
        _record(refusal.outcome)
        _log_refusal("web", refusal)
        return _refusal_redirect(refusal.outcome)
    except Exception:
        _record("other")
        raise
    _record("ok")
    # flow.next was checked when the flow started; checked again here (defence in depth, the cookie is only signed)
    response = RedirectResponse(web_flow.safe_next(flow.next), status_code=302, headers=NO_STORE)
    set_session_cookie(response, token, int(session_lifetime().total_seconds()))
    _clear_flow_cookie(response)
    return response


@router.post("/token/google", response_model=AuthToken, responses={401: {"description": "Sign-in refused: {detail, code}"}})
async def token_google(body: AuthTokenRequest, request: Request, response: Response,
                       db: AsyncSession = Depends(get_async_db)):
    _limit(request)
    try:
        ident = await _verify(body.idToken, None)
        _check_android_claims(ident)
        user, token, expires_at = await _open_session(db, ident, "android", request)
    except (TokenInvalid, SigninRefused) as refusal:
        _record(refusal.outcome)
        _log_refusal("android", refusal)
        body = {"detail": refusal_message(refusal.outcome), "code": refusal_code(refusal.outcome)}
        return JSONResponse(body, status_code=401, headers=NO_STORE)
    except Exception:
        _record("other")
        raise
    _record("ok")
    response.headers.update(NO_STORE)
    return {"sessionToken": token, "expiresAt": expires_at, "user": _user_body(user.display_name, user.role)}


@router.get("/nonce", response_model=AuthNonce, responses={503: {"description": "AUTH_STATE_SECRET is not set"}})
async def nonce(request: Request, response: Response):
    enforce("auth", request)   # the sign-in routes' bucket; not a sign-in attempt, so no auth_signin_total count
    secret = _state_secret()
    if not secret:
        logger.warning("android sign-in nonce requested but AUTH_STATE_SECRET is not set")
        return JSONResponse({"detail": "Service unavailable"}, status_code=503, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return {"nonce": issue_nonce(secret, time.time())}


@router.post("/logout", status_code=204, response_class=Response)
async def logout(request: Request, caller: Caller = Depends(current_caller), db: AsyncSession = Depends(get_async_db)):
    if caller.via != "dev":   # dev has no sessions (every caller is DEV_CALLER)
        try:
            repo, now = AuthRepository(db), _now()
            if caller.session_id is not None:
                await repo.revoke_session(caller.session_id, now)
            # a request carrying both a bearer and a cookie ends both sessions, not only the bearer's (which wins)
            if await _revoke_carried(repo, request, now) or caller.session_id is not None:
                await db.commit()
        except SQLAlchemyError as error:
            await _database_unavailable(db, error)
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=AuthMe)
async def me(response: Response, caller: Caller = Depends(current_caller)):
    response.headers.update(NO_STORE)
    role = ROLE_NAMES.get(caller.role)
    if role is None:
        return {"user": None}
    return {"user": _user_body(caller.display_name, role)}
