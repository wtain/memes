"""concept looks: concepts, looks, decisions, members, suggestions

Revision ID: a7c3e1f9b2d4
Revises: f5c8a2d9e316
Create Date: 2026-12-23

Stage 1 of docs/superpowers/specs/2026-12-23-concept-looks-design.md. New tables only; the older `concepts` tables stay.
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "a7c3e1f9b2d4"
down_revision = "f5c8a2d9e316"
branch_labels = None
depends_on = None


def _fk(column, target, ondelete="CASCADE"):
    return sa.ForeignKey(target, ondelete=ondelete)


def _created():
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _image(primary=True):
    return sa.Column("image_id", postgresql.UUID(as_uuid=True), _fk("image_id", "images.id"), primary_key=primary,
                     nullable=False)


def _concept():
    return sa.Column("concept_id", sa.Integer(), _fk("concept_id", "look_concepts.id"), primary_key=True, nullable=False)


def upgrade() -> None:
    op.create_table(
        "look_concepts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        _created(),
        sa.CheckConstraint("kind IN ('template', 'subject')", name="ck_look_concepts_kind"),
    )
    op.create_index("uq_look_concepts_kind_name", "look_concepts", ["kind", sa.text("lower(name)")], unique=True)
    op.create_table(
        "concept_looks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("concept_id", sa.Integer(), _fk("concept_id", "look_concepts.id"), nullable=False),
        sa.Column("centre", Vector(512), nullable=False),
        sa.Column("sure_max", sa.Float(), nullable=True),
        sa.Column("possible_max", sa.Float(), nullable=False),
        _created(),
        sa.CheckConstraint("sure_max IS NULL OR sure_max <= possible_max", name="ck_concept_looks_thresholds"),
    )
    op.create_index("ix_concept_looks_concept_id", "concept_looks", ["concept_id"])
    op.create_table(
        "concept_decisions",
        _concept(),
        _image(),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("look_id", sa.Integer(), _fk("look_id", "concept_looks.id", "SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("verdict IN ('approved', 'rejected')", name="ck_concept_decisions_verdict"),
    )
    op.create_index("ix_concept_decisions_image_id", "concept_decisions", ["image_id"])
    op.create_table(
        "concept_members",
        _concept(),
        _image(),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("distance", sa.Float(), nullable=True),
        sa.Column("look_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("level IN ('approved', 'sure', 'possible')", name="ck_concept_members_level"),
    )
    op.create_index("ix_concept_members_image_id", "concept_members", ["image_id"])
    op.create_table(
        "look_suggestions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("centre", Vector(512), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("share", sa.Float(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("suggested_name", sa.String(), nullable=True),
        _created(),
        sa.CheckConstraint("state IN ('pending', 'used', 'dismissed')", name="ck_look_suggestions_state"),
    )
    op.create_table(
        "look_suggestion_images",
        sa.Column("suggestion_id", sa.Integer(), _fk("suggestion_id", "look_suggestions.id"), primary_key=True,
                  nullable=False),
        _image(),
        sa.Column("distance", sa.Float(), nullable=False),
    )
    op.create_index("ix_look_suggestion_images_image_id", "look_suggestion_images", ["image_id"])


def downgrade() -> None:
    for table in ("look_suggestion_images", "look_suggestions", "concept_members", "concept_decisions", "concept_looks",
                  "look_concepts"):
        op.drop_table(table)
