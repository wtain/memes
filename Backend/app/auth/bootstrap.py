"""Prod startup for accounts (auth A1): the required secrets, and the bootstrap admin invite.

While no `admin` user exists, an admin invite (created_by NULL) is kept open for AUTH_BOOTSTRAP_ADMIN_EMAIL, so the
owner's first Google sign-in makes them admin. An expired bootstrap invite is replaced at the next startup.

Privacy: log lines and error messages name variables, never their values or the email.
"""
import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from Backend.app.auth.claim import normalise_email
from Backend.app.auth.web_flow import GOOGLE_PLACEHOLDER
from Backend.app.repositories.auth_repository import AuthRepository
from config.settings import settings

log = logging.getLogger(__name__)

GOOGLE_CLIENT_KEYS = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET")
REQUIRED_SECRETS = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "AUTH_STATE_SECRET")
STATE_SECRET_MIN_CHARS = 32
DEFAULT_INVITE_DAYS = 14


def require_auth_secrets(environ: Mapping[str, str] | None = None) -> None:
    """Raise RuntimeError unless the three auth secrets are set (non-blank) and AUTH_STATE_SECRET is long enough."""
    environ = os.environ if environ is None else environ
    missing = [name for name in REQUIRED_SECRETS if not (environ.get(name) or "").strip()]
    if missing:
        raise RuntimeError(f"APP_STAGE=prod requires {', '.join(missing)}; refusing to start")
    if len(environ["AUTH_STATE_SECRET"]) < STATE_SECRET_MIN_CHARS:
        raise RuntimeError(f"AUTH_STATE_SECRET must be at least {STATE_SECRET_MIN_CHARS} characters; refusing to start")
    # The staging placeholder (tools.staging init) lets the stack start; sign-in refuses until real values are filled in.
    if any((environ.get(name) or "").strip() == GOOGLE_PLACEHOLDER for name in GOOGLE_CLIENT_KEYS):
        log.warning("google sign-in is not-configured (placeholder client values); every sign-in will be refused")


def invite_lifetime() -> timedelta:
    return timedelta(days=int(settings.get("auth.invite_days", DEFAULT_INVITE_DAYS)))


async def ensure_bootstrap_invite(repo: AuthRepository, email: str | None, now: datetime) -> bool:
    """Create an admin invite for `email` when no admin exists and no unexpired open admin invite exists for it (an
    expired one, or an open invite of another role, is revoked and replaced).
    Returns whether an invite was created. Never commits."""
    email = normalise_email(email or "")
    if not email:
        return False
    if await repo.has_admin():
        return False
    existing = await repo.find_open_invite(email)
    if existing is not None:
        if existing.expires_at > now and existing.role == "admin":
            return False
        # Expired (still "open" for the unique index) or of another role (ruling R12): replace it.
        await repo.revoke_invite(existing, now)
    await repo.create_invite(email, "admin", now + invite_lifetime(), created_by=None)
    return True


async def bootstrap_at_startup(session_factory, email: str | None, now: datetime,
                               repo_factory: Callable = AuthRepository) -> bool:
    """Run ensure_bootstrap_invite in its own transaction. Several workers start at once: the one losing the race on
    the one-open-invite index rolls back and does nothing."""
    async with session_factory() as session:
        try:
            created = await ensure_bootstrap_invite(repo_factory(session), email, now)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            log.info("bootstrap admin invite already created by another worker")
            return False
    if created:
        log.info("bootstrap admin invite created")
    return created
