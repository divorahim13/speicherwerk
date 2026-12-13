"""Add source, asset, voltage, and current metadata columns to telemetry."""

import sqlalchemy as sa
from alembic import op

revision = "0014_telemetry_metadata"
down_revision = "0013_queue_metrics"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "telemetry",
        sa.Column("source", sa.String(32), nullable=False, server_default="simulated"),
    )
    op.add_column(
        "telemetry",
        sa.Column("asset_id", sa.String(64), nullable=False, server_default="virtual-battery-01"),
    )
    op.add_column("telemetry", sa.Column("voltage_v", sa.Numeric(10, 4), nullable=True))
    op.add_column("telemetry", sa.Column("current_a", sa.Numeric(10, 4), nullable=True))


def downgrade():
    op.drop_column("telemetry", "current_a")
    op.drop_column("telemetry", "voltage_v")
    op.drop_column("telemetry", "asset_id")
    op.drop_column("telemetry", "source")
