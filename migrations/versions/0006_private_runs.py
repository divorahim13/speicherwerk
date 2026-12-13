"""Persist workspace-scoped optimization jobs."""

from alembic import op

revision = "0006_private_runs"
down_revision = "0005_asset_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sw_private_runs (
            workspace_id text NOT NULL,
            id text NOT NULL,
            asset_id text NOT NULL,
            snapshot_id text NOT NULL,
            reserve_soc numeric(12,8) NOT NULL,
            strategy text NOT NULL CHECK (strategy IN ('milp','idle','rule_based')),
            idempotency_key text NOT NULL,
            request_hash text NOT NULL,
            status text NOT NULL CHECK (status IN ('queued','running','cancel_requested',
                'cancelled','succeeded','failed','infeasible','timed_out','unbounded')),
            attempt integer NOT NULL DEFAULT 0,
            lease_until timestamptz,
            available_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            result jsonb,
            message text NOT NULL DEFAULT '',
            PRIMARY KEY (workspace_id,id),
            UNIQUE (workspace_id,idempotency_key),
            FOREIGN KEY (workspace_id,asset_id) REFERENCES sw_private_assets(workspace_id,id),
            FOREIGN KEY (workspace_id,snapshot_id) REFERENCES sw_private_snapshots(workspace_id,id)
        );
        ALTER TABLE sw_private_runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_private_runs FORCE ROW LEVEL SECURITY;
        CREATE POLICY runs_workspace ON sw_private_runs
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
    """)


def downgrade():
    op.execute("DROP TABLE sw_private_runs")
