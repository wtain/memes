"""Concept looks tables (stage 1): migration round trip against the models and the constraints."""
import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[2]
REVISION = "a7c3e1f9b2d4"
MIGRATION = ROOT / "Storage" / "alembic" / "versions" / f"{REVISION}_concept_looks.py"
TABLES = ["look_concepts", "concept_looks", "concept_decisions", "concept_members", "look_suggestions",
          "look_suggestion_images"]


def _load():
    spec = importlib.util.spec_from_file_location("migration_concept_looks", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _shape(connection):
    inspector = inspect(connection)
    present = [t for t in TABLES if t in inspector.get_table_names()]
    return {
        t: (
            {c["name"]: c["nullable"] for c in inspector.get_columns(t)},
            tuple(inspector.get_pk_constraint(t)["constrained_columns"]),
            sorted(c["name"] for c in inspector.get_check_constraints(t)),
            sorted((tuple(f["constrained_columns"]), f["referred_table"], f["options"].get("ondelete"))
                   for f in inspector.get_foreign_keys(t)),
            sorted(i["name"] for i in inspector.get_indexes(t)),
        )
        for t in present
    }


def test_the_migration_is_in_the_chain_on_top_of_contribution_decisions():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert REVISION in {r.revision for r in script.walk_revisions()}
    assert len(script.get_heads()) == 1  # the head itself is asserted by the newest migration's test
    assert _load().down_revision == "f5c8a2d9e316"


@pytest.mark.asyncio(loop_scope="session")
async def test_concept_looks_migration_round_trip_and_constraints(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            model = await connection.run_sync(_shape)
            assert sorted(model) == sorted(TABLES)
            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_shape) == {}
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_shape) == model, "the migration and the models disagree"

            async def must_fail(sql):
                savepoint = await connection.begin_nested()
                with pytest.raises(IntegrityError):
                    await connection.execute(text(sql))
                await savepoint.rollback()

            await connection.execute(text("INSERT INTO look_concepts (id, kind, name) VALUES (901, 'subject', 'Cats')"))
            await must_fail("INSERT INTO look_concepts (kind, name) VALUES ('subject', 'cATS')")
            await connection.execute(text("INSERT INTO look_concepts (id, kind, name) VALUES (902, 'template', 'Cats')"))
            await must_fail("INSERT INTO look_concepts (kind, name) VALUES ('theme', 'work')")
            centre = "'[" + ",".join(["0.1"] * 512) + "]'"
            await must_fail("INSERT INTO concept_looks (concept_id, centre, sure_max, possible_max) "
                            f"VALUES (901, {centre}, 0.2, 0.1)")
            await connection.execute(text("INSERT INTO concept_looks (concept_id, centre, sure_max, possible_max) "
                                          f"VALUES (901, {centre}, NULL, 0.12)"))
        finally:
            await transaction.rollback()
