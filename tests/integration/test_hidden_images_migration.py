"""The hidden memes migration (#343): the `hidden_images` table, downgrade/upgrade round trip, single head."""
import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

ROOT = Path(__file__).resolve().parents[2]
REVISION = "c9d4f2a7b1e5"
MIGRATION = ROOT / "Storage" / "alembic" / "versions" / f"{REVISION}_add_hidden_images.py"
TABLE = "hidden_images"


def _load():
    spec = importlib.util.spec_from_file_location("migration_hidden_images", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _shape(connection):
    """Columns, primary key and indexes of the table as the database reports them; None without the table."""
    inspector = inspect(connection)
    if not inspector.has_table(TABLE):
        return None
    columns = {c["name"]: (str(c["type"]), c["nullable"], c["default"]) for c in inspector.get_columns(TABLE)}
    indexes = {i["name"]: (i["column_names"], i["unique"], i.get("dialect_options", {}).get("postgresql_where"))
               for i in inspector.get_indexes(TABLE)}
    return columns, inspector.get_pk_constraint(TABLE)["constrained_columns"], indexes, inspector.get_foreign_keys(TABLE)


def test_hidden_images_migration_is_the_single_head():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    assert list(ScriptDirectory.from_config(config).get_heads()) == [REVISION]
    assert _load().down_revision == "b3e8d1a6c927"


@pytest.mark.asyncio(loop_scope="session")
async def test_hidden_images_migration_round_trip(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            modelled = await connection.run_sync(_shape)          # as the models create it
            columns, pk, indexes, foreign_keys = modelled
            assert list(columns) == ["id", "image_id", "hidden_at", "hidden_by", "note", "unhidden_at", "unhidden_by"]
            assert columns["note"][:2] == ("VARCHAR(500)", True)
            assert pk == ["id"] and foreign_keys == []
            assert indexes["uq_hidden_images_open"][:2] == (["image_id"], True)
            assert "unhidden_at IS NULL" in indexes["uq_hidden_images_open"][2]
            assert indexes["ix_hidden_images_hidden_at"][:2] == (["hidden_at", "id"], False)
            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_shape) is None
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_shape) == modelled
        finally:
            await transaction.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_hidden_images_migration_sets_a_lock_timeout(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            await connection.execute(text("SET LOCAL lock_timeout = 0"))
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert (await connection.execute(text("SHOW lock_timeout"))).scalar_one() == "5s"
        finally:
            await transaction.rollback()
