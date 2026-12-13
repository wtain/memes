"""PeopleService (auth A2, Task 2) against an in-memory repository: audit rows, the self and last-admin rules, invites."""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Backend.app.auth.roles import Caller, Role
from Backend.app.services.people_service import PeopleError, PeopleService

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


class FakeRepo:
    """The AuthRepository methods PeopleService uses, over lists."""

    def __init__(self):
        self.users, self.invites, self.audit, self.sessions = [], [], [], {}

    def add_user(self, role="user", status="active", email=None):
        u = SimpleNamespace(id=uuid.uuid4(), email=email or f"{uuid.uuid4().hex[:8]}@example.invalid",
                            display_name="Someone", role=role, status=status, created_at=NOW, last_login_at=None)
        self.users.append(u)
        self.sessions[u.id] = 2
        return u

    async def list_users(self):
        return list(self.users)

    async def list_invites(self):
        return list(self.invites)

    async def get_user(self, user_id):
        return next((u for u in self.users if u.id == user_id), None)

    async def get_invite_for_update(self, invite_id):
        return next((i for i in self.invites if i.id == invite_id), None)

    async def get_invite(self, invite_id):
        return next((i for i in self.invites if i.id == invite_id), None)

    async def lock_active_admins(self):
        self.lock_calls = getattr(self, 'lock_calls', 0) + 1
        return sorted((u for u in self.users if u.role == "admin" and u.status == "active"), key=lambda u: u.id)

    async def set_role(self, user, role):
        user.role = role

    async def set_status(self, user, status):
        user.status = status

    async def find_user_by_email(self, email):
        return next((u for u in self.users if u.email == email), None)

    async def find_open_invite(self, email):
        return next((i for i in self.invites if i.email == email and i.claimed_at is None and i.revoked_at is None), None)

    async def try_create_invite(self, email, role, expires_at, created_by):
        inv = SimpleNamespace(id=uuid.uuid4(), email=email, role=role, created_by=created_by, created_at=NOW,
                              expires_at=expires_at, claimed_at=None, claimed_by=None, revoked_at=None)
        self.invites.append(inv)
        return inv

    async def revoke_invite(self, invite, now):
        invite.revoked_at = now

    async def revoke_all_for_user(self, user_id, now):
        n, self.sessions[user_id] = self.sessions.get(user_id, 0), 0
        return n

    async def add_audit(self, actor_id, action, target_id, detail):
        self.audit.append(SimpleNamespace(actor_user_id=actor_id, action=action, target_user_id=target_id, detail=detail))


def caller(user):
    return Caller(user_id=user.id, role=Role.ADMIN, display_name="Admin")


@pytest.fixture
def world():
    repo = FakeRepo()
    admin = repo.add_user("admin", email="boss@example.invalid")
    return repo, PeopleService(repo), admin


def no_at(repo):
    for row in repo.audit:
        assert "@" not in repr(vars(row))


async def test_every_action_writes_exactly_one_audit_row_without_email(world):
    repo, svc, admin = world
    actor = caller(admin)
    target = repo.add_user("user")
    inv = await svc.create_invite(actor, NOW, "Friend@Example.invalid ", "contributor")
    await svc.revoke_invite(actor, NOW, inv.id)
    await svc.change_role(actor, NOW, target.id, "contributor")
    await svc.revoke_sessions(actor, NOW, target.id)
    await svc.disable(actor, NOW, target.id)
    await svc.enable(actor, NOW, target.id)
    assert [a.action for a in repo.audit] == ["invite_created", "invite_revoked", "role_changed", "sessions_revoked",
                                              "user_disabled", "user_enabled"]
    assert repo.audit[0].detail == "contributor" and repo.audit[2].detail == "contributor"
    assert all(a.actor_user_id == admin.id for a in repo.audit)
    no_at(repo)


async def test_self_refused_for_demote_and_disable(world):
    repo, svc, admin = world
    repo.add_user("admin")
    for call in (svc.change_role(caller(admin), NOW, admin.id, "user"), svc.disable(caller(admin), NOW, admin.id)):
        with pytest.raises(PeopleError) as e:
            await call
        assert e.value.code == "self"
    assert admin.role == "admin" and admin.status == "active" and repo.audit == []


async def test_last_admin_cannot_be_demoted_or_disabled(world):
    repo, svc, admin = world
    ghost = Caller(user_id=uuid.uuid4(), role=Role.ADMIN, display_name="x")  # e.g. already demoted by a concurrent request
    for call in (svc.change_role(ghost, NOW, admin.id, "user"), svc.disable(ghost, NOW, admin.id)):
        with pytest.raises(PeopleError) as e:
            await call
        assert e.value.code == "last_admin"
    assert admin.role == "admin" and repo.audit == []


async def test_second_admin_can_be_demoted_and_disabled(world):
    repo, svc, admin = world
    other = repo.add_user("admin")
    await svc.change_role(caller(admin), NOW, other.id, "user")
    assert other.role == "user"
    other2 = repo.add_user("admin")
    await svc.disable(caller(admin), NOW, other2.id)
    assert other2.status == "disabled"


async def test_bad_role_and_not_found(world):
    repo, svc, admin = world
    target = repo.add_user()
    with pytest.raises(PeopleError) as e:
        await svc.change_role(caller(admin), NOW, target.id, "root")
    assert e.value.code == "bad_role"
    with pytest.raises(PeopleError) as e:
        await svc.create_invite(caller(admin), NOW, "a@b.invalid", "owner")
    assert e.value.code == "bad_role"
    with pytest.raises(PeopleError) as e:
        await svc.disable(caller(admin), NOW, uuid.uuid4())
    assert e.value.code == "not_found"
    with pytest.raises(PeopleError) as e:
        await svc.revoke_invite(caller(admin), NOW, uuid.uuid4())
    assert e.value.code == "not_found"
    assert repo.audit == []


async def test_invite_exists_and_expired_invite_is_replaced(world):
    repo, svc, admin = world
    first = await svc.create_invite(caller(admin), NOW, "x@example.invalid", "user")
    assert first.email == "x@example.invalid" and first.expires_at == NOW + timedelta(days=14)
    with pytest.raises(PeopleError) as e:
        await svc.create_invite(caller(admin), NOW, " X@example.invalid", "admin")
    assert e.value.code == "invite_exists"
    later = NOW + timedelta(days=15)
    again = await svc.create_invite(caller(admin), later, "x@example.invalid", "user")
    assert again.id != first.id and repo.invites[0].revoked_at == later


async def test_invite_states(world):
    repo, svc, admin = world
    await svc.create_invite(caller(admin), NOW, "a@example.invalid", "user")
    b = await svc.create_invite(caller(admin), NOW, "b@example.invalid", "user")
    await svc.create_invite(caller(admin), NOW, "c@example.invalid", "user")
    await svc.create_invite(caller(admin), NOW, "d@example.invalid", "user")
    await svc.revoke_invite(caller(admin), NOW, b.id)
    repo.invites[2].claimed_at = NOW
    repo.invites[3].expires_at = NOW - timedelta(seconds=1)
    states = {i.email: i.state for i in await svc.list_invites(NOW)}
    assert states == {"a@example.invalid": "open", "b@example.invalid": "revoked", "c@example.invalid": "claimed",
                      "d@example.invalid": "expired"}


async def test_disable_revokes_sessions_and_enable_restores_none(world):
    repo, svc, admin = world
    target = repo.add_user()
    await svc.disable(caller(admin), NOW, target.id)
    assert repo.sessions[target.id] == 0
    await svc.enable(caller(admin), NOW, target.id)
    assert repo.sessions[target.id] == 0 and target.status == "active"


async def test_revoke_sessions_returns_count(world):
    repo, svc, admin = world
    target = repo.add_user()
    assert await svc.revoke_sessions(caller(admin), NOW, target.id) == 2


async def test_bad_email_refused(world):
    repo, svc, admin = world
    for bad in ("", "no-at", "a@b c"):
        with pytest.raises(PeopleError) as e:
            await svc.create_invite(caller(admin), NOW, bad, "user")
        assert e.value.code == "bad_email"


async def test_claimed_invite_is_not_revoked_or_audited(world):
    repo, svc, admin = world
    inv = await svc.create_invite(caller(admin), NOW, "late@example.invalid", "user")
    next(i for i in repo.invites if i.id == inv.id).claimed_at = NOW  # a claim committed first
    before = len(repo.audit)
    with pytest.raises(PeopleError) as e:
        await svc.revoke_invite(caller(admin), NOW, inv.id)
    assert e.value.code == "not_found"
    assert next(i for i in repo.invites if i.id == inv.id).revoked_at is None
    assert len(repo.audit) == before


async def test_disable_of_a_disabled_user_is_a_no_op(world):
    repo, svc, admin = world
    target = repo.add_user("user", status="disabled")
    await svc.disable(caller(admin), NOW, target.id)
    assert repo.audit == [] and getattr(repo, "lock_calls", 0) == 0
    assert repo.sessions[target.id] == 2  # nothing revoked either


async def test_disable_of_self_is_refused_even_when_already_disabled(world):
    repo, svc, admin = world
    admin.status = "disabled"
    with pytest.raises(PeopleError) as e:
        await svc.disable(caller(admin), NOW, admin.id)
    assert e.value.code == "self"


async def test_enable_of_an_active_user_is_a_no_op(world):
    repo, svc, admin = world
    target = repo.add_user("user")
    await svc.enable(caller(admin), NOW, target.id)
    assert repo.audit == []


async def test_no_op_disable_and_enable_do_not_count_a_metric(world, monkeypatch):
    from Backend.app import observability
    calls = []
    monkeypatch.setattr(observability, "enabled", lambda: True)
    import Backend.app.observability.metrics as metrics
    monkeypatch.setattr(metrics, "record_people_action", lambda action: calls.append(action))
    repo, svc, admin = world
    off = repo.add_user("user", status="disabled")
    on = repo.add_user("user")
    await svc.disable(caller(admin), NOW, off.id)
    await svc.enable(caller(admin), NOW, on.id)
    assert calls == []
