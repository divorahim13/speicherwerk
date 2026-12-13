"""Persist read-only synthetic telemetry."""

import sqlalchemy as sa
from alembic import op

revision = "0003_telemetry"
down_revision = "0002_retry"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "telemetry",
        sa.Column("event_id", sa.String(64), primary_key=True),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("soc_percent", sa.Numeric(15, 6), nullable=False),
        sa.Column("power_kw", sa.Numeric(15, 6), nullable=False),
    )


def downgrade():
    op.drop_table("telemetry")
