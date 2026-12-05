"""Voice gender per user: picks the female or male interpreter voice that speaks this person's words on calls

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28 18:40:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('voice_gender', sa.String(length=8), nullable=True))
    op.create_check_constraint('ck_user_voice_gender', 'users', "voice_gender in ('female','male')")


def downgrade() -> None:
    op.drop_constraint('ck_user_voice_gender', 'users', type_='check')
    op.drop_column('users', 'voice_gender')
