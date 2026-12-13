"""Track whether the uploader permits export for each private snapshot."""

import sqlalchemy as sa
from alembic import op

revision = "0007_export_permissions"
down_revision = "0006_private_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sw_private_snapshots",
        sa.Column("allow_export", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("sw_private_snapshots", "allow_export")
