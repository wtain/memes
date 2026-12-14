"""contribution_decisions: contribution_decisions

Revision ID: f5c8a2d9e316
Revises: e4b9c2d7a135
Create Date: 2026-12-07

The owner's accept/reject of a pulled contribution (auth epic A5). Sync class D: written on dev, shipped to prod by promote (upsert by
contribution_id, never pruned). No foreign key to contributions (different origins). On prod the table is written only by the promote's
sync_writer; the backend only reads it.
See docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f5c8a2d9e316"
down_revision = "e4b9c2d7a135"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contribution_decisions",
        sa.Column("contribution_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('accepted', 'rejected')", name="ck_contribution_decisions_decision"),
        sa.CheckConstraint("comment IS NULL OR char_length(comment) <= 300", name="ck_contribution_decisions_comment_len"),
    )


def downgrade() -> None:
    op.drop_table("contribution_decisions")
