"""Add users.replicated_voice_id for Gemini Voice Replication in live call interpretation.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-05 12:58:00
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("replicated_voice_id", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "replicated_voice_id")
