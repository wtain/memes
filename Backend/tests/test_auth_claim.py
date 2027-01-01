"""Invite claim and bootstrap admin (auth A1, Task 4), against an in-memory repository.

The real SQL (row lock on the invite, two racing claims) is covered by tests/integration/test_auth_claim.py.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Backend.app.auth import bootstrap
from Backend.app.auth.bootstrap import ensure_bootstrap_invite, require_auth_secrets
from Backend.app.auth.claim import (NOT_INVITED_MESSAGE, REFUSED_MESSAGE, SigninRefused, refusal_code, refusal_message,
                                    sign_in)
from Backend.app.auth.google import GoogleIdentity

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
# Default invite expiry for tests that run on the real clock (test_auth_endpoints); a fixed offset from NOW expired for real on 2026-12-18.
FAR_FUTURE = datetime(2100, 1, 1, tzinfo=timezone.utc)


class FakeAuthRepository:
    """In-memory stand-in for the identity/invite/user methods of AuthRepository."""

    def __init__(self):
        self.users: list[SimpleNamespace] = []
        self.identities: dict[tuple[str, str], uuid.UUID] = {}
        self.invites: list[SimpleNamespace] = []
        self.locked: list[str] = []

    # helpers for the tests
    def add_user(self, email, role="user", status="active", display_name="Someone"):
        user = SimpleNamespace(id=uuid.uuid4(), email=email, role=role, status=status, display_name=display_name,
                               last_login_at=None)
        self.users.append(user)
        return user

    def add_invite(self, email, role="user", expires_at=FAR_FUTURE, claimed_at=None, revoked_at=None,
                   created_by=None):
        invite = SimpleNamespace(id=uuid.uuid4(), email=email, role=role, expires_at=expires_at, claimed_at=claimed_at,
                                 claimed_by=None, revoked_at=revoked_at, created_by=created_by)
        self.invites.append(invite)
        return invite

    def _user(self, user_id):
        return next(u for u in self.users if u.id == user_id)

    # repository interface
    async def find_user_by_identity(self, provider, subject):
        user_id = self.identities.get((provider, subject))
        return self._user(user_id) if user_id else None

    async def find_user_by_email(self, email):
        return next((u for u in self.users if u.email == email), None)

    async def lock_open_invite(self, email, now):
        self.locked.append(email)
        return next((i for i in self.invites if i.email == email and i.claimed_at is None and i.revoked_at is None
                     and i.expires_at > now), None)

    async def find_open_invite(self, email):
        return next((i for i in self.invites if i.email == email and i.claimed_at is None and i.revoked_at is None),
                    None)

    async def create_user(self, email, display_name, role):
        return self.add_user(email, role=role, display_name=display_name)

    async def link_identity(self, provider, subject, user_id):
        self.identities[(provider, subject)] = user_id

    async def claim_invite(self, invite, user_id, now):
        invite.claimed_at, invite.claimed_by = now, user_id

    async def record_login(self, user, now):
        user.last_login_at = now

    async def has_admin(self):
        return any(u.role == "admin" for u in self.users)

    async def create_invite(self, email, role, expires_at, created_by=None):
        return self.add_invite(email, role=role, expires_at=expires_at, created_by=created_by)

    async def revoke_invite(self, invite, now):
        invite.revoked_at = now


def _ident(sub="sub-1", email="friend@gmail.com", verified=True, name="Friend Person"):
    return GoogleIdentity(subject=sub, email=email, email_verified=verified, name=name)


@pytest.mark.parametrize("outcome, code", [
    ("not_invited", "not_invited"), ("disabled", "not_invited"), ("invalid_token", "refused"),
    ("unverified_email", "refused"), ("other", "refused"),
])
def test_refusal_code_and_message(outcome, code):
    message = NOT_INVITED_MESSAGE if code == "not_invited" else REFUSED_MESSAGE
    assert NOT_INVITED_MESSAGE == "This account is not invited." and REFUSED_MESSAGE == "Sign-in was refused."
    assert refusal_code(outcome) == code and refusal_message(outcome) == message


async def test_linked_identity_signs_in():
    repo = FakeAuthRepository()
    user = repo.add_user("friend@gmail.com", role="contributor")
    repo.identities[("google", "sub-1")] = user.id
    result = await sign_in(repo, _ident(), NOW)
    assert result is user and user.last_login_at == NOW
    assert repo.locked == []           # no invite lookup for a linked identity


async def test_claim_matches_normalised_email():
    repo = FakeAuthRepository()
    invite = repo.add_invite(" Friend@Gmail.com ".strip().lower(), role="contributor")
    result = await sign_in(repo, _ident(email=" Friend@GMAIL.com "), NOW)
    assert result.email == "friend@gmail.com" and result.role == "contributor"
    assert result.display_name == "Friend Person" and result.last_login_at == NOW
    assert repo.identities[("google", "sub-1")] == result.id
    assert invite.claimed_at == NOW and invite.claimed_by == result.id
    assert repo.locked == ["friend@gmail.com"]


async def test_display_name_falls_back_to_local_part():
    repo = FakeAuthRepository()
    repo.add_invite("friend@gmail.com")
    for name in (None, "   "):
        repo.users.clear()
        repo.identities.clear()
        repo.invites[0].claimed_at = None
        result = await sign_in(repo, _ident(name=name), NOW)
        assert result.display_name == "friend"


async def test_expired_invite_refused():
    repo = FakeAuthRepository()
    repo.add_invite("friend@gmail.com", expires_at=NOW)
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(), NOW)
    assert refused.value.outcome == "not_invited" and repo.users == []


async def test_revoked_invite_refused():
    repo = FakeAuthRepository()
    repo.add_invite("friend@gmail.com", revoked_at=NOW - timedelta(hours=1))
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(), NOW)
    assert refused.value.outcome == "not_invited" and repo.users == []


async def test_claimed_invite_is_not_reusable_by_another_account():
    repo = FakeAuthRepository()
    repo.add_invite("friend@gmail.com")
    await sign_in(repo, _ident(sub="sub-1"), NOW)
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(sub="sub-2"), NOW)
    assert refused.value.outcome == "not_invited" and len(repo.users) == 1


async def test_disabled_linked_user_refused():
    repo = FakeAuthRepository()
    user = repo.add_user("friend@gmail.com", status="disabled")
    repo.identities[("google", "sub-1")] = user.id
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(), NOW)
    assert refused.value.outcome == "disabled" and user.last_login_at is None
    assert str(refused.value) == NOT_INVITED_MESSAGE


async def test_not_invited_refused():
    repo = FakeAuthRepository()
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(), NOW)
    assert refused.value.outcome == "not_invited" and repo.users == []


async def test_unverified_email_refused_even_when_linked():
    repo = FakeAuthRepository()
    user = repo.add_user("friend@gmail.com")
    repo.identities[("google", "sub-1")] = user.id
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(verified=False), NOW)
    assert refused.value.outcome == "unverified_email" and user.last_login_at is None


async def test_email_change_at_provider_keeps_link():
    repo = FakeAuthRepository()
    user = repo.add_user("friend@gmail.com")
    repo.identities[("google", "sub-1")] = user.id
    result = await sign_in(repo, _ident(email="renamed@gmail.com"), NOW)
    assert result is user and user.email == "friend@gmail.com" and len(repo.users) == 1


@pytest.mark.parametrize("status", ["active", "disabled"])
async def test_invite_never_links_to_an_existing_user(status):
    """Ruling R11: an invite for an email that already has a users row is refused (generic), whatever its status."""
    repo = FakeAuthRepository()
    user = repo.add_user("friend@gmail.com", role="user", status=status)
    repo.identities[("google", "old-sub")] = user.id
    invite = repo.add_invite("friend@gmail.com", role="admin")
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(sub="new-sub"), NOW)
    assert refused.value.outcome == "not_invited" and str(refused.value) == NOT_INVITED_MESSAGE
    assert invite.claimed_at is None and invite.claimed_by is None
    assert ("google", "new-sub") not in repo.identities and user.last_login_at is None
    assert user.role == "user" and len(repo.users) == 1


async def test_user_invite_for_an_existing_admin_email_is_refused():
    repo = FakeAuthRepository()
    admin = repo.add_user("owner@gmail.com", role="admin")
    repo.identities[("google", "admin-sub")] = admin.id
    invite = repo.add_invite("owner@gmail.com", role="user")
    with pytest.raises(SigninRefused) as refused:
        await sign_in(repo, _ident(sub="attacker-sub", email="Owner@Gmail.com"), NOW)
    assert refused.value.outcome == "not_invited"
    assert repo.identities == {("google", "admin-sub"): admin.id}
    assert invite.claimed_at is None and invite.revoked_at is None
    assert admin.role == "admin" and admin.last_login_at is None and len(repo.users) == 1


# bootstrap admin

async def test_bootstrap_creates_one_admin_invite():
    repo = FakeAuthRepository()
    assert await ensure_bootstrap_invite(repo, "  Owner@Gmail.com ", NOW) is True
    assert len(repo.invites) == 1
    invite = repo.invites[0]
    assert (invite.email, invite.role, invite.created_by) == ("owner@gmail.com", "admin", None)
    assert invite.expires_at == NOW + timedelta(days=14)
    assert await ensure_bootstrap_invite(repo, "owner@gmail.com", NOW) is False      # an open invite exists
    assert len(repo.invites) == 1


async def test_bootstrap_replaces_an_expired_open_invite():
    repo = FakeAuthRepository()
    old = repo.add_invite("owner@gmail.com", role="admin", expires_at=NOW - timedelta(days=1))
    assert await ensure_bootstrap_invite(repo, "owner@gmail.com", NOW) is True
    assert old.revoked_at == NOW
    assert [i for i in repo.invites if i.revoked_at is None][0].expires_at == NOW + timedelta(days=14)


async def test_bootstrap_replaces_an_open_non_admin_invite():
    """Ruling R12: an unexpired open invite of another role for the bootstrap email is revoked and replaced."""
    repo = FakeAuthRepository()
    old = repo.add_invite("owner@gmail.com", role="user")
    assert await ensure_bootstrap_invite(repo, "owner@gmail.com", NOW) is True
    assert old.revoked_at == NOW
    open_invites = [i for i in repo.invites if i.revoked_at is None and i.claimed_at is None]
    assert [(i.role, i.created_by) for i in open_invites] == [("admin", None)]


async def test_bootstrap_noop_when_an_admin_exists():
    repo = FakeAuthRepository()
    repo.add_user("someone@gmail.com", role="admin")
    assert await ensure_bootstrap_invite(repo, "owner@gmail.com", NOW) is False
    assert repo.invites == []


@pytest.mark.parametrize("email", [None, "", "   "])
async def test_bootstrap_noop_when_unset(email):
    repo = FakeAuthRepository()
    assert await ensure_bootstrap_invite(repo, email, NOW) is False
    assert repo.invites == []


async def test_bootstrapped_owner_becomes_admin():
    repo = FakeAuthRepository()
    await ensure_bootstrap_invite(repo, "owner@gmail.com", NOW)
    user = await sign_in(repo, _ident(email="Owner@gmail.com"), NOW + timedelta(minutes=1))
    assert user.role == "admin"


# startup secrets

GOOD = {"GOOGLE_OAUTH_CLIENT_ID": "id", "GOOGLE_OAUTH_CLIENT_SECRET": "secret", "AUTH_STATE_SECRET": "s" * 32}


def test_secrets_present():
    require_auth_secrets(GOOD)


def test_secrets_present_log_nothing(caplog):
    caplog.set_level("DEBUG")
    require_auth_secrets(GOOD)
    assert "not-configured" not in caplog.text


@pytest.mark.parametrize("key", ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"])
def test_staging_placeholder_starts_with_one_fixed_warning(caplog, key):
    """The staging placeholder passes the startup check (the stack must come up) but is logged once, with a fixed line."""
    caplog.set_level("DEBUG")
    require_auth_secrets({**GOOD, key: "not-configured"})
    records = [r for r in caplog.records if "not-configured" in r.getMessage()]
    assert len(records) == 1 and records[0].levelname == "WARNING"
    assert "s" * 32 not in caplog.text


@pytest.mark.parametrize("missing", sorted(GOOD))
def test_secret_missing_or_blank_stops_startup(missing):
    for value in (None, "", "  "):
        environ = dict(GOOD)
        if value is None:
            del environ[missing]
        else:
            environ[missing] = value
        with pytest.raises(RuntimeError) as raised:
            require_auth_secrets(environ)
        assert missing in str(raised.value)


def test_short_state_secret_stops_startup():
    with pytest.raises(RuntimeError) as raised:
        require_auth_secrets({**GOOD, "AUTH_STATE_SECRET": "x" * 31})
    assert "AUTH_STATE_SECRET" in str(raised.value) and "x" * 31 not in str(raised.value)


async def test_bootstrap_at_startup_commits_and_logs_no_email(caplog):
    repo = FakeAuthRepository()
    events = []

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    caplog.set_level("INFO")
    created = await bootstrap.bootstrap_at_startup(FakeSession, "owner.distinctive@gmail.com", NOW,
                                                   repo_factory=lambda _s: repo)
    assert created is True and events == ["commit"] and len(repo.invites) == 1
    assert "distinctive" not in caplog.text and "bootstrap" in caplog.text
