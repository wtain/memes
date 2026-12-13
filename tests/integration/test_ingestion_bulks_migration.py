"""Ingestion bulks migration: backfill of ingestion_bulks from batch_runs, the single head, and the real
upgrade -> downgrade -> upgrade through the alembic CLI on a throwaway database."""
import importlib.util
import os
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "Storage" / "alembic" / "versions"
REVISION = "b7d2e9a4c316"
DOWN = "e8b3c6a1d742"
MIGRATION = VERSIONS / f"{REVISION}_ingestion_bulks.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_ingestion_bulks", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _script():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    return ScriptDirectory.from_config(config)


def _head():
    return _script().get_current_head()


def test_ingestion_bulks_migration_is_in_the_single_line_of_history():
    script = _script()
    assert REVISION in {r.revision for r in script.walk_revisions()}
    assert len(script.get_heads()) == 1
    assert _load().down_revision == "e8b3c6a1d742"


@pytest.mark.asyncio(loop_scope="session")
async def test_backfill_creates_one_bulk_per_run_and_per_referenced_run_id(db_engine):
    module = _load()
    runs = {s: uuid.uuid4() for s in ("started", "completed", "aborted", "failed")}
    other = uuid.uuid4()  # a run of another kind that an image references
    no_stage = uuid.uuid4()  # an ingestion run with no stage recorded
    image_ids = [uuid.uuid4() for _ in range(5)]
    refs = [runs["started"], runs["completed"], runs["aborted"], other, None]

    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(text("CREATE SCHEMA scratch_bulks"))
            await connection.execute(text("SET LOCAL search_path TO scratch_bulks"))
            await connection.execute(text(
                "CREATE TABLE batch_runs (run_id uuid PRIMARY KEY, kind text, status text, stage text, "
                "stats json, created_at timestamptz DEFAULT now(), completed_at timestamptz)"))
            await connection.execute(text(
                "CREATE TABLE images (id uuid PRIMARY KEY, ingestion_batch_id uuid)"))
            await connection.execute(text(
                "CREATE TABLE ingestion_bulks (id uuid PRIMARY KEY, name text, status varchar(20) NOT NULL, "
                "stage varchar(50) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), "
                "completed_at timestamptz, merged_into uuid, stats jsonb)"))
            for status, run_id in runs.items():
                await connection.execute(
                    text("INSERT INTO batch_runs (run_id, kind, status, stage, stats) "
                         "VALUES (:r, 'ingestion', :s, 'tier_a', CAST(:st AS json))"),
                    {"r": run_id, "s": status, "st": f'{{"marker": "{status}"}}'})
            # its own stage column is that job's, not a bulk stage: the bulk gets 'promoted'
            await connection.execute(
                text("INSERT INTO batch_runs (run_id, kind, status, stage) "
                     "VALUES (:r, 'ingest_promote', 'completed', 'some_job_step')"),
                {"r": other})
            await connection.execute(
                text("INSERT INTO batch_runs (run_id, kind, status, stage) VALUES (:r, 'ingestion', 'started', NULL)"),
                {"r": no_stage})
            # A run of another kind nobody references must not become a bulk.
            await connection.execute(
                text("INSERT INTO batch_runs (run_id, kind, status) VALUES (:r, 'build_statistics', 'completed')"),
                {"r": uuid.uuid4()})
            for image_id, ref in zip(image_ids, refs):
                await connection.execute(
                    text("INSERT INTO images (id, ingestion_batch_id) VALUES (:i, :b)"), {"i": image_id, "b": ref})

            await connection.execute(text(module.BACKFILL_SQL))

            rows = (await connection.execute(
                text("SELECT id, status, stage, stats, name, merged_into FROM ingestion_bulks"))).all()
            by_id = {row.id: row for row in rows}
            assert set(by_id) == set(runs.values()) | {other, no_stage}
            assert by_id[runs["started"]].status == "open"
            assert by_id[runs["completed"]].status == "completed"
            assert by_id[runs["aborted"]].status == "aborted"
            assert by_id[runs["failed"]].status == "aborted"
            for status, run_id in runs.items():
                assert by_id[run_id].stage == "tier_a"
                assert by_id[run_id].stats == {"marker": status}
            assert by_id[other].stage == "promoted" and by_id[other].stats is None
            assert (by_id[no_stage].status, by_id[no_stage].stage) == ("open", "hash_dedup")
            assert all(row.name is None and row.merged_into is None for row in rows)

            kept = {r.id: r.ingestion_batch_id for r in (await connection.execute(
                text("SELECT id, ingestion_batch_id FROM images"))).all()}
            assert kept == dict(zip(image_ids, refs))
        finally:
            await transaction.rollback()


# -- the real migration functions, through the alembic CLI ----------------------------------------------------

_FK_TARGET_SQL = """
SELECT c.conname, c.confrelid::regclass::text AS target, c.confdeltype AS delete_rule
FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
WHERE c.contype = 'f' AND c.conrelid = 'images'::regclass AND a.attname = 'ingestion_batch_id'
"""


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ROOT / "Storage" / "alembic.ini"), *args],
        cwd=ROOT / "Storage", env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"


def _plain(url: str) -> str:
    return url.replace("postgresql+asyncpg", "postgresql")


async def _fk_targets(conn) -> list[tuple[str, str]]:
    return sorted((r["conname"], r["target"]) for r in await conn.fetch(_FK_TARGET_SQL))


async def _fk_delete_rules(conn) -> list[str]:
    """confdeltype of the images.ingestion_batch_id FK: 'n' = ON DELETE SET NULL, 'a' = NO ACTION."""
    return [bytes(r["delete_rule"]).decode() for r in await conn.fetch(_FK_TARGET_SQL)]


@pytest.mark.asyncio(loop_scope="session")
async def test_real_upgrade_downgrade_upgrade_on_a_scratch_database():
    """Runs this revision's real upgrade() and downgrade() (FK name lookup, drop, re-add, backfill, indexes) through
    alembic's own env.py on a database created for the test: the head schema from the models, stamped, downgraded
    to the previous revision, seeded with pre-migration rows, then upgrade -> downgrade -> upgrade."""
    base_url = os.environ["DATABASE_URL"]
    name = f"ocrdb_mig_{uuid.uuid4().hex[:12]}"
    url = base_url.rsplit("/", 1)[0] + "/" + name
    admin = await asyncpg.connect(_plain(base_url))
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
    except asyncpg.InsufficientPrivilegeError:
        # An error, not a skip: a skipped round trip would let a broken downgrade() through unnoticed.
        await admin.close()
        pytest.fail("the test database role needs CREATEDB to run the real migration round trip "
                    "(ALTER ROLE <role> CREATEDB)")
    engine = create_async_engine(url)
    try:
        from Storage.models import Base

        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

        _alembic(url, "stamp", "head")  # the models are the head schema; the downgrade passes through later revisions
        _alembic(url, "downgrade", DOWN)

        db = await asyncpg.connect(_plain(url))
        try:
            assert await db.fetchval("SELECT to_regclass('ingestion_bulks')") is None
            assert await db.fetchval(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'batch_runs' "
                "AND column_name = 'bulk_id'") == 0
            assert [t for _, t in await _fk_targets(db)] == ["batch_runs"]
            # Pre-migration data: an open ingestion run with a pending image, a finished one, and an image that
            # references a run of another kind.
            live, done, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            for run_id, kind, status, stage in ((live, "ingestion", "started", "tier_a_review"),
                                               (done, "ingestion", "completed", "promoted"),
                                               (other, "build_statistics", "completed", "x")):
                await db.execute(
                    "INSERT INTO batch_runs (run_id, kind, trigger, status, stage, created_at) "
                    "VALUES ($1, $2, 'manual', $3, $4, now())", run_id, kind, status, stage)
            for run_id, status in ((live, "pending"), (done, "active"), (other, "active")):
                await db.execute(
                    "INSERT INTO images (id, filename, status, ingestion_batch_id) VALUES ($1, $2, $3, $4)",
                    uuid.uuid4(), f"{uuid.uuid4().hex}.jpg", status, run_id)
        finally:
            await db.close()

        _alembic(url, "upgrade", REVISION)

        db = await asyncpg.connect(_plain(url))
        try:
            assert await _fk_targets(db) == [("images_ingestion_batch_id_fkey", "ingestion_bulks")]
            assert await _fk_delete_rules(db) == ["n"]  # ON DELETE SET NULL, as the model declares
            bulks = {r["id"]: (r["status"], r["stage"]) for r in await db.fetch(
                "SELECT id, status, stage FROM ingestion_bulks")}
            assert bulks == {live: ("open", "tier_a_review"), done: ("completed", "promoted"),
                             other: ("completed", "promoted")}
            indexes = {r["indexname"] for r in await db.fetch(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'batch_runs'")}
            assert {"ix_batch_runs_bulk_id", "ix_batch_runs_one_stage_job_per_bulk"} <= indexes
            # A bulk created after the upgrade, with an image: the downgrade must cope with it.
            fresh = uuid.uuid4()
            await db.execute(
                "INSERT INTO ingestion_bulks (id, status, stage) VALUES ($1, 'open', 'hash_dedup')", fresh)
            await db.execute(
                "INSERT INTO images (id, filename, status, ingestion_batch_id) VALUES ($1, 'fresh.jpg', 'pending', $2)",
                uuid.uuid4(), fresh)
        finally:
            await db.close()

        _alembic(url, "downgrade", DOWN)

        db = await asyncpg.connect(_plain(url))
        try:
            assert [t for _, t in await _fk_targets(db)] == ["batch_runs"]
            assert await db.fetchval("SELECT ingestion_batch_id FROM images WHERE filename = 'fresh.jpg'") is None
            assert await db.fetchval("SELECT count(*) FROM images WHERE ingestion_batch_id = $1", live) == 1
        finally:
            await db.close()

        _alembic(url, "upgrade", "head")

        db = await asyncpg.connect(_plain(url))
        try:
            assert await _fk_targets(db) == [("images_ingestion_batch_id_fkey", "ingestion_bulks")]
            assert await _fk_delete_rules(db) == ["n"]  # ON DELETE SET NULL, as the model declares
            assert await db.fetchval("SELECT version_num FROM alembic_version") == _head()
            assert await db.fetchval("SELECT status FROM ingestion_bulks WHERE id = $1", live) == "open"
        finally:
            await db.close()
    finally:
        await engine.dispose()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
