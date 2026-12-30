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


def _lock_timeout() -> None:
    # The ALTER is quick, but it waits for every running reader of the table (a pull snapshot, a backup) and every later
    # insert and read queues behind it. Fail cleanly instead; run the migration again when the reader is done.
    # SET LOCAL lasts for the transaction, so migrations applied in the same run after this one get the limit too.
    op.execute("SET LOCAL lock_timeout = '5s'")


def upgrade() -> None:
    _lock_timeout()
    for table in _TABLES:
        op.add_column(table, sa.Column("guest", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    _lock_timeout()
    for table in _TABLES:
        op.drop_column(table, "guest")
