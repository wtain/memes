"""Accounts (auth A1): login sessions, users, provider identities and invites. Never commits (CLAUDE.md).

Only the sha256 of a session token reaches the database. Emails are passed in already normalised (strip().lower()).
"""
import uuid
from datetime import datetime

from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.tokens import hash_token, new_token
from Storage.models import AuthAudit, AuthSession, Invite, User, UserIdentity


class AuthRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_session(self, user_id: uuid.UUID, client: str, expires_at: datetime) -> tuple[AuthSession, str]:
        """Insert a session; returns the row and the plain token, which exists only in this return value."""
        token = new_token()
        row = AuthSession(token_hash=hash_token(token), user_id=user_id, client=client, expires_at=expires_at)
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row, token

    async def find_active_session(self, token_hash: str, now: datetime) -> tuple[AuthSession, User] | None:
        """The session with this hash and its user, if not revoked, not expired and the user is active."""
        stmt = (
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(
                AuthSession.token_hash == token_hash,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
                User.status == "active",
            )
        )
        row = (await self.session.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else None

    async def touch_session(self, session_id: uuid.UUID, now: datetime, new_expires_at: datetime | None = None) -> None:
        """Record activity (last_seen_at); with `new_expires_at`, also slide the expiry. A revoked session is left as
        it is (a revoke racing a request's touch must not be followed by a write to the revoked row)."""
        values: dict = {"last_seen_at": now}
        if new_expires_at is not None:
            values["expires_at"] = new_expires_at
        await self.session.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(**values)
        )

    async def revoke_session(self, session_id: uuid.UUID, now: datetime) -> None:
        await self.session.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def revoke_all_for_user(self, user_id: uuid.UUID, now: datetime) -> int:
        """Revoke every open session of the user; returns how many were revoked."""
        result = await self.session.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return result.rowcount or 0

    # users and identities

    async def find_user_by_identity(self, provider: str, subject: str) -> User | None:
        stmt = (
            select(User)
            .join(UserIdentity, UserIdentity.user_id == User.id)
            .where(UserIdentity.provider == provider, UserIdentity.subject == subject)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def find_user_by_email(self, email: str) -> User | None:
        return (await self.session.execute(select(User).where(User.email == email))).scalar_one_or_none()

    async def create_user(self, email: str, display_name: str, role: str) -> User:
        user = User(email=email, display_name=display_name, role=role, status="active")
        self.session.add(user)
        await self.session.flush()
        return user

    async def link_identity(self, provider: str, subject: str, user_id: uuid.UUID) -> None:
        self.session.add(UserIdentity(provider=provider, subject=subject, user_id=user_id))
        await self.session.flush()

    async def record_login(self, user: User, now: datetime) -> None:
        user.last_login_at = now
        await self.session.flush()

    async def has_admin(self) -> bool:
        return bool((await self.session.execute(select(exists().where(User.role == "admin")))).scalar())

    # invites

    @staticmethod
    def _open():
        return (Invite.claimed_at.is_(None), Invite.revoked_at.is_(None))

    async def lock_open_invite(self, email: str, now: datetime) -> Invite | None:
        """The open, unexpired invite for `email`, row-locked (SELECT ... FOR UPDATE) until the transaction ends. A
        concurrent claimer waits here, then sees the invite claimed and gets None."""
        stmt = (
            select(Invite)
            .where(Invite.email == email, *self._open(), Invite.expires_at > now)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def find_open_invite(self, email: str) -> Invite | None:
        """The unclaimed, unrevoked invite for `email`, expired or not (the one the partial unique index allows)."""
        stmt = select(Invite).where(Invite.email == email, *self._open())
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_invite(self, email: str, role: str, expires_at: datetime,
                            created_by: uuid.UUID | None = None) -> Invite:
        invite = Invite(email=email, role=role, expires_at=expires_at, created_by=created_by)
        self.session.add(invite)
        await self.session.flush()
        return invite

    async def claim_invite(self, invite: Invite, user_id: uuid.UUID, now: datetime) -> None:
        invite.claimed_at = now
        invite.claimed_by = user_id
        await self.session.flush()

    async def revoke_invite(self, invite: Invite, now: datetime) -> None:
        invite.revoked_at = now
        await self.session.flush()

    # people management (auth A2)

    async def list_users(self) -> list[User]:
        return list((await self.session.execute(select(User).order_by(User.created_at, User.id))).scalars().all())

    async def list_invites(self) -> list[Invite]:
        return list((await self.session.execute(select(Invite).order_by(Invite.created_at.desc(), Invite.id))).scalars().all())

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id).execution_options(populate_existing=True)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_invite(self, invite_id: uuid.UUID) -> Invite | None:
        stmt = select(Invite).where(Invite.id == invite_id).execution_options(populate_existing=True)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_invite_for_update(self, invite_id: uuid.UUID) -> Invite | None:
        """The invite row, locked until the transaction ends and re-read, so a claim that committed first is seen."""
        stmt = select(Invite).where(Invite.id == invite_id).with_for_update().execution_options(populate_existing=True)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def lock_active_admins(self) -> list[User]:
        """The active admins, row-locked until the transaction ends, always in id order so two transactions that lock
        the same rows cannot deadlock; a waiting transaction re-reads the rows once the other one commits."""
        stmt = (
            select(User)
            .where(User.role == "admin", User.status == "active")
            .order_by(User.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def set_role(self, user: User, role: str) -> None:
        user.role = role
        await self.session.flush()

    async def set_status(self, user: User, status: str) -> None:
        user.status = status
        await self.session.flush()

    async def try_create_invite(self, email: str, role: str, expires_at: datetime,
                                created_by: uuid.UUID | None) -> Invite | None:
        """create_invite, or None when another open invite for the email won the unique index in the meantime."""
        try:
            async with self.session.begin_nested():
                return await self.create_invite(email, role, expires_at, created_by)
        except IntegrityError:
            return None

    async def add_audit(self, actor_id: uuid.UUID | None, action: str, target_id: uuid.UUID | None,
                        detail: str | None) -> None:
        """One audit row. The caller (PeopleService) guarantees `detail` is a role name or a fixed code, never an email."""
        self.session.add(AuthAudit(actor_user_id=actor_id, action=action, target_user_id=target_id, detail=detail))
        await self.session.flush()
