"""An invite created through PeopleService (auth A2) is claimed by A1's sign-in and yields a user with the invited role.
Runs in the rolled-back test session (db_session), so no row outlives the test."""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from Backend.app.auth.claim import sign_in
from Backend.app.auth.google import GoogleIdentity
from Backend.app.auth.roles import Caller, Role
from Backend.app.repositories.auth_repository import AuthRepository
from Backend.app.services.people_service import PeopleService
from Storage.models import AuthAudit, Invite

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_invite_from_people_service_is_claimed_by_sign_in(db_session):
    repo = AuthRepository(db_session)
    now = datetime.now(timezone.utc)
    admin = await repo.create_user(f"{uuid.uuid4().hex}@example.invalid", "Admin", "admin")
    actor = Caller(user_id=admin.id, role=Role.ADMIN, display_name="Admin")
    email = f"{uuid.uuid4().hex}@example.invalid"

    row = await PeopleService(repo).create_invite(actor, now, email.upper(), "contributor")

    user = await sign_in(repo, GoogleIdentity(subject="s-" + email, email=email, email_verified=True, name="New"), now)
    assert (user.email, user.role, user.status) == (email, "contributor", "active")
    invite = (await db_session.execute(select(Invite).where(Invite.id == row.id))).scalar_one()
    assert invite.claimed_by == user.id and invite.claimed_at == now and invite.created_by == admin.id
    audit = (await db_session.execute(select(AuthAudit).where(AuthAudit.actor_user_id == admin.id))).scalars().all()
    assert [a.action for a in audit] == ["invite_created"]
