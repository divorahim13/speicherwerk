"""Add immutable revisions to private assets without replacing existing assets."""

import sqlalchemy as sa
from alembic import op

revision = "0005_asset_revisions"
down_revision = "0004_private_workspaces"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sw_private_assets", sa.Column("asset_key", sa.Text(), nullable=True))
    op.add_column("sw_private_assets", sa.Column("revision", sa.Integer(), nullable=True))
    op.execute("UPDATE sw_private_assets SET asset_key=id, revision=1")
    op.alter_column("sw_private_assets", "asset_key", nullable=False)
    op.alter_column("sw_private_assets", "revision", nullable=False)
    op.create_unique_constraint(
        "sw_asset_revision_unique", "sw_private_assets", ["workspace_id", "asset_key", "revision"]
    )


def downgrade():
    op.drop_constraint("sw_asset_revision_unique", "sw_private_assets", type_="unique")
    op.drop_column("sw_private_assets", "revision")
    op.drop_column("sw_private_assets", "asset_key")
