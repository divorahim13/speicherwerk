"""Server-side OIDC browser sessions."""

from alembic import op

revision = "0008_web_sessions"
down_revision = "0007_export_permissions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sw_web_sessions (
            token_hash text PRIMARY KEY, csrf_hash text NOT NULL,
            issuer text NOT NULL, subject text NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX sw_web_sessions_expiry ON sw_web_sessions(expires_at);
    """)


def downgrade():
    op.execute("DROP TABLE sw_web_sessions")
