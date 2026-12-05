"""Identify existing staff appointment proposals originating in a family AI conversation."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        WITH family_turns AS (
            SELECT turn.id, turn.text, session.patient_id, session.conversation_id
            FROM companion_turns AS turn
            JOIN companion_sessions AS session ON session.id = turn.session_id
            WHERE session.family_agent_id IS NOT NULL AND turn.role = 'patient'
        ), revised AS (
            SELECT s.id,
                CASE WHEN s.trigger_source = 'companion' AND EXISTS (
                    SELECT 1 FROM family_turns f
                    WHERE f.id = s.trigger_ref_id AND f.patient_id = s.patient_id
                        AND f.conversation_id = s.conversation_id
                        AND s.trigger_quote <> '' AND strpos(f.text, s.trigger_quote) > 0
                ) THEN 'family_companion' ELSE s.trigger_source END AS source,
                CASE WHEN s.evidence @> '[{"source":"companion"}]'::jsonb THEN (
                    SELECT jsonb_agg(CASE WHEN item->>'source' = 'companion' AND EXISTS (
                        SELECT 1 FROM family_turns f
                        WHERE f.id::text = item->>'id' AND f.patient_id = s.patient_id
                            AND f.conversation_id = s.conversation_id
                    ) THEN item || '{"source":"family_companion"}'::jsonb ELSE item END ORDER BY position)
                    FROM jsonb_array_elements(s.evidence) WITH ORDINALITY AS entries(item, position)
                ) ELSE s.evidence END AS evidence
            FROM suggestions s
            WHERE s.trigger_source = 'companion' OR s.evidence @> '[{"source":"companion"}]'::jsonb
        )
        UPDATE suggestions s
        SET trigger_source = revised.source, evidence = revised.evidence,
            revision = s.revision + 1, updated_at = greatest(s.updated_at, now())
        FROM revised
        WHERE s.id = revised.id
            AND (s.trigger_source <> revised.source OR s.evidence IS DISTINCT FROM revised.evidence)
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE suggestions s
        SET trigger_source = CASE WHEN s.trigger_source = 'family_companion' THEN 'companion' ELSE s.trigger_source END,
            evidence = CASE WHEN s.evidence @> '[{"source":"family_companion"}]'::jsonb THEN (
                SELECT jsonb_agg(CASE WHEN item->>'source' = 'family_companion'
                    THEN item || '{"source":"companion"}'::jsonb ELSE item END ORDER BY position)
                FROM jsonb_array_elements(s.evidence) WITH ORDINALITY AS entries(item, position)
            ) ELSE s.evidence END,
            revision = s.revision + 1, updated_at = greatest(s.updated_at, now())
        WHERE s.trigger_source = 'family_companion' OR s.evidence @> '[{"source":"family_companion"}]'::jsonb
    """)
