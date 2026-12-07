"""contributions: contributions

Revision ID: e4b9c2d7a135
Revises: d3a7f2c9b814
Create Date: 2026-12-07

Contributions on prod (auth epic A4): a reader's note or flag suggestion (and, in A6, an upload). Sync class P: written by the prod
backend, pulled to dev for owner review. No foreign keys. At most one pending note and one pending flag per (user, image).
See docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e4b9c2d7a135"
down_revision = "d3a7f2c9b814"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contributions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("image_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("superseded_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('note', 'flag', 'upload')", name="ck_contributions_kind"),
        sa.CheckConstraint("status IN ('pending', 'withdrawn', 'superseded')", name="ck_contributions_status"),
        sa.CheckConstraint("kind = 'upload' OR image_id IS NOT NULL", name="ck_contributions_image_for_kind"),
    )
    op.create_index("ix_contributions_user_created", "contributions", ["user_id", "created_at", "id"])
    op.create_index("uq_contributions_one_pending_note", "contributions", ["user_id", "image_id"], unique=True,
                    postgresql_where=sa.text("kind = 'note' AND status = 'pending'"))
    op.create_index("uq_contributions_one_pending_flag", "contributions", ["user_id", "image_id"], unique=True,
                    postgresql_where=sa.text("kind = 'flag' AND status = 'pending'"))


def downgrade() -> None:
    op.drop_index("uq_contributions_one_pending_flag", table_name="contributions")
    op.drop_index("uq_contributions_one_pending_note", table_name="contributions")
    op.drop_index("ix_contributions_user_created", table_name="contributions")
    op.drop_table("contributions")
