"""Idempotent cloud database migration, non-superuser RLS role bootstrap, and seed."""

import os
import subprocess
import sys

from sqlalchemy import create_engine, text

from speicherwerk.db import normalize_db_url
from speicherwerk.local import seed

RAW_URL = os.environ.get("SW_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
if not RAW_URL:
    raise SystemExit("SW_DATABASE_URL or DATABASE_URL must be set")
URL = normalize_db_url(RAW_URL)

BOOTSTRAP_SQL = """
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_runtime') THEN
    CREATE ROLE sw_m3_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
  END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO sw_m3_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE
ON sw_private_assets, sw_private_snapshots, sw_private_prices, sw_private_runs,
   sw_memberships, sw_invitations, sw_backtests, sw_backtest_days
TO sw_m3_runtime;
GRANT SELECT, INSERT ON sw_audit_events TO sw_m3_runtime;
GRANT sw_m3_runtime TO CURRENT_USER;
"""

FUNCTION_GRANTS = (
    "sw_claim_private_job()",
    "sw_list_identity_workspaces(text,text)",
    "sw_create_workspace(text,text,text,text)",
    "sw_accept_invitation(text,text,text,text)",
    "sw_private_queue_depth()",
)


def main() -> None:
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    engine = create_engine(URL, pool_pre_ping=True)
    with engine.begin() as conn:
        is_super = conn.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        ).scalar_one()
        conn.execute(text(BOOTSTRAP_SQL))
        for fn in FUNCTION_GRANTS:
            conn.execute(text(f"GRANT EXECUTE ON FUNCTION {fn} TO CURRENT_USER"))
        if is_super:
            # On self-hosted Postgres with superuser migrations, keep local-style owner isolation.
            from pathlib import Path

            local_sql = Path("ops/bootstrap-local-rls.sql")
            if local_sql.exists():
                conn.execute(text(local_sql.read_text(encoding="utf-8")))
    seed()
    print("Cloud bootstrap complete.")


if __name__ == "__main__":
    main()
