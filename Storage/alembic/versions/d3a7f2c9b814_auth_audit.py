"""auth audit: auth_audit

Revision ID: d3a7f2c9b814
Revises: c5e8a1f3d920
Create Date: 2026-12-07

People management (auth epic A2): one row per people action (invite, role change, disable, sign-out). Written by the prod backend
only; sync class Q (prod-only, never synced) and backed up. Holds no email and has no foreign keys, so a row outlives its users.
See docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d3a7f2c9b814"
down_revision = "c5e8a1f3d920"
branch_labels = None
depends_on = None

_ACTION_CHECK = (
    "action IN ('invite_created', 'invite_revoked', 'role_changed', 'user_disabled', 'user_enabled', 'sessions_revoked')"
)


def upgrade() -> None:
    op.create_table(
        "auth_audit",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(_ACTION_CHECK, name="ck_auth_audit_action"),
    )
    op.create_index("ix_auth_audit_created_at", "auth_audit", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_auth_audit_created_at", table_name="auth_audit")
    op.drop_table("auth_audit")
