"""Login sessions (auth A1). Only the sha256 of a session token reaches the database; never commits (CLAUDE.md).

Task 4 extends this repository with users, identities and invites.
"""
import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.tokens import hash_token, new_token
from Storage.models import AuthSession, User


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
