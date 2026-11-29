"""ingestion_bulks table, batch_runs.bulk_id, images.ingestion_batch_id retargeted

Revision ID: b7d2e9a4c316
Revises: e8b3c6a1d742
Create Date: 2026-11-29

An ingestion bulk replaces the long-lived `ingestion` batch run as the owner of a set of pending
images. Every existing `ingestion` run, and every run id an image references, becomes a bulk with
the same id, so images.ingestion_batch_id values stay as they are and only its foreign key moves.
See docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b7d2e9a4c316"
down_revision = "e8b3c6a1d742"
branch_labels = None
depends_on = None

# Deliberately a copy of Storage.models.STAGE_LEVEL_KINDS: a migration is an immutable snapshot.
STAGE_LEVEL_KINDS = (
    "ingestion_auto_prep",
    "ingest_find_duplicates_tier_b",
    "ingest_text_filter",
    "ingest_promote",
)

# Plain SQL so a test can run it on a scratch schema. A run of another kind that an image references
# has no ingestion stage of its own (its `stage` column, if any, is that job's, not a bulk stage, and
# STAGES.index would raise on it): it gets 'promoted', the last stage, since such images came in some
# other way and are not under ingestion review. An `ingestion` run without a stage gets 'hash_dedup'.
BACKFILL_SQL = """
INSERT INTO ingestion_bulks (id, name, status, stage, created_at, completed_at, merged_into, stats)
SELECT r.run_id,
       NULL,
       CASE r.status WHEN 'started' THEN 'open' WHEN 'completed' THEN 'completed' ELSE 'aborted' END,
       CASE WHEN r.kind = 'ingestion' THEN COALESCE(r.stage, 'hash_dedup') ELSE 'promoted' END,
       r.created_at,
       r.completed_at,
       NULL,
       CAST(r.stats AS jsonb)
FROM batch_runs r
WHERE r.kind = 'ingestion'
   OR r.run_id IN (SELECT DISTINCT ingestion_batch_id FROM images WHERE ingestion_batch_id IS NOT NULL)
"""


def _images_batch_fk_names(connection) -> list[str]:
    if op.get_context().as_sql:  # --sql renders without a database to look names up in
        return ["images_ingestion_batch_id_fkey"]
    rows = connection.execute(sa.text(
        "SELECT c.conname FROM pg_constraint c "
        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
        "WHERE c.contype = 'f' AND c.conrelid = 'images'::regclass AND a.attname = 'ingestion_batch_id'"
    ))
    return [row[0] for row in rows]


def upgrade() -> None:
    op.create_table(
        "ingestion_bulks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("stage", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_into", postgresql.UUID(as_uuid=True), sa.ForeignKey("ingestion_bulks.id"), nullable=True),
        sa.Column("stats", postgresql.JSONB(), nullable=True),
    )
    op.add_column("batch_runs", sa.Column("bulk_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "batch_runs_bulk_id_fkey", "batch_runs", "ingestion_bulks", ["bulk_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_batch_runs_bulk_id", "batch_runs", ["bulk_id"])

    op.execute(BACKFILL_SQL)

    connection = op.get_bind()
    for name in _images_batch_fk_names(connection):
        op.drop_constraint(name, "images", type_="foreignkey")
    op.create_foreign_key(
        "images_ingestion_batch_id_fkey", "images", "ingestion_bulks", ["ingestion_batch_id"], ["id"],
        ondelete="SET NULL",
    )

    kinds = ",".join(f"'{k}'" for k in STAGE_LEVEL_KINDS)
    op.create_index(
        "ix_batch_runs_one_stage_job_per_bulk", "batch_runs", ["bulk_id"], unique=True,
        postgresql_where=sa.text(f"status = 'started' AND bulk_id IS NOT NULL AND kind IN ({kinds})"),
    )


def downgrade() -> None:
    op.drop_index("ix_batch_runs_one_stage_job_per_bulk", table_name="batch_runs")

    connection = op.get_bind()
    for name in _images_batch_fk_names(connection):
        op.drop_constraint(name, "images", type_="foreignkey")
    # Bulks created after the upgrade have no batch_runs row; the old FK would reject their images.
    op.execute(
        "UPDATE images SET ingestion_batch_id = NULL WHERE ingestion_batch_id IS NOT NULL "
        "AND ingestion_batch_id NOT IN (SELECT run_id FROM batch_runs)"
    )
    op.create_foreign_key(
        "images_ingestion_batch_id_fkey", "images", "batch_runs", ["ingestion_batch_id"], ["run_id"],
        ondelete="SET NULL",
    )

    op.drop_index("ix_batch_runs_bulk_id", table_name="batch_runs")
    op.drop_constraint("batch_runs_bulk_id_fkey", "batch_runs", type_="foreignkey")
    op.drop_column("batch_runs", "bulk_id")
    op.drop_table("ingestion_bulks")
