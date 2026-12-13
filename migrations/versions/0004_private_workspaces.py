"""Workspace storage with database-enforced row isolation."""

from alembic import op

revision = "0004_private_workspaces"
down_revision = "0003_telemetry"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sw_workspaces (
            id text PRIMARY KEY, name text NOT NULL
        );
        CREATE TABLE sw_memberships (
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            issuer text NOT NULL, subject text NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'analyst', 'viewer')),
            revoked_at timestamptz,
            PRIMARY KEY (workspace_id, issuer, subject)
        );
        CREATE TABLE sw_private_assets (
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            id text NOT NULL, name text NOT NULL, config jsonb NOT NULL,
            PRIMARY KEY (workspace_id, id)
        );
        CREATE TABLE sw_private_snapshots (
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            id text NOT NULL, day date NOT NULL, checksum text NOT NULL,
            source text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, checksum)
        );
        CREATE TABLE sw_private_prices (
            workspace_id text NOT NULL, snapshot_id text NOT NULL,
            start_utc timestamptz NOT NULL, price_eur_mwh numeric(20,6) NOT NULL,
            PRIMARY KEY (workspace_id, snapshot_id, start_utc),
            FOREIGN KEY (workspace_id, snapshot_id)
                REFERENCES sw_private_snapshots(workspace_id, id)
        );
        ALTER TABLE sw_private_assets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_assets FORCE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_snapshots ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_snapshots FORCE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_prices ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_prices FORCE ROW LEVEL SECURITY;
        CREATE POLICY assets_workspace ON sw_private_assets
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
        CREATE POLICY snapshots_workspace ON sw_private_snapshots
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
        CREATE POLICY prices_workspace ON sw_private_prices
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
    """)


def downgrade():
    op.execute("""
        DROP TABLE sw_private_prices;
        DROP TABLE sw_private_snapshots;
        DROP TABLE sw_private_assets;
        DROP TABLE sw_memberships;
        DROP TABLE sw_workspaces;
    """)
