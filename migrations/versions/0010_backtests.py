"""Group daily private optimization runs into reproducible backtests."""

from alembic import op

revision = "0010_backtests"
down_revision = "0009_memberships"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sw_backtests (
            workspace_id text NOT NULL REFERENCES sw_workspaces(id),
            id text NOT NULL, asset_id text NOT NULL,
            idempotency_key text NOT NULL, request_hash text NOT NULL,
            reserve_soc numeric(12,8) NOT NULL, strategy text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id,id),
            UNIQUE (workspace_id,idempotency_key),
            FOREIGN KEY (workspace_id,asset_id) REFERENCES sw_private_assets(workspace_id,id)
        );
        CREATE TABLE sw_backtest_days (
            workspace_id text NOT NULL, backtest_id text NOT NULL, day date NOT NULL, run_id text NOT NULL,
            PRIMARY KEY (workspace_id,backtest_id,day),
            FOREIGN KEY (workspace_id,backtest_id) REFERENCES sw_backtests(workspace_id,id),
            FOREIGN KEY (workspace_id,run_id) REFERENCES sw_private_runs(workspace_id,id)
        );
        ALTER TABLE sw_backtests ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_backtests FORCE ROW LEVEL SECURITY;
        CREATE POLICY backtests_workspace ON sw_backtests
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
        ALTER TABLE sw_backtest_days ENABLE ROW LEVEL SECURITY;
        ALTER TABLE sw_backtest_days FORCE ROW LEVEL SECURITY;
        CREATE POLICY backtest_days_workspace ON sw_backtest_days
            USING (workspace_id = current_setting('sw.workspace_id', true))
            WITH CHECK (workspace_id = current_setting('sw.workspace_id', true));
    """)


def downgrade():
    op.execute("DROP TABLE sw_backtest_days; DROP TABLE sw_backtests")
