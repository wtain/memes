"""guest mark on search_history and meme_impressions

Revision ID: b3e8d1a6c927
Revises: a7c3e1f9b2d4
Create Date: 2026-12-29

docs/superpowers/specs/2026-12-29-guest-access-design.md, "Recording and reports". Existing rows become guest = false.
"""
from alembic import op
import sqlalchemy as sa

revision = "b3e8d1a6c927"
down_revision = "a7c3e1f9b2d4"
branch_labels = None
depends_on = None

_TABLES = ("search_history", "meme_impressions")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("guest", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "guest")
