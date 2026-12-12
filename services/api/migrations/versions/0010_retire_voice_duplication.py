"""Retire voice duplication. See docs/voice-retirement.md for operator cleanup."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "LOCK TABLE users, family_agents, family_voice_deletions, companion_sessions IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        CREATE TEMP TABLE voice_cleanup_candidates ON COMMIT DROP AS
        WITH family_refs AS (
            SELECT provider_voice_id, enrollment_key FROM family_agents
            UNION ALL
            SELECT provider_voice_id, enrollment_key FROM family_voice_deletions
            WHERE status = 'pending' OR provider_voice_id IS NOT NULL
        )
        SELECT 'gemini'::text AS provider, replicated_voice_id AS provider_voice_id, NULL::text AS enrollment_key
        FROM users WHERE replicated_voice_id IS NOT NULL
        UNION
        SELECT 'inworld', provider_voice_id, enrollment_key FROM family_refs
        WHERE provider_voice_id !~ '^fixture-[0-9a-f]{32}$' OR enrollment_key !~ '^fixture-[0-9a-f]{32}$'
    """)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_temp.voice_cleanup_candidates) THEN
                CREATE SCHEMA kiro_voice_retirement;
                REVOKE ALL ON SCHEMA kiro_voice_retirement FROM PUBLIC;
                CREATE TABLE kiro_voice_retirement.cleanup AS TABLE pg_temp.voice_cleanup_candidates;
                REVOKE ALL ON TABLE kiro_voice_retirement.cleanup FROM PUBLIC;
                ALTER TABLE kiro_voice_retirement.cleanup ENABLE ROW LEVEL SECURITY;
                RAISE WARNING 'Remote voice resources require operator cleanup. See docs/voice-retirement.md.';
            END IF;
        END; $$
    """)
    op.execute("DROP TABLE pg_temp.voice_cleanup_candidates")
    op.execute("""
        UPDATE companion_sessions
        SET status = 'ended', end_reason = 'feature_retired', ended_at = GREATEST(now(), last_activity_at),
            activity = 'idle', voice_status = 'off', version = version + 1
        WHERE family_agent_id IS NOT NULL AND mode = 'voice' AND status = 'active'
    """)
    op.drop_constraint("ck_family_session_binding", "companion_sessions", type_="check")
    op.drop_column("companion_sessions", "family_voice_version")
    op.create_check_constraint(
        "ck_family_session_binding",
        "companion_sessions",
        "(family_link_id is null and family_agent_id is null and caregiver_id is null) or "
        "(family_link_id is not null and family_agent_id is not null and caregiver_id is not null "
        "and (status = 'ended' or mode = 'text'))",
    )
    op.drop_table("family_voice_deletions")
    op.drop_constraint("ck_family_voice_status", "family_agents", type_="check")
    for column in (
        "patient_voice_consent",
        "voice_status",
        "provider_voice_id",
        "enrollment_key",
        "voice_consented_at",
        "voice_previewed_at",
        "voice_previously_enabled",
        "voice_version",
    ):
        op.drop_column("family_agents", column)
    op.drop_column("users", "replicated_voice_id")


def downgrade() -> None:
    """Restore the schema only. Never restore consents, attach remote IDs or restart sessions."""
    op.add_column("users", sa.Column("replicated_voice_id", sa.String(200)))
    for column in (
        sa.Column("patient_voice_consent", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("voice_status", sa.String(12), nullable=False, server_default="none"),
        sa.Column("voice_version", sa.Integer, nullable=False, server_default="1"),
    ):
        op.add_column("family_agents", column)
        op.alter_column("family_agents", column.name, server_default=None)
    op.add_column("family_agents", sa.Column("provider_voice_id", sa.String(300)))
    op.add_column("family_agents", sa.Column("enrollment_key", sa.String(100)))
    op.add_column("family_agents", sa.Column("voice_consented_at", sa.DateTime(timezone=True)))
    op.add_column("family_agents", sa.Column("voice_previewed_at", sa.DateTime(timezone=True)))
    op.add_column(
        "family_agents",
        sa.Column("voice_previously_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.create_check_constraint(
        "ck_family_voice_status",
        "family_agents",
        "voice_status in ('none','enrolling','ready','paused','deleting','deleted')",
    )
    op.create_table(
        "family_voice_deletions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("agent_id", sa.Uuid, sa.ForeignKey("family_agents.id"), nullable=False),
        sa.Column("provider_voice_id", sa.String(300)),
        sa.Column("enrollment_key", sa.String(100), unique=True, nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status in ('pending','done')", name="ck_family_deletion_status"),
    )
    op.drop_constraint("ck_family_session_binding", "companion_sessions", type_="check")
    op.add_column("companion_sessions", sa.Column("family_voice_version", sa.Integer))
    op.create_check_constraint(
        "ck_family_session_binding",
        "companion_sessions",
        "(family_link_id is null and family_agent_id is null and caregiver_id is null and family_voice_version is null) or "
        "(family_link_id is not null and family_agent_id is not null and caregiver_id is not null)",
    )
