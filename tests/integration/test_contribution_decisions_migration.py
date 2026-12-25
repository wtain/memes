"""contribution_decisions (auth epic A5): migration round trip against the models, the CHECKs, no foreign key."""
import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[2]
REVISION = "f5c8a2d9e316"
MIGRATION = ROOT / "Storage" / "alembic" / "versions" / f"{REVISION}_contribution_decisions.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_contribution_decisions", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _shape(connection):
    inspector = inspect(connection)
    if "contribution_decisions" not in inspector.get_table_names():
        return None
    columns = {c["name"]: (c["nullable"], getattr(c["type"], "timezone", None)) for c in inspector.get_columns("contribution_decisions")}
    return (columns, tuple(inspector.get_pk_constraint("contribution_decisions")["constrained_columns"]),
            sorted(c["name"] for c in inspector.get_check_constraints("contribution_decisions")),
            inspector.get_foreign_keys("contribution_decisions"))


_INSERT = text(
    "INSERT INTO contribution_decisions (contribution_id, decision, payload_sha256, comment, decided_at) "
    "VALUES (:id, :decision, :sha, :comment, now())"
)


def _row(decision="accepted", comment=None, id_=None):
    return {"id": id_ or uuid.uuid4(), "decision": decision, "sha": "0" * 64, "comment": comment}


async def _must_fail(connection, params):
    savepoint = await connection.begin_nested()
    with pytest.raises(IntegrityError):
        await connection.execute(_INSERT, params)
    await savepoint.rollback()


def test_the_migration_is_the_single_head_on_top_of_contributions():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert len(script.get_heads()) == 1  # the head itself is asserted by the newest migration's test
    assert _load().down_revision == "e4b9c2d7a135"


@pytest.mark.asyncio(loop_scope="session")
async def test_contribution_decisions_migration_round_trip_and_constraints(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            model = await connection.run_sync(_shape)
            assert model is not None
            columns, pk, checks, fks = model
            assert set(columns) == {"contribution_id", "decision", "payload_sha256", "comment", "decided_at"}
            assert columns["comment"][0] is True and columns["decision"][0] is False and columns["payload_sha256"][0] is False
            assert columns["decided_at"] == (False, True)
            assert pk == ("contribution_id",) and fks == []  # dev-origin, shipped by promote: no FK to contributions (other origin)
            assert checks == ["ck_contribution_decisions_comment_len", "ck_contribution_decisions_decision"]

            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_shape) is None
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_shape) == model, "the migration and the models disagree"

            first = _row()
            await connection.execute(_INSERT, first)  # the contribution row does not exist here: no FK
            await connection.execute(_INSERT, _row("rejected", "x" * 300))
            await _must_fail(connection, _row(id_=first["id"]))  # one decision per contribution
            await _must_fail(connection, _row("maybe"))
            await _must_fail(connection, _row("rejected", "x" * 301))
        finally:
            await transaction.rollback()
