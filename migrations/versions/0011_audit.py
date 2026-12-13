"""Record successful workspace changes in the same transaction."""

from alembic import op

revision = "0011_audit"
down_revision = "0010_backtests"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sw_audit_events (
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            id text NOT NULL, issuer text NOT NULL, subject text NOT NULL,
            action text NOT NULL, resource text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id,id)
        );
        ALTER TABLE sw_audit_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_audit_events FORCE ROW LEVEL SECURITY;
        CREATE POLICY audit_workspace ON sw_audit_events
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
    """)


def downgrade():
    op.execute("DROP TABLE sw_audit_events")
