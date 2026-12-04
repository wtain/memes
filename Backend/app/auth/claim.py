"""Sign-in with a verified Google identity (auth A1): a linked account, or the first sign-in claiming an invite.

Runs in the caller's transaction and never commits (the caller commits once the session row is written too). The
invite is read with SELECT ... FOR UPDATE, so two first sign-ins on the same invite are serialised: the second waits,
then finds the invite claimed and the identity linked, and signs in as the same user.

Every refusal carries one generic message; only `outcome` (a bounded metric value) says which case it was.
Privacy: nothing here logs.
"""
from datetime import datetime

from Backend.app.repositories.auth_repository import AuthRepository
from Backend.app.auth.google import GoogleIdentity
from Storage.models import User

PROVIDER_GOOGLE = "google"
NOT_INVITED_MESSAGE = "This account is not invited."
REFUSAL_OUTCOMES = ("not_invited", "disabled", "invalid_token", "unverified_email", "other")


class SigninRefused(Exception):
    """Sign-in refused. `str()` is always the generic message; `outcome` is the metric label."""

    def __init__(self, outcome: str):
        if outcome not in REFUSAL_OUTCOMES:
            raise ValueError(f"unknown sign-in outcome {outcome!r}")
        super().__init__(NOT_INVITED_MESSAGE)
        self.outcome = outcome


def normalise_email(email: str) -> str:
    return email.strip().lower()


async def _signed_in(repo: AuthRepository, user: User, now: datetime) -> User:
    if user.status != "active":
        raise SigninRefused("disabled")
    await repo.record_login(user, now)
    return user


async def sign_in(repo: AuthRepository, ident: GoogleIdentity, now: datetime) -> User:
    if ident.email_verified is not True:
        raise SigninRefused("unverified_email")

    linked = await repo.find_user_by_identity(PROVIDER_GOOGLE, ident.subject)
    if linked is not None:
        return await _signed_in(repo, linked, now)

    email = normalise_email(ident.email)
    invite = await repo.lock_open_invite(email, now)
    if invite is None:
        # A concurrent first sign-in may have claimed the invite and linked this identity while we waited on the lock.
        linked = await repo.find_user_by_identity(PROVIDER_GOOGLE, ident.subject)
        if linked is not None:
            return await _signed_in(repo, linked, now)
        raise SigninRefused("not_invited")

    user = await repo.find_user_by_email(email)
    if user is None:
        display_name = (ident.name or "").strip() or email.split("@", 1)[0]
        user = await repo.create_user(email, display_name, invite.role)
    elif user.status != "active":
        raise SigninRefused("disabled")
    # An existing user re-invited (a new Google account for the same email) keeps their role: an invite links an
    # account, it does not change a role (admin role changes are A2).
    await repo.link_identity(PROVIDER_GOOGLE, ident.subject, user.id)
    await repo.claim_invite(invite, user.id, now)
    return await _signed_in(repo, user, now)
