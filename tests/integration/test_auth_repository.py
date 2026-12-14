"""AuthRepository sessions on a real database (auth A1, Task 3): create/find/touch/revoke round trip."""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from Backend.app.repositories.auth_repository import AuthRepository
from Storage.models import AuthSession, User

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _user(db, status="active", role="user"):
    user = User(email=f"{uuid.uuid4().hex}@example.invalid", display_name="Someone", role=role, status=status)
    db.add(user)
    await db.flush()
    return user


async def test_create_find_touch_revoke_round_trip(db_session):
    repo = AuthRepository(db_session)
    user = await _user(db_session, role="contributor")
    now = datetime.now(timezone.utc)
    row, token = await repo.create_session(user.id, "web", now + timedelta(days=30))

    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    stored = (await db_session.execute(select(AuthSession.token_hash).where(AuthSession.id == row.id))).scalar_one()
    assert stored == row.token_hash and stored != token
    assert row.created_at is not None and row.last_seen_at is not None and row.revoked_at is None

    found = await repo.find_active_session(row.token_hash, now)
    assert found is not None
    session, found_user = found
    assert session.id == row.id and found_user.id == user.id and found_user.role == "contributor"
    assert await repo.find_active_session(hashlib.sha256(b"other").hexdigest(), now) is None

    later = now + timedelta(hours=2)
    await repo.touch_session(row.id, later, None)
    values = (await db_session.execute(
        select(AuthSession.last_seen_at, AuthSession.expires_at).where(AuthSession.id == row.id))).one()
    assert values.last_seen_at == later and values.expires_at == row.expires_at

    await repo.touch_session(row.id, later, later + timedelta(days=30))
    expires = (await db_session.execute(select(AuthSession.expires_at).where(AuthSession.id == row.id))).scalar_one()
    assert expires == later + timedelta(days=30)

    await repo.revoke_session(row.id, later)
    assert await repo.find_active_session(row.token_hash, later) is None


async def test_touch_leaves_a_revoked_session_alone(db_session):
    repo = AuthRepository(db_session)
    user = await _user(db_session)
    now = datetime.now(timezone.utc)
    row, _token = await repo.create_session(user.id, "web", now + timedelta(days=1))
    before = (await db_session.execute(
        select(AuthSession.last_seen_at, AuthSession.expires_at).where(AuthSession.id == row.id))).one()
    await repo.revoke_session(row.id, now)
    await repo.touch_session(row.id, now + timedelta(hours=2), now + timedelta(days=30))
    after = (await db_session.execute(
        select(AuthSession.last_seen_at, AuthSession.expires_at, AuthSession.revoked_at)
        .where(AuthSession.id == row.id))).one()
    assert (after.last_seen_at, after.expires_at) == (before.last_seen_at, before.expires_at)
    assert after.revoked_at == now


async def test_expired_session_is_not_found(db_session):
    repo = AuthRepository(db_session)
    user = await _user(db_session)
    now = datetime.now(timezone.utc)
    row, _token = await repo.create_session(user.id, "android", now + timedelta(minutes=1))
    assert await repo.find_active_session(row.token_hash, now) is not None
    assert await repo.find_active_session(row.token_hash, now + timedelta(minutes=1)) is None


async def test_disabled_user_session_is_not_found(db_session):
    repo = AuthRepository(db_session)
    user = await _user(db_session)
    now = datetime.now(timezone.utc)
    row, _token = await repo.create_session(user.id, "web", now + timedelta(days=30))
    await db_session.execute(update(User).where(User.id == user.id).values(status="disabled"))
    assert await repo.find_active_session(row.token_hash, now) is None


async def test_revoke_all_for_user(db_session):
    repo = AuthRepository(db_session)
    user, other = await _user(db_session), await _user(db_session)
    now = datetime.now(timezone.utc)
    rows = [(await repo.create_session(user.id, "web", now + timedelta(days=30)))[0] for _ in range(3)]
    other_row, _ = await repo.create_session(other.id, "web", now + timedelta(days=30))
    await repo.revoke_session(rows[0].id, now)

    assert await repo.revoke_all_for_user(user.id, now) == 2
    assert await repo.revoke_all_for_user(user.id, now) == 0
    for row in rows:
        assert await repo.find_active_session(row.token_hash, now) is None
    assert await repo.find_active_session(other_row.token_hash, now) is not None
