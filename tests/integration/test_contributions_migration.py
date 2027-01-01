"""Contributions table (auth epic A4): migration round trip against the models, the CHECKs and the one-pending-per-key indexes."""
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
REVISION = "e4b9c2d7a135"
MIGRATION = ROOT / "Storage" / "alembic" / "versions" / f"{REVISION}_contributions.py"
PENDING_INDEXES = ("uq_contributions_one_pending_note", "uq_contributions_one_pending_flag")


def _load():
    spec = importlib.util.spec_from_file_location("migration_contributions", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def _shape(connection):
    inspector = inspect(connection)
    if "contributions" not in inspector.get_table_names():
        return None
    columns = {c["name"]: (c["nullable"], getattr(c["type"], "timezone", None)) for c in inspector.get_columns("contributions")}
    indexes = {i["name"]: (tuple(i["column_names"]), bool(i["unique"])) for i in inspector.get_indexes("contributions")}
    return (columns, indexes, tuple(inspector.get_pk_constraint("contributions")["constrained_columns"]),
            sorted(c["name"] for c in inspector.get_check_constraints("contributions")),
            inspector.get_foreign_keys("contributions"))


_INSERT = text(
    "INSERT INTO contributions (id, user_id, kind, image_id, status, payload, payload_sha256, created_at, status_changed_at) "
    "VALUES (:id, :user_id, :kind, :image_id, :status, CAST(:payload AS jsonb), :sha, now(), now())"
)


def _row(user_id, kind="note", image_id=None, status="pending"):
    return {"id": uuid.uuid4(), "user_id": user_id, "kind": kind, "image_id": image_id, "status": status,
            "payload": '{"text": "x"}', "sha": "0" * 64}


async def _must_fail(connection, params):
    savepoint = await connection.begin_nested()
    with pytest.raises(IntegrityError):
        await connection.execute(_INSERT, params)
    await savepoint.rollback()


def test_contributions_migration_is_the_single_head_on_top_of_audit():
    config = Config(str(ROOT / "Storage" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "Storage" / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert REVISION in {r.revision for r in script.walk_revisions()}
    assert len(script.get_heads()) == 1  # the head itself is asserted by the newest migration's test
    assert _load().down_revision == "d3a7f2c9b814"


def test_payload_sha256_is_the_canonical_json_hash():
    import hashlib
    from Backend.app.contributions.constants import payload_sha256
    payload = {"text": "café ж", "a": 1}
    expected = hashlib.sha256('{"a":1,"text":"café ж"}'.encode("utf-8")).hexdigest()
    assert payload_sha256(payload) == expected
    assert payload_sha256({"b": 1, "a": 2}) == payload_sha256({"a": 2, "b": 1})


def test_constants_and_settings():
    from Backend.app.contributions import constants
    assert constants.KINDS == ("note", "flag", "upload")
    assert constants.STATUSES == ("pending", "withdrawn", "superseded")
    assert constants.FLAG_REASONS == ("duplicate", "not_a_meme", "offensive", "broken_image", "other")
    assert constants.FLAG_REASON_TO_MARK_REASON["duplicate"] == "duplicate_review"
    assert set(constants.FLAG_REASON_TO_MARK_REASON) == set(constants.FLAG_REASONS)
    assert constants.daily_cap() == 200 and constants.note_max_chars() == 1000


@pytest.mark.asyncio(loop_scope="session")
async def test_contributions_migration_round_trip_and_constraints(db_engine):
    module = _load()
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            model = await connection.run_sync(_shape)
            assert model is not None
            columns, indexes, pk, checks, fks = model
            assert set(columns) == {"id", "user_id", "kind", "image_id", "status", "payload", "payload_sha256", "superseded_by",
                                    "created_at", "status_changed_at"}
            assert columns["image_id"][0] is True and columns["superseded_by"][0] is True
            assert columns["user_id"][0] is False and columns["payload"][0] is False
            assert columns["created_at"] == (False, True) and columns["status_changed_at"] == (False, True)
            assert pk == ("id",) and fks == []  # class P, prod-origin: no foreign keys, the mirror replace must never cascade
            assert checks == ["ck_contributions_image_for_kind", "ck_contributions_kind", "ck_contributions_status"]
            assert indexes["ix_contributions_user_created"] == (("user_id", "created_at", "id"), False)
            for name in PENDING_INDEXES:
                assert indexes[name][1] is True

            await connection.run_sync(lambda sync: _run(sync, module.downgrade))
            assert await connection.run_sync(_shape) is None
            await connection.run_sync(lambda sync: _run(sync, module.upgrade))
            assert await connection.run_sync(_shape) == model, "the migration and the models disagree"

            alice, bob, image = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            # an upload row has no image_id; the other kinds need one
            await connection.execute(_INSERT, _row(alice, "upload", None))
            await _must_fail(connection, _row(alice, "note", None))
            await _must_fail(connection, _row(alice, "flag", None))
            await _must_fail(connection, _row(alice, "bogus", image))
            await _must_fail(connection, _row(alice, "note", image, "accepted"))

            for kind in ("note", "flag"):
                first = _row(alice, kind, image)
                await connection.execute(_INSERT, first)
                await _must_fail(connection, _row(alice, kind, image))  # second pending for the same key
                await connection.execute(_INSERT, _row(bob, kind, image))  # another user may hold one
                await connection.execute(_INSERT, _row(alice, kind, uuid.uuid4()))  # another image too
                await connection.execute(text("UPDATE contributions SET status='superseded' WHERE id=:id"), {"id": first["id"]})
                await connection.execute(_INSERT, _row(alice, kind, image))  # allowed once the first left pending
            # a pending note and a pending flag of the same user and image do not collide
            await connection.execute(text("DELETE FROM contributions"))
            await connection.execute(_INSERT, _row(alice, "note", image))
            await connection.execute(_INSERT, _row(alice, "flag", image))
        finally:
            await transaction.rollback()
