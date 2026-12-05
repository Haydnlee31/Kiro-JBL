"""Patient-authorized family links, agents and session disclosures."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_user_role", "users", type_="check")
    op.create_check_constraint("ck_user_role", "users", "role in ('patient','nurse','doctor','caregiver')")
    # An unlinked caregiver account belongs to no clinic until it claims an invitation.
    op.alter_column("users", "org_id", nullable=True)
    op.create_check_constraint("ck_user_org", "users", "role = 'caregiver' or org_id is not null")
    op.create_table(
        "family_invitations",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("patient_id", sa.Uuid, sa.ForeignKey("patients.id"), nullable=False, index=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "family_links",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("patient_id", sa.Uuid, sa.ForeignKey("patients.id"), nullable=False, index=True),
        sa.Column("caregiver_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("grants", JSONB, nullable=False),
        sa.Column("grant_epochs", JSONB, nullable=False),
        sa.Column("grant_since", JSONB, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.CheckConstraint("status in ('pending','active','revoked')", name="ck_family_link_status"),
        sa.UniqueConstraint("id", "patient_id", "caregiver_id", name="uq_family_link_binding"),
        sa.UniqueConstraint("id", "caregiver_id", name="uq_family_link_owner"),
    )
    op.create_index(
        "uq_family_open_link",
        "family_links",
        ["patient_id", "caregiver_id"],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.create_table(
        "family_agents",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("link_id", sa.Uuid, nullable=False),
        sa.Column("caregiver_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("patient_voice_consent", sa.Boolean, nullable=False),
        sa.Column("voice_status", sa.String(12), nullable=False),
        sa.Column("provider_voice_id", sa.String(300)),
        sa.Column("enrollment_key", sa.String(100)),
        sa.Column("voice_consented_at", sa.DateTime(timezone=True)),
        sa.Column("voice_previewed_at", sa.DateTime(timezone=True)),
        sa.Column("voice_version", sa.Integer, nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("version", sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(
            ["link_id", "caregiver_id"],
            ["family_links.id", "family_links.caregiver_id"],
            name="fk_family_agent_owner",
        ),
        sa.UniqueConstraint("id", "link_id", "caregiver_id", name="uq_family_agent_binding"),
        sa.CheckConstraint(
            "voice_status in ('none','enrolling','ready','paused','deleting','deleted')",
            name="ck_family_voice_status",
        ),
    )
    op.create_index(
        "uq_family_current_agent",
        "family_agents",
        ["link_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at is null"),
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
    for key in ("family_link_id", "family_agent_id", "caregiver_id"):
        op.add_column("companion_sessions", sa.Column(key, sa.Uuid))
    op.add_column(
        "companion_sessions",
        sa.Column("family_grants", JSONB, nullable=False, server_default=sa.text("'{}'")),
    )
    op.add_column("companion_sessions", sa.Column("family_voice_version", sa.Integer))
    op.create_foreign_key(
        "fk_family_session_link",
        "companion_sessions",
        "family_links",
        ["family_link_id", "patient_id", "caregiver_id"],
        ["id", "patient_id", "caregiver_id"],
    )
    op.create_foreign_key(
        "fk_family_session_agent",
        "companion_sessions",
        "family_agents",
        ["family_agent_id", "family_link_id", "caregiver_id"],
        ["id", "link_id", "caregiver_id"],
    )
    op.create_check_constraint(
        "ck_family_session_binding",
        "companion_sessions",
        "(family_link_id is null and family_agent_id is null and caregiver_id is null and family_voice_version is null) or "
        "(family_link_id is not null and family_agent_id is not null and caregiver_id is not null)",
    )
    op.add_column("checkins", sa.Column("confirmed_values", JSONB))
    op.create_table(
        "family_session_shares",
        sa.Column("session_id", sa.Uuid, sa.ForeignKey("companion_sessions.id"), primary_key=True),
        sa.Column("recap_text", sa.Text),
        sa.Column("recap_shared_at", sa.DateTime(timezone=True)),
        sa.Column("transcript_shared_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    # Preserve existing accounts. Operators must explicitly migrate/remove any caregiver accounts before downgrade.
    op.drop_table("family_session_shares")
    op.drop_column("checkins", "confirmed_values")
    for constraint in ("ck_family_session_binding", "fk_family_session_agent", "fk_family_session_link"):
        op.drop_constraint(constraint, "companion_sessions")
    for col in ("family_voice_version", "family_grants", "family_link_id", "family_agent_id", "caregiver_id"):
        op.drop_column("companion_sessions", col)
    for table in ("family_voice_deletions", "family_agents", "family_links", "family_invitations"):
        op.drop_table(table)
    op.drop_constraint("ck_user_org", "users", type_="check")
    op.alter_column("users", "org_id", nullable=False)
    op.drop_constraint("ck_user_role", "users", type_="check")
    op.create_check_constraint("ck_user_role", "users", "role in ('patient','nurse','doctor')")
