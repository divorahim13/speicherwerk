"""Expose aggregate private queue depth without revealing workspace records."""

from alembic import op

revision = "0013_queue_metrics"
down_revision = "0012_privileged_functions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION sw_private_queue_depth() RETURNS bigint
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
        AS $$ SELECT count(*) FROM public.sw_private_runs WHERE status='queued' $$;
        REVOKE ALL ON FUNCTION sw_private_queue_depth() FROM PUBLIC;
    """)


def downgrade():
    op.execute("DROP FUNCTION sw_private_queue_depth()")
