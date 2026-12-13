"""Narrow database functions for identity lookup and private job dispatch."""

from alembic import op

revision = "0012_privileged_functions"
down_revision = "0011_audit"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION sw_claim_private_job()
        RETURNS TABLE(workspace_id text, id text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
        AS $$
            SELECT r.workspace_id,r.id FROM public.sw_private_runs r
            WHERE (r.status='queued' AND (r.available_at IS NULL OR r.available_at<=now()))
               OR (r.status IN ('running','cancel_requested') AND r.lease_until<now())
            ORDER BY r.created_at FOR UPDATE SKIP LOCKED LIMIT 1
        $$;
        REVOKE ALL ON FUNCTION sw_claim_private_job() FROM PUBLIC;

        CREATE FUNCTION sw_list_identity_workspaces(p_issuer text, p_subject text)
        RETURNS TABLE(id text,name text,role text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
        AS $$
            SELECT w.id,w.name,m.role FROM public.sw_memberships m
            JOIN public.sw_workspaces w ON w.id=m.workspace_id
            WHERE m.issuer=p_issuer AND m.subject=p_subject AND m.revoked_at IS NULL
            ORDER BY w.name
        $$;
        REVOKE ALL ON FUNCTION sw_list_identity_workspaces(text,text) FROM PUBLIC;

        CREATE FUNCTION sw_create_workspace(p_id text,p_name text,p_issuer text,p_subject text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
        AS $$
        BEGIN
            INSERT INTO public.sw_workspaces(id,name) VALUES (p_id,p_name);
            INSERT INTO public.sw_memberships(workspace_id,issuer,subject,role)
                VALUES (p_id,p_issuer,p_subject,'owner');
        END
        $$;
        REVOKE ALL ON FUNCTION sw_create_workspace(text,text,text,text) FROM PUBLIC;

        CREATE FUNCTION sw_accept_invitation(p_hash text,p_issuer text,p_subject text,p_email text)
        RETURNS TABLE(workspace_id text,role text,outcome text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
        AS $$
        DECLARE invitation record;
        BEGIN
            SELECT i.workspace_id,i.issuer,i.email,i.role INTO invitation
            FROM public.sw_invitations i
            WHERE i.token_hash=p_hash AND i.used_at IS NULL AND i.expires_at>now()
            FOR UPDATE;
            IF NOT FOUND OR p_email IS NULL OR p_email<>invitation.email
               OR p_issuer<>invitation.issuer THEN
                RETURN QUERY SELECT NULL::text,NULL::text,'invalid'::text;
                RETURN;
            END IF;
            IF EXISTS (SELECT 1 FROM public.sw_memberships m WHERE
                m.workspace_id=invitation.workspace_id AND m.issuer=p_issuer
                AND m.subject=p_subject AND m.revoked_at IS NULL) THEN
                RETURN QUERY SELECT NULL::text,NULL::text,'existing'::text;
                RETURN;
            END IF;
            INSERT INTO public.sw_memberships AS m(workspace_id,issuer,subject,role)
                VALUES(invitation.workspace_id,p_issuer,p_subject,invitation.role)
                ON CONFLICT ON CONSTRAINT sw_memberships_pkey
                DO UPDATE SET role=EXCLUDED.role,revoked_at=NULL;
            UPDATE public.sw_invitations i SET used_at=now() WHERE i.token_hash=p_hash;
            RETURN QUERY SELECT invitation.workspace_id,invitation.role,'accepted'::text;
        END
        $$;
        REVOKE ALL ON FUNCTION sw_accept_invitation(text,text,text,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION sw_accept_invitation(text,text,text,text);
        DROP FUNCTION sw_create_workspace(text,text,text,text);
        DROP FUNCTION sw_list_identity_workspaces(text,text);
        DROP FUNCTION sw_claim_private_job();
    """)
