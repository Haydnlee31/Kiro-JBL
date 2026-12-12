"""Retired endpoints stay absent; remote cleanup references survive a schema upgrade."""

import uuid
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from kiro_api.config import Settings
from kiro_api.db import engine
from kiro_api.models import Base, CompanionSession, FamilyAgent, User
from sqlalchemy import text


def test_voice_retirement_contract():
    from kiro_api.main import app

    spec = app.openapi()
    assert not any(
        path.startswith("/v1/me/voice") or (path.startswith("/v1/family/") and "/voice" in path)
        for path in spec["paths"]
    )
    schemas = spec["components"]["schemas"]
    for name in ("FamilyAgentOut", "FamilyHomeOut", "StartCompanionRequest"):
        assert not any("voice" in key for key in schemas[name]["properties"])
    assert not any(key.startswith("inworld_") for key in Settings.model_fields)
    assert "voice_gender" in User.__table__.columns and "replicated_voice_id" not in User.__table__.columns
    assert "family_voice_deletions" not in Base.metadata.tables
    assert not any(
        "voice" in column.name or "enrollment" in column.name for column in FamilyAgent.__table__.columns
    )
    assert "family_voice_version" not in CompanionSession.__table__.columns
    assert "voice_status" in CompanionSession.__table__.columns


def check_migration(connection, agent_id, user_id, session_id):
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[2] / "services/api/migrations")
    )
    migration = ScriptDirectory.from_config(config).get_revision("0010").module
    params = {"agent": agent_id, "patient": user_id, "session": session_id, "job": uuid.uuid4()}

    def execute(sql):
        return connection.execute(text(sql), params)

    with Operations.context(MigrationContext.configure(connection)):
        assert execute("SELECT to_regnamespace('kiro_voice_retirement')").scalar() is None
        migration.downgrade()
        execute("""
            UPDATE family_agents SET provider_voice_id = 'fixture-' || repeat('a', 32),
                enrollment_key = 'fixture-' || repeat('a', 32) WHERE id = :agent
        """)
        migration.upgrade()
        assert execute("SELECT to_regnamespace('kiro_voice_retirement')").scalar() is None
        assert execute("SELECT status FROM companion_sessions WHERE id = :session").scalar() == "active"

        migration.downgrade()
        execute(
            "UPDATE users SET replicated_voice_id = 'voice_test', voice_gender = 'female' WHERE id = :patient"
        )
        execute("""
            UPDATE family_agents SET provider_voice_id = 'workspace__owned', enrollment_key = 'kiro-owned',
                voice_status = 'ready', patient_voice_consent = true WHERE id = :agent
        """)
        execute("""
            INSERT INTO family_voice_deletions (id, agent_id, enrollment_key, status, attempts, next_attempt_at)
            VALUES (:job, :agent, 'kiro-lost-response', 'pending', 1, now())
        """)
        execute("UPDATE companion_sessions SET mode = 'voice', family_voice_version = 1 WHERE id = :session")
        migration.upgrade()
        assert set(execute("SELECT * FROM kiro_voice_retirement.cleanup").all()) == {
            ("gemini", "voice_test", None),
            ("inworld", "workspace__owned", "kiro-owned"),
            ("inworld", None, "kiro-lost-response"),
        }
        assert execute("SELECT voice_gender FROM users WHERE id = :patient").scalar() == "female"
        assert execute("SELECT name FROM family_agents WHERE id = :agent").scalar() == "Evening companion"
        assert execute("SELECT status, voice_status FROM companion_sessions WHERE id = :session").one() == (
            "ended",
            "off",
        )
        assert execute("SELECT count(*) FROM companion_turns WHERE session_id = :session").scalar() == 1
        migration.downgrade()
        assert execute("SELECT replicated_voice_id FROM users WHERE id = :patient").scalar() is None
        assert execute("SELECT patient_voice_consent FROM family_agents WHERE id = :agent").scalar() is False
        assert execute("SELECT count(*) FROM kiro_voice_retirement.cleanup").scalar() == 3


async def test_migration_preserves_only_cleanup_identifiers_and_never_reenrolls(login):
    from family_helpers import caregiver, link_pair, ok
    from test_family_sharing import enter

    patient = await login("lin")
    async with caregiver("Rose") as member:
        link, agent = await link_pair(patient, member)
        session = ok(await enter(patient, link, agent))["session"]
        async with engine().connect() as connection:
            try:
                await connection.run_sync(
                    check_migration,
                    uuid.UUID(agent["id"]),
                    uuid.UUID(patient.me["id"]),
                    uuid.UUID(session["id"]),
                )
            finally:
                await connection.rollback()
