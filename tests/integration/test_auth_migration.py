"""The A1 identity migration: shape of the four auth tables, downgrade/upgrade round trip, single head, one open invite per email."""
import importlib.util
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "Storage" / "alembic" / "versions"
REVISION = "c5e8a1f3d920"
MIGRATION = VERSIONS / f"{REVISION}_auth_identity_tables.py"
AUDIT_REVISION = "d3a7f2c9b814"
AUDIT_MIGRATION = VERSIONS / f"{AUDIT_REVISION}_auth_audit.py"
CONTRIBUTIONS_REVISION = "e4b9c2d7a135"
TABLES = ("users", "user_identities", "invites", "auth_sessions")


def _load():
    spec = importlib.util.spec_from_file_location("migration_auth_identity", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_audit():
    spec = importlib.util.spec_from_file_location("migration_auth_audit", AUDIT_MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _shape(connection):
    inspector = inspect(connection)
    if not set(TABLES) <= set(inspector.get_table_names()):
        return None
    columns = {t: {c["name"]: c["nullable"] for c in inspector.get_columns(t)} for t in TABLES}
    tz = {t: {c["name"]: getattr(c["type"], "timezone", None) for c in inspector.get_columns(t)} for t in TABLES}
    indexes = {i["name"]: (tuple(i["column_names"]), bool(i["unique"])) for t in TABLES for i in inspector.get_indexes(t)}
    uniques = {(t, tuple(u["column_names"])) for t in TABLES for u in inspector.get_unique_constraints(t)}
    fks = {(t, tuple(f["constrained_columns"])): (f["referred_table"], f["options"].get("ondelete")) for t in TABLES
           for f in inspector.get_foreign_keys(t)}
    pks = {t: tuple(inspector.get_pk_constraint(t)["constrained_columns"]) for t in TABLES}
    checks = {t: sorted(c["name"] for c in inspector.get_check_constraints(t)) for t in TABLES}
    return columns, tz, indexes, uniques, fks, pks, checks


def test_auth_migration_is_in_the_chain_and_contributions_is_the_single_head():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert REVISION in {r.revision for r in script.walk_revisions()}
    assert CONTRIBUTIONS_REVISION in {r.revision for r in script.walk_revisions()}
    assert len(script.get_heads()) == 1  # the head itself is asserted by the newest migration's test
    assert _load_audit().down_revision == REVISION
    assert _load().down_revision == "b7d2e9a4c316"


@pytest.mark.asyncio(loop_scope="session")
async def test_migration_upgrade_downgrade_round_trip(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            model = await connection.run_sync(_shape)
            assert model is not None
            columns, tz, indexes, uniques, fks, pks, checks = model
            assert set(columns["users"]) == {"id", "email", "display_name", "role", "status", "created_at", "last_login_at"}
            assert columns["users"]["last_login_at"] is True and columns["users"]["email"] is False
            assert set(columns["user_identities"]) == {"provider", "subject", "user_id", "linked_at"}
            assert set(columns["invites"]) == {"id", "email", "role", "created_by", "created_at", "expires_at", "claimed_at",
                                               "claimed_by", "revoked_at"}
            assert columns["invites"]["created_by"] is True and columns["invites"]["expires_at"] is False
            assert set(columns["auth_sessions"]) == {"id", "token_hash", "user_id", "client", "created_at", "last_seen_at",
                                                     "expires_at", "revoked_at"}
            for table in TABLES:  # every datetime is timezone-aware
                assert all(v is not False for v in tz[table].values()), table
            assert tz["auth_sessions"]["expires_at"] is True and tz["users"]["created_at"] is True
            assert pks["user_identities"] == ("provider", "subject")
            assert fks[("user_identities", ("user_id",))] == ("users", "CASCADE")
            assert fks[("auth_sessions", ("user_id",))] == ("users", "CASCADE")
            assert fks[("invites", ("created_by",))][0] == "users" and fks[("invites", ("claimed_by",))][0] == "users"
            assert indexes["ix_invites_one_open_per_email"] == (("email",), True)
            assert indexes["ix_user_identities_user_id"][0] == ("user_id",)
            assert indexes["ix_auth_sessions_user_id"][0] == ("user_id",)
            assert ("users", ("email",)) in uniques and ("auth_sessions", ("token_hash",)) in uniques
            assert checks["users"] == ["ck_users_role", "ck_users_status"]
            assert checks["invites"] == ["ck_invites_role"]
            assert checks["auth_sessions"] == ["ck_auth_sessions_client"]

            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_shape) is None
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            migrated = await connection.run_sync(_shape)
            assert migrated == model, "the migration and the models disagree"
        finally:
            await transaction.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_one_open_invite_per_email(db_engine):
    expires = datetime.now(timezone.utc) + timedelta(days=14)
    insert = text("INSERT INTO invites (id, email, role, expires_at) VALUES (:id, :email, 'user', :exp)")
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            first = uuid.uuid4()
            await connection.execute(insert, {"id": first, "email": "friend@example.com", "exp": expires})
            # another email is independent
            await connection.execute(insert, {"id": uuid.uuid4(), "email": "other@example.com", "exp": expires})
            savepoint = await connection.begin_nested()
            with pytest.raises(IntegrityError):
                await connection.execute(insert, {"id": uuid.uuid4(), "email": "friend@example.com", "exp": expires})
            await savepoint.rollback()
            # once the first is claimed, a new open invite for the same email is allowed
            await connection.execute(text("UPDATE invites SET claimed_at = now() WHERE id = :id"), {"id": first})
            second = uuid.uuid4()
            await connection.execute(insert, {"id": second, "email": "friend@example.com", "exp": expires})
            # and a revoked one frees the slot too
            await connection.execute(text("UPDATE invites SET revoked_at = now() WHERE id = :id"), {"id": second})
            await connection.execute(insert, {"id": uuid.uuid4(), "email": "friend@example.com", "exp": expires})
            # role and status checks
            savepoint = await connection.begin_nested()
            with pytest.raises(IntegrityError):
                await connection.execute(text("INSERT INTO invites (id, email, role, expires_at) VALUES (:id, 'x@example.com', 'root', :exp)"),
                                         {"id": uuid.uuid4(), "exp": expires})
            await savepoint.rollback()
        finally:
            await transaction.rollback()


ACTIONS = ("invite_created", "invite_revoked", "role_changed", "user_disabled", "user_enabled", "sessions_revoked")


def _audit_shape(connection):
    inspector = inspect(connection)
    if "auth_audit" not in inspector.get_table_names():
        return None
    columns = {c["name"]: (c["nullable"], getattr(c["type"], "timezone", None)) for c in inspector.get_columns("auth_audit")}
    indexes = {i["name"]: (tuple(i["column_names"]), bool(i["unique"])) for i in inspector.get_indexes("auth_audit")}
    return (columns, indexes, tuple(inspector.get_pk_constraint("auth_audit")["constrained_columns"]),
            sorted(c["name"] for c in inspector.get_check_constraints("auth_audit")), inspector.get_foreign_keys("auth_audit"))


@pytest.mark.asyncio(loop_scope="session")
async def test_auth_audit_migration_round_trip_and_check(db_engine):
    module = _load_audit()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            model = await connection.run_sync(_audit_shape)
            assert model is not None
            columns, indexes, pk, checks, fks = model
            assert set(columns) == {"id", "actor_user_id", "action", "target_user_id", "detail", "created_at"}
            assert columns["actor_user_id"][0] is True and columns["target_user_id"][0] is True and columns["detail"][0] is True
            assert columns["action"][0] is False and columns["created_at"] == (False, True)
            assert pk == ("id",) and fks == []  # an audit row outlives its users
            assert indexes["ix_auth_audit_created_at"] == (("created_at",), False)
            assert checks == ["ck_auth_audit_action"]

            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_audit_shape) is None
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_audit_shape) == model, "the migration and the models disagree"

            insert = text("INSERT INTO auth_audit (id, action) VALUES (:id, :action)")
            for action in ACTIONS:
                await connection.execute(insert, {"id": uuid.uuid4(), "action": action})
            savepoint = await connection.begin_nested()
            with pytest.raises(IntegrityError):
                await connection.execute(insert, {"id": uuid.uuid4(), "action": "made_up"})
            await savepoint.rollback()
        finally:
            await transaction.rollback()
