"""Database-level immutability for sent messages and approvals.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION kiro_forbid_change() RETURNS trigger AS $$
    BEGIN
      RAISE EXCEPTION 'kiro: % on % is not allowed (immutable record)', TG_OP, TG_TABLE_NAME;
    END; $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION kiro_message_immutable() RETURNS trigger AS $$
    BEGIN
      IF NEW.text IS DISTINCT FROM OLD.text OR NEW.language IS DISTINCT FROM OLD.language
         OR NEW.approved_counterpart_text IS DISTINCT FROM OLD.approved_counterpart_text
         OR NEW.approval_id IS DISTINCT FROM OLD.approval_id OR NEW.conversation_id IS DISTINCT FROM OLD.conversation_id
         OR NEW.sender_user_id IS DISTINCT FROM OLD.sender_user_id OR NEW.origin IS DISTINCT FROM OLD.origin THEN
        RAISE EXCEPTION 'kiro: sent chat messages are immutable';
      END IF;
      RETURN NEW;
    END; $$ LANGUAGE plpgsql;
    """)
    op.execute("CREATE TRIGGER approvals_immutable BEFORE UPDATE OR DELETE ON approvals "
               "FOR EACH ROW EXECUTE FUNCTION kiro_forbid_change();")
    op.execute("CREATE TRIGGER messages_immutable BEFORE UPDATE ON chat_messages "
               "FOR EACH ROW EXECUTE FUNCTION kiro_message_immutable();")
    op.execute("CREATE TRIGGER messages_nodelete BEFORE DELETE ON chat_messages "
               "FOR EACH ROW WHEN (current_setting('kiro.allow_reset', true) IS DISTINCT FROM 'on') "
               "EXECUTE FUNCTION kiro_forbid_change();")
    op.execute("DROP TRIGGER IF EXISTS approvals_immutable ON approvals;")
    op.execute("CREATE TRIGGER approvals_immutable BEFORE UPDATE OR DELETE ON approvals "
               "FOR EACH ROW WHEN (current_setting('kiro.allow_reset', true) IS DISTINCT FROM 'on') "
               "EXECUTE FUNCTION kiro_forbid_change();")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS approvals_immutable ON approvals;")
    op.execute("DROP TRIGGER IF EXISTS messages_immutable ON chat_messages;")
    op.execute("DROP TRIGGER IF EXISTS messages_nodelete ON chat_messages;")
    op.execute("DROP FUNCTION IF EXISTS kiro_message_immutable();")
    op.execute("DROP FUNCTION IF EXISTS kiro_forbid_change();")
