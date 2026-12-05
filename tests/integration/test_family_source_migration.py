"""Upgrade and downgrade representative proposal rows as written before family source attribution."""

import uuid
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from kiro_api.db import session_scope
from kiro_api.models import Conversation, Suggestion
from test_family_sharing import enter
from test_family_voice import caregiver, link_pair, ok


async def speak(patient, session, line):
    path = f"/v1/companion/sessions/{ok(session)['session']['id']}"
    reply = ok(await patient.post(path + "/messages", {"text": line}))
    ok(await patient.post(path + "/end"))
    return reply["patient_turn"], reply["kiro_turn"]


def run_revision(connection, operation):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "services/api/migrations"))
    revision = ScriptDirectory.from_config(config).get_revision("0008")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(revision.module, operation)()


async def test_source_backfill_preserves_each_turn_owner_role_and_original_evidence(login):
    lin, tan = await login("lin"), await login("tan")
    conversation = ok(await lin.get("/v1/conversations"))[0]
    ok(await lin.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True}))
    standard, _ = await speak(lin, await lin.post("/v1/companion/sessions", {"mode": "text"}), "My blue pot.")
    async with caregiver("Rose") as rose, caregiver("May") as may:
        link, agent = await link_pair(lin, rose)
        family, ai = await speak(lin, await enter(lin, link, agent), "My green pot.")
        link, agent = await link_pair(tan, may)
        foreign, _ = await speak(tan, await enter(tan, link, agent), "My green pot.")

    legacy_evidence = [
        {"source": "companion", "id": turn["id"], "quote": turn["text"], "role": turn["role"]}
        for turn in (standard, family, foreign, ai)
    ] + [{"source": "call", "id": family["id"]}, {"source": "companion", "id": "missing"}]

    def make(turn, *, evidence=None, quote=None):
        return Suggestion(
            conversation_id=uuid.UUID(conversation["id"]), patient_id=uuid.UUID(conversation["patient_id"]),
            status="dismissed", tool="book", requested_by="patient", trigger_source="companion",
            trigger_ref_id=uuid.UUID(turn["id"]), trigger_quote=quote or turn["text"], evidence=evidence or [],
        )

    async with session_scope() as db:
        # Older revisions could keep a previous request's turn reference while replacing its trigger quote.
        rows = [make(family, evidence=legacy_evidence), make(standard), make(foreign), make(ai),
                make(family, quote=standard["text"]), make(standard, evidence=legacy_evidence)]
        chart = await db.get(Conversation, uuid.UUID(conversation["id"]))
        another_chart = Conversation(org_id=chart.org_id, patient_id=chart.patient_id,
                                     assigned_staff_id=chart.assigned_staff_id, clinic_name=chart.clinic_name)
        db.add(another_chart)
        await db.flush()
        wrong_chart = make(family, evidence=legacy_evidence)
        wrong_chart.conversation_id = another_chart.id
        rows.append(wrong_chart)
        db.add_all(rows)
        await db.flush()
        conn = await db.connection()
        await conn.run_sync(run_revision, "upgrade")
        for row in rows:
            await db.refresh(row)
        assert [row.trigger_source for row in rows] == ["family_companion"] + ["companion"] * 6
        assert [row.revision for row in rows] == [2, 1, 1, 1, 1, 2, 1]
        revised_evidence = [*legacy_evidence]
        revised_evidence[1] = {**legacy_evidence[1], "source": "family_companion"}
        assert rows[0].evidence == rows[5].evidence == revised_evidence
        assert wrong_chart.evidence == legacy_evidence
        assert rows[0].trigger_quote == family["text"] and rows[0].status == "dismissed"

        await conn.run_sync(run_revision, "upgrade")
        await db.refresh(rows[0])
        assert rows[0].revision == 2
        await conn.run_sync(run_revision, "downgrade")
        for row in rows:
            await db.refresh(row)
        assert all(row.trigger_source == "companion" for row in rows)
        assert rows[0].evidence == rows[5].evidence == wrong_chart.evidence == legacy_evidence
        assert [row.revision for row in rows] == [3, 1, 1, 1, 1, 3, 1]
