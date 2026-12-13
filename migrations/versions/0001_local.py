"""Initial local schema, frozen independently from application models."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_local"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "asset_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.UniqueConstraint("asset_id", "revision"),
    )
    op.create_table(
        "snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False, unique=True),
    )
    op.create_table(
        "prices",
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("snapshots.id"), primary_key=True),
        sa.Column("start_utc", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("eur_mwh", sa.Numeric(20, 6), nullable=False),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(100), nullable=False, unique=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "asset_revision_id", sa.String(36), sa.ForeignKey("asset_revisions.id"), nullable=False
        ),
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("snapshots.id"), nullable=False),
        sa.Column("reserve_soc", sa.Numeric(12, 8), nullable=False),
        sa.Column("strategy", sa.String(20), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("result", JSONB()),
        sa.Column("message", sa.String(1000), nullable=False),
    )


def downgrade():
    op.drop_table("runs")
    op.drop_table("prices")
    op.drop_table("snapshots")
    op.drop_table("asset_revisions")
