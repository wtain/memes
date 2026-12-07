"""People management (auth A2): invites, roles, enabling and disabling, session revocation, each with one audit row.

Runs in the request's transaction (the repository never commits). Roles are the API names user|contributor|admin.
Privacy: `auth_audit.detail` only ever gets a role name (a member of ROLES); no email, name or id reaches an audit row, a
log line or a metric label. Design: docs/superpowers/specs/2026-12-03-auth-and-roles/.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from Backend.app import observability
from Backend.app.auth.bootstrap import invite_lifetime
from Backend.app.auth.claim import normalise_email
from Backend.app.auth.roles import Caller
from Backend.app.repositories.auth_repository import AuthRepository

ROLES = ("user", "contributor", "admin")
MAX_EMAIL_CHARS = 254
InviteState = Literal["open", "claimed", "expired", "revoked"]


class PeopleError(Exception):
    """`code` is one of self, last_admin, invite_exists, not_found, bad_role, bad_email, user_exists (fixed, no text)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class InviteRow:
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime | None
    expires_at: datetime
    state: InviteState


def invite_state(invite, now: datetime) -> InviteState:
    if invite.claimed_at is not None:
        return "claimed"
    if invite.revoked_at is not None:
        return "revoked"
    if invite.expires_at <= now:
        return "expired"
    return "open"


def _to_row(invite, now: datetime) -> InviteRow:
    return InviteRow(invite.id, invite.email, invite.role, invite.created_at, invite.expires_at, invite_state(invite, now))


def _check_role(role) -> str:
    if not isinstance(role, str) or role not in ROLES:
        raise PeopleError("bad_role")
    return role


def _check_email(raw) -> str:
    email = normalise_email(raw) if isinstance(raw, str) else ""
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > MAX_EMAIL_CHARS or any(c.isspace() for c in email) or "@" in domain:
        raise PeopleError("bad_email")
    return email


class PeopleService:
    def __init__(self, repo: AuthRepository):
        self.repo = repo

    async def _audit(self, actor: Caller, action: str, target_id: uuid.UUID | None, detail: str | None = None) -> None:
        if detail is not None and detail not in ROLES:  # the only free-form-looking value allowed is a role name
            raise ValueError("audit detail must be a role name")
        await self.repo.add_audit(actor.user_id, action, target_id, detail)
        if observability.enabled():   # the metrics module is not imported at all while metrics are off
            from Backend.app.observability.metrics import record_people_action
            record_people_action(action)

    async def list_users(self):
        return await self.repo.list_users()

    async def list_invites(self, now: datetime) -> list[InviteRow]:
        return [_to_row(i, now) for i in await self.repo.list_invites()]

    async def create_invite(self, actor: Caller, now: datetime, email: str, role: str) -> InviteRow:
        role = _check_role(role)
        email = _check_email(email)
        if await self.repo.find_user_by_email(email) is not None:
            raise PeopleError("user_exists")
        existing = await self.repo.find_open_invite(email)
        if existing is not None:
            if existing.expires_at > now:
                raise PeopleError("invite_exists")
            await self.repo.revoke_invite(existing, now)  # an expired open invite still holds the unique index
        invite = await self.repo.try_create_invite(email, role, now + invite_lifetime(), actor.user_id)
        if invite is None:
            raise PeopleError("invite_exists")
        await self._audit(actor, "invite_created", None, role)
        return _to_row(invite, now)

    async def revoke_invite(self, actor: Caller, now: datetime, invite_id: uuid.UUID) -> None:
        invite = await self.repo.get_invite_for_update(invite_id)  # a claim that commits first is seen, not overwritten
        if invite is None or invite.claimed_at is not None or invite.revoked_at is not None:
            raise PeopleError("not_found")
        await self.repo.revoke_invite(invite, now)
        await self._audit(actor, "invite_revoked", None)

    async def _demotable_target(self, actor: Caller, user_id: uuid.UUID):
        """Lock the active admins (fixed order), then load the target; refuse self and the last active admin."""
        admins = await self.repo.lock_active_admins()
        target = await self.repo.get_user(user_id)
        if target is None:
            raise PeopleError("not_found")
        if actor.user_id is not None and target.id == actor.user_id:
            raise PeopleError("self")
        if target.role == "admin" and target.status == "active" and len(admins) <= 1:
            raise PeopleError("last_admin")
        return target

    async def change_role(self, actor: Caller, now: datetime, user_id: uuid.UUID, role: str):
        role = _check_role(role)
        target = await self._demotable_target(actor, user_id) if role != "admin" else await self._target(actor, user_id)
        if target.role == role:
            return target
        await self.repo.set_role(target, role)
        await self._audit(actor, "role_changed", target.id, role)
        return target

    async def _target(self, actor: Caller, user_id: uuid.UUID):
        """A plain target (no admin lock needed: the change cannot remove an admin)."""
        target = await self.repo.get_user(user_id)
        if target is None:
            raise PeopleError("not_found")
        if actor.user_id is not None and target.id == actor.user_id:
            raise PeopleError("self")
        return target

    async def disable(self, actor: Caller, now: datetime, user_id: uuid.UUID):
        target = await self._target(actor, user_id)  # not found, then self (checked first, also for a no-op)
        if target.status == "disabled":
            return target  # already disabled: no admin locks, no audit row, no metric
        target = await self._demotable_target(actor, user_id)
        await self.repo.set_status(target, "disabled")
        await self.repo.revoke_all_for_user(target.id, now)
        await self._audit(actor, "user_disabled", target.id)
        return target

    async def enable(self, actor: Caller, now: datetime, user_id: uuid.UUID):
        target = await self.repo.get_user(user_id)
        if target is None:
            raise PeopleError("not_found")
        if target.status == "active":
            return target  # already active: no audit row, no metric
        await self.repo.set_status(target, "active")
        await self._audit(actor, "user_enabled", target.id)
        return target

    async def revoke_sessions(self, actor: Caller, now: datetime, user_id: uuid.UUID) -> int:
        target = await self.repo.get_user(user_id)
        if target is None:
            raise PeopleError("not_found")
        count = await self.repo.revoke_all_for_user(target.id, now)
        await self._audit(actor, "sessions_revoked", target.id)
        return count
