"""Schedule a retry without holding a worker."""

import sqlalchemy as sa
from alembic import op

revision = "0002_retry"
down_revision = "0001_local"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("available_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("runs", "available_at")
