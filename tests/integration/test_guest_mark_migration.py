"""The guest access migration (#342): the `guest` column of search_history and meme_impressions, downgrade/upgrade round
trip, single head."""
import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

ROOT = Path(__file__).resolve().parents[2]
REVISION = "b3e8d1a6c927"
MIGRATION = ROOT / "Storage" / "alembic" / "versions" / f"{REVISION}_add_guest_mark.py"
TABLES = ("search_history", "meme_impressions")


def _load():
    spec = importlib.util.spec_from_file_location("migration_guest_mark", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _guest_columns(connection):
    """{table: (type, nullable, server default)} of the `guest` column; a table without it is left out."""
    inspector = inspect(connection)
    return {table: (str(c["type"]), c["nullable"], c["default"])
            for table in TABLES for c in inspector.get_columns(table) if c["name"] == "guest"}


def test_guest_mark_migration_is_the_single_head():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    assert list(ScriptDirectory.from_config(config).get_heads()) == [REVISION]
    assert _load().down_revision == "a7c3e1f9b2d4"


@pytest.mark.asyncio(loop_scope="session")
async def test_guest_mark_migration_round_trip(db_engine):
    module = _load()
    expected = {table: ("BOOLEAN", False, "false") for table in TABLES}
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            assert await connection.run_sync(_guest_columns) == expected      # as the models create it
            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_guest_columns) == {}
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_guest_columns) == expected
        finally:
            await transaction.rollback()


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
async def test_guest_mark_migration_gives_up_on_a_held_lock(db_engine, direction):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            if direction == "upgrade":      # start from a database without the column
                await connection.run_sync(lambda sync: _run(sync, module.downgrade))
                await connection.execute(text("SET LOCAL lock_timeout = 0"))
            await connection.run_sync(lambda sync: _run(sync, getattr(module, direction)))
            assert (await connection.execute(text("SHOW lock_timeout"))).scalar_one() == "5s"
        finally:
            await transaction.rollback()
