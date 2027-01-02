"""hidden_images: the takedown switch

Revision ID: c9d4f2a7b1e5
Revises: b3e8d1a6c927
Create Date: 2026-12-30

docs/superpowers/specs/2026-12-30-hide-meme-design.md, "Data". A new, empty table.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c9d4f2a7b1e5"
down_revision = "b3e8d1a6c927"
branch_labels = None
depends_on = None


def _lock_timeout() -> None:
    # The same guard as b3e8d1a6c927: fail cleanly instead of queueing behind a long reader. No foreign keys, so nothing
    # else is locked. SET LOCAL lasts for the transaction.
    op.execute("SET LOCAL lock_timeout = '5s'")


def upgrade() -> None:
    _lock_timeout()
    op.create_table(
        "hidden_images",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("image_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("hidden_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("unhidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unhidden_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("uq_hidden_images_open", "hidden_images", ["image_id"], unique=True,
                    postgresql_where=sa.text("unhidden_at IS NULL"))
    op.create_index("ix_hidden_images_hidden_at", "hidden_images", ["hidden_at", "id"])


def downgrade() -> None:
    _lock_timeout()
    op.drop_table("hidden_images")
