"""Ingestion bulks migration: backfill of ingestion_bulks from batch_runs, and the single head."""
import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "Storage" / "alembic" / "versions"
REVISION = "b7d2e9a4c316"
MIGRATION = VERSIONS / f"{REVISION}_ingestion_bulks.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_ingestion_bulks", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ingestion_bulks_migration_is_the_single_head():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert REVISION in {r.revision for r in script.walk_revisions()}
    assert script.get_heads() == [REVISION]
    assert _load().down_revision == "e8b3c6a1d742"


@pytest.mark.asyncio(loop_scope="session")
async def test_backfill_creates_one_bulk_per_run_and_per_referenced_run_id(db_engine):
    module = _load()
    runs = {s: uuid.uuid4() for s in ("started", "completed", "aborted", "failed")}
    other = uuid.uuid4()  # a run of another kind that an image references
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
            await connection.execute(
                text("INSERT INTO batch_runs (run_id, kind, status, stage) VALUES (:r, 'ingest_promote', 'completed', NULL)"),
                {"r": other})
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
            assert set(by_id) == set(runs.values()) | {other}
            assert by_id[runs["started"]].status == "open"
            assert by_id[runs["completed"]].status == "completed"
            assert by_id[runs["aborted"]].status == "aborted"
            assert by_id[runs["failed"]].status == "aborted"
            for status, run_id in runs.items():
                assert by_id[run_id].stage == "tier_a"
                assert by_id[run_id].stats == {"marker": status}
            assert by_id[other].stage and by_id[other].stats is None
            assert all(row.name is None and row.merged_into is None for row in rows)

            kept = {r.id: r.ingestion_batch_id for r in (await connection.execute(
                text("SELECT id, ingestion_batch_id FROM images"))).all()}
            assert kept == dict(zip(image_ids, refs))
        finally:
            await transaction.rollback()
