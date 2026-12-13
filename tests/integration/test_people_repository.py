"""People repository and service on a real database (auth A2, Task 2): sessions revoked on disable, the audit table, and the
concurrency rule that two admins demoting each other leave one admin. Uses committed rows in the test database (cleaned up)."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller, Role
from Backend.app.repositories.auth_repository import AuthRepository
from Backend.app.services.people_service import PeopleError, PeopleService
from Storage.models import AuthAudit, AuthSession, Invite, User

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _caller(user_id):
    return Caller(user_id=user_id, role=Role.ADMIN, display_name="x")


async def test_disable_revokes_sessions_and_audits(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    admin = await repo.create_user(f"{uuid.uuid4().hex}@example.invalid", "A", "admin")
    other = await repo.create_user(f"{uuid.uuid4().hex}@example.invalid", "B", "user")
    row, token = await repo.create_session(other.id, "web", now.replace(year=now.year + 1))
    svc = PeopleService(repo)
    await svc.disable(_caller(admin.id), now, other.id)
    assert await repo.find_active_session(row.token_hash, now) is None
    await svc.enable(_caller(admin.id), now, other.id)
    assert await repo.find_active_session(row.token_hash, now) is None
    actions = (await db_session.execute(
        select(AuthAudit.action).where(AuthAudit.target_user_id == other.id).order_by(AuthAudit.created_at, AuthAudit.action)
    )).scalars().all()
    assert sorted(actions) == ["user_disabled", "user_enabled"]


async def test_invite_flow_and_states(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    admin = await repo.create_user(f"{uuid.uuid4().hex}@example.invalid", "A", "admin")
    svc = PeopleService(repo)
    email = f"{uuid.uuid4().hex}@example.invalid"
    inv = await svc.create_invite(_caller(admin.id), now, email.upper(), "contributor")
    with pytest.raises(PeopleError) as e:
        await svc.create_invite(_caller(admin.id), now, email, "user")
    assert e.value.code == "invite_exists"
    assert {i.id: i.state for i in await svc.list_invites(now)}[inv.id] == "open"
    await svc.revoke_invite(_caller(admin.id), now, inv.id)
    assert {i.id: i.state for i in await svc.list_invites(now)}[inv.id] == "revoked"


async def test_concurrent_demotion_keeps_one_admin(db_engine):
    """Two admins each demote the other in separate transactions; exactly one succeeds, the other gets last_admin."""
    now = datetime.now(timezone.utc)
    async with AsyncSession(db_engine, expire_on_commit=False) as setup:
        # The last-admin rule needs exactly these two active admins. Every other integration test either rolls back
        # (db_session) or deletes its own committed rows (test_auth_claim), so none should exist; fail loudly if
        # some do (a leftover from a killed run) instead of deleting rows that are not ours.
        others = (await setup.execute(select(User.id).where(User.role == "admin", User.status == "active"))).scalars().all()
        assert others == [], "the test database holds other active admins; clean them up by hand"
        a = User(email=f"{uuid.uuid4().hex}@example.invalid", display_name="A", role="admin", status="active")
        b = User(email=f"{uuid.uuid4().hex}@example.invalid", display_name="B", role="admin", status="active")
        setup.add_all([a, b])
        await setup.commit()
        ids = (a.id, b.id)

    async def demote(actor_id, target_id):
        async with AsyncSession(db_engine, expire_on_commit=False) as s:
            svc = PeopleService(AuthRepository(s))
            try:
                await svc.change_role(_caller(actor_id), now, target_id, "user")
                await asyncio.sleep(0.2)  # hold the locks so the other transaction really overlaps
                await s.commit()
                return "ok"
            except PeopleError as exc:
                await s.rollback()
                return exc.code

    try:
        results = await asyncio.gather(demote(ids[0], ids[1]), demote(ids[1], ids[0]))
        assert sorted(results) == ["last_admin", "ok"]
        async with AsyncSession(db_engine) as check:
            admins = (await check.execute(select(User.id).where(User.role == "admin", User.status == "active"))).scalars().all()
        assert len(admins) == 1
    finally:
        async with AsyncSession(db_engine) as cleanup:
            await cleanup.execute(delete(AuthAudit).where(AuthAudit.target_user_id.in_(ids)))
            await cleanup.execute(delete(AuthSession).where(AuthSession.user_id.in_(ids)))
            await cleanup.execute(delete(Invite).where(Invite.created_by.in_(ids)))
            await cleanup.execute(delete(User).where(User.id.in_(ids)))
            await cleanup.commit()
