"""Remember explicit activation within the current voice enrollment."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "family_agents",
        sa.Column("voice_previously_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("""
        UPDATE family_agents AS agent
        SET voice_previously_enabled = true
        WHERE agent.voice_status = 'ready' OR (
            agent.voice_status = 'paused' AND EXISTS (
                SELECT 1 FROM audit_events AS audit
                WHERE audit.entity_type = 'family_agent' AND audit.entity_id = agent.id
                    AND audit.actor_id = agent.caregiver_id AND audit.action = 'family.voice.enable'
                    AND audit.at >= agent.voice_consented_at
            )
        )
    """)


def downgrade():
    op.drop_column("family_agents", "voice_previously_enabled")
