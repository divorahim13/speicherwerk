"""Verified-email invitations and scoped membership management."""

import sqlalchemy as sa
from alembic import op

revision = "0009_memberships"
down_revision = "0008_web_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sw_web_sessions", sa.Column("verified_email", sa.Text(), nullable=True))
    op.execute("""
        CREATE TABLE sw_invitations (
            token_hash text PRIMARY KEY,
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            issuer text NOT NULL, email text NOT NULL,
            role text NOT NULL CHECK (role IN ('analyst','viewer')),
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE sw_memberships ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_memberships FORCE ROW LEVEL SECURITY;
        CREATE POLICY memberships_workspace ON sw_memberships
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
        ALTER TABLE sw_invitations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_invitations FORCE ROW LEVEL SECURITY;
        CREATE POLICY invitations_workspace ON sw_invitations
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
    """)


def downgrade():
    op.execute("""
        DROP TABLE sw_invitations;
        DROP POLICY memberships_workspace ON sw_memberships;
        ALTER TABLE sw_memberships NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE sw_memberships DISABLE ROW LEVEL SECURITY;
    """)
    op.drop_column("sw_web_sessions", "verified_email")
