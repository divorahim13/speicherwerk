-- Local development only. Run as the migration administrator after Alembic.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_runtime') THEN
    CREATE ROLE sw_m3_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
  ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_runtime'
                 AND (rolsuper OR rolbypassrls OR rolcanlogin)) THEN
    RAISE EXCEPTION 'sw_m3_runtime exists with unsafe attributes';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_api') THEN
    CREATE ROLE sw_m3_api NOLOGIN NOSUPERUSER NOBYPASSRLS;
  ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_api'
                 AND (rolsuper OR rolbypassrls OR rolcanlogin)) THEN
    RAISE EXCEPTION 'sw_m3_api exists with unsafe attributes';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_scheduler') THEN
    CREATE ROLE sw_m3_scheduler NOLOGIN NOSUPERUSER NOBYPASSRLS;
  ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_scheduler'
                 AND (rolsuper OR rolbypassrls OR rolcanlogin)) THEN
    RAISE EXCEPTION 'sw_m3_scheduler exists with unsafe attributes';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_function_owner') THEN
    CREATE ROLE sw_m3_function_owner NOLOGIN NOSUPERUSER BYPASSRLS;
  ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sw_m3_function_owner'
                 AND (rolsuper OR NOT rolbypassrls OR rolcanlogin)) THEN
    RAISE EXCEPTION 'sw_m3_function_owner exists with unsafe attributes';
  END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO sw_m3_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE
ON sw_private_assets, sw_private_snapshots, sw_private_prices, sw_private_runs,
   sw_memberships, sw_invitations, sw_backtests, sw_backtest_days
TO sw_m3_runtime;
GRANT SELECT, INSERT ON sw_audit_events TO sw_m3_runtime;
GRANT sw_m3_runtime TO sw_m3_api, sw_m3_scheduler;
GRANT USAGE ON SCHEMA public TO sw_m3_api, sw_m3_scheduler, sw_m3_function_owner;
GRANT SELECT, INSERT, UPDATE ON sw_web_sessions TO sw_m3_api;
GRANT SELECT, INSERT, UPDATE ON asset_revisions, snapshots, prices, runs, telemetry TO sw_m3_api;
GRANT SELECT, INSERT, UPDATE ON asset_revisions, snapshots, prices, runs TO sw_m3_scheduler;
GRANT SELECT, INSERT, UPDATE ON sw_workspaces, sw_memberships, sw_invitations TO sw_m3_function_owner;
GRANT SELECT, UPDATE ON sw_private_runs TO sw_m3_function_owner;
GRANT CREATE ON SCHEMA public TO sw_m3_function_owner;
ALTER FUNCTION sw_claim_private_job() OWNER TO sw_m3_function_owner;
ALTER FUNCTION sw_list_identity_workspaces(text,text) OWNER TO sw_m3_function_owner;
ALTER FUNCTION sw_create_workspace(text,text,text,text) OWNER TO sw_m3_function_owner;
ALTER FUNCTION sw_accept_invitation(text,text,text,text) OWNER TO sw_m3_function_owner;
ALTER FUNCTION sw_private_queue_depth() OWNER TO sw_m3_function_owner;
REVOKE CREATE ON SCHEMA public FROM sw_m3_function_owner;
REVOKE ALL ON FUNCTION sw_claim_private_job() FROM PUBLIC;
REVOKE ALL ON FUNCTION sw_list_identity_workspaces(text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION sw_create_workspace(text,text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION sw_accept_invitation(text,text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION sw_private_queue_depth() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sw_claim_private_job() TO sw_m3_scheduler;
GRANT EXECUTE ON FUNCTION sw_list_identity_workspaces(text,text) TO sw_m3_api;
GRANT EXECUTE ON FUNCTION sw_create_workspace(text,text,text,text) TO sw_m3_api;
GRANT EXECUTE ON FUNCTION sw_accept_invitation(text,text,text,text) TO sw_m3_api;
GRANT EXECUTE ON FUNCTION sw_private_queue_depth() TO sw_m3_api;
