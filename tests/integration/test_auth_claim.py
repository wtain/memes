"""Invite claim on a real database (auth A1, Task 4): repository SQL and two racing first sign-ins."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.bootstrap import ensure_bootstrap_invite
from Backend.app.auth.claim import SigninRefused, sign_in
from Backend.app.auth.google import GoogleIdentity
from Backend.app.repositories.auth_repository import AuthRepository
from Storage.models import Invite, User, UserIdentity

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _email():
    return f"{uuid.uuid4().hex}@example.invalid"


async def test_claim_round_trip(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    email = _email()
    invite = await repo.create_invite(email, "contributor", now + timedelta(days=14))
    assert invite.created_by is None

    user = await sign_in(repo, GoogleIdentity(subject="s-" + email, email=email.upper(), email_verified=True,
                                              name=None), now)
    assert (user.email, user.role, user.display_name, user.status) == (email, "contributor", email.split("@")[0],
                                                                       "active")
    assert user.last_login_at == now
    link = (await db_session.execute(select(UserIdentity).where(UserIdentity.subject == "s-" + email))).scalar_one()
    assert (link.provider, link.user_id) == ("google", user.id)
    claimed = (await db_session.execute(select(Invite).where(Invite.id == invite.id))).scalar_one()
    assert claimed.claimed_at == now and claimed.claimed_by == user.id
    assert await repo.find_open_invite(email) is None

    later = now + timedelta(hours=1)
    again = await sign_in(repo, GoogleIdentity(subject="s-" + email, email="changed@example.invalid",
                                               email_verified=True, name="x"), later)
    assert again.id == user.id and again.last_login_at == later


async def test_repository_invite_and_admin_queries(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    email = _email()
    expired = await repo.create_invite(email, "user", now - timedelta(seconds=1))
    assert await repo.lock_open_invite(email, now) is None
    assert (await repo.find_open_invite(email)).id == expired.id          # open (unclaimed, unrevoked) though expired
    await repo.revoke_invite(expired, now)
    assert await repo.find_open_invite(email) is None

    await repo.create_user(_email(), "Admin", "admin")
    assert await repo.has_admin() is True


async def test_invite_for_an_existing_admin_email_is_refused(db_session):
    """Ruling R11 on real SQL: no identity row, invite still open, the admin's links unchanged."""
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    email = _email()
    admin = await repo.create_user(email, "Admin", "admin")
    await repo.link_identity("google", "admin-sub-" + email, admin.id)
    invite = await repo.create_invite(email, "user", now + timedelta(days=1))

    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, GoogleIdentity(subject="other-sub-" + email, email=email, email_verified=True, name="X"),
                      now)
    assert refused.value.outcome == "not_invited"
    links = (await db_session.execute(
        select(UserIdentity.subject).where(UserIdentity.user_id == admin.id))).scalars().all()
    assert links == ["admin-sub-" + email]
    assert (await db_session.execute(
        select(UserIdentity).where(UserIdentity.subject == "other-sub-" + email))).scalar_one_or_none() is None
    assert (await repo.find_open_invite(email)).id == invite.id
    assert admin.last_login_at is None


async def test_bootstrap_on_a_real_database(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    if await repo.has_admin():
        pytest.skip("test database already holds an admin")
    email = _email()
    assert await ensure_bootstrap_invite(repo, email, now) is True
    invite = await repo.find_open_invite(email)
    assert (invite.role, invite.created_by) == ("admin", None)
    assert await ensure_bootstrap_invite(repo, email, now) is False


async def test_concurrent_claim_creates_one_user(db_engine):
    """Two first sign-ins for the same invite at once (double click, two devices): one user row, no error other than
    the generic refusal; the loser either signs in as the same user or is refused."""
    email = _email()
    now = datetime.now(timezone.utc)
    async with AsyncSession(db_engine, expire_on_commit=False) as setup:
        setup.add(Invite(email=email, role="user", expires_at=now + timedelta(days=1)))
        await setup.commit()

    ident = GoogleIdentity(subject="race-" + email, email=email, email_verified=True, name="Racer")
    first_locked = asyncio.Event()

    async def attempt(hold: bool):
        async with AsyncSession(db_engine, expire_on_commit=False) as session:
            repo = AuthRepository(session)
            try:
                if hold:
                    # take the lock first and keep the transaction open a moment, so the other one has to wait on it
                    await repo.lock_open_invite(email, now)
                    first_locked.set()
                    await asyncio.sleep(0.5)
                else:
                    await first_locked.wait()
                user = await sign_in(repo, ident, now)
                await session.commit()
                return ("ok", user.id)
            except SigninRefused as refused:
                await session.rollback()
                return ("refused", refused.outcome)

    try:
        results = await asyncio.gather(attempt(True), attempt(False))
        async with AsyncSession(db_engine) as check:
            count = (await check.execute(select(func.count()).select_from(User).where(User.email == email))).scalar()
            user_id = (await check.execute(select(User.id).where(User.email == email))).scalar_one()
        assert count == 1
        for outcome, value in results:
            assert (outcome, value) == ("ok", user_id) or (outcome, value) == ("refused", "not_invited"), results
        assert results[0] == ("ok", user_id)
    finally:
        async with AsyncSession(db_engine) as cleanup:
            ids = select(User.id).where(User.email == email).scalar_subquery()
            await cleanup.execute(delete(Invite).where(Invite.email == email))
            await cleanup.execute(delete(UserIdentity).where(UserIdentity.user_id.in_(ids)))
            await cleanup.execute(delete(User).where(User.email == email))
            await cleanup.commit()


async def test_concurrent_claim_without_staging(db_engine):
    """Plain race with no forced ordering, repeated: never two users, never an unexpected error."""
    for _ in range(5):
        email = _email()
        now = datetime.now(timezone.utc)
        async with AsyncSession(db_engine) as setup:
            setup.add(Invite(email=email, role="user", expires_at=now + timedelta(days=1)))
            await setup.commit()
        ident = GoogleIdentity(subject="race2-" + email, email=email, email_verified=True, name=None)

        async def attempt():
            async with AsyncSession(db_engine, expire_on_commit=False) as session:
                try:
                    user = await sign_in(AuthRepository(session), ident, now)
                    await session.commit()
                    return user.id
                except SigninRefused as refused:
                    await session.rollback()
                    return refused.outcome

        try:
            results = await asyncio.gather(attempt(), attempt())
            async with AsyncSession(db_engine) as check:
                ids = (await check.execute(select(User.id).where(User.email == email))).scalars().all()
            assert len(ids) == 1
            assert all(r in (ids[0], "not_invited") for r in results), results
        finally:
            async with AsyncSession(db_engine) as cleanup:
                sub = select(User.id).where(User.email == email).scalar_subquery()
                await cleanup.execute(delete(Invite).where(Invite.email == email))
                await cleanup.execute(delete(UserIdentity).where(UserIdentity.user_id.in_(sub)))
                await cleanup.execute(delete(User).where(User.email == email))
                await cleanup.commit()
