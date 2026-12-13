"""OIDC browser login with an opaque, revocable server-side session."""

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import urlencode, urlparse
from uuid import uuid4

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse, Response

from .demo_seed import seed_demo_workspace
from .identity import Identity

router = APIRouter(prefix="/auth")
oauth = OAuth()
ready = False


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_session(
    db: Session, identity: Identity, verified_email: str | None = None
) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute(
        text("""
        INSERT INTO sw_web_sessions(token_hash,csrf_hash,issuer,subject,expires_at,verified_email)
        VALUES (:token,:csrf,:issuer,:subject,:expires,:email)
    """),
        {
            "token": _digest(token),
            "csrf": _digest(csrf),
            "issuer": identity.issuer,
            "subject": identity.subject,
            "expires": datetime.now(UTC) + timedelta(hours=8),
            "email": verified_email,
        },
    )
    return token, csrf


def read_session(db: Session, token: str, csrf: str | None, *, mutation: bool) -> Identity:
    row = (
        db.execute(
            text("""
        SELECT issuer,subject,csrf_hash FROM sw_web_sessions
        WHERE token_hash=:token AND revoked_at IS NULL AND expires_at>now()
    """),
            {"token": _digest(token)},
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        raise HTTPException(401, "session expired")
    if mutation and (not csrf or not hmac.compare_digest(row["csrf_hash"], _digest(csrf))):
        raise HTTPException(403, "invalid CSRF token")
    return Identity(row["issuer"], row["subject"])


def setup(app: FastAPI) -> None:
    global ready
    app.include_router(router)
    issuer = os.environ.get("SW_OIDC_ISSUER", "")
    client_id = os.environ.get("SW_OIDC_CLIENT_ID", "")
    client_secret = os.environ.get("SW_OIDC_CLIENT_SECRET", "")
    secret = os.environ.get("SW_SESSION_SECRET", "")
    redirect = os.environ.get("SW_OIDC_REDIRECT_URI", "")
    app_origin = os.environ.get("SW_APP_ORIGIN", "")
    target = urlparse(redirect)
    local = target.scheme == "http" and target.hostname in {"127.0.0.1", "localhost"}
    if not (
        issuer.startswith("https://")
        and client_id
        and client_secret
        and len(secret) >= 32
        and redirect
        and app_origin
        and (target.scheme == "https" or local)
        and redirect.startswith(app_origin.rstrip("/") + "/")
    ):
        return
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="sw_oidc",
        same_site="lax",
        https_only=not local,
        max_age=600,
    )
    oauth.register(
        name="identity",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url=issuer.rstrip("/") + "/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email", "code_challenge_method": "S256"},
    )
    ready = True


@router.get("/login")
async def login(request: Request) -> Response:
    if not ready:
        raise HTTPException(503, "OIDC login is not configured")
    return cast(
        Response,
        await oauth.identity.authorize_redirect(request, os.environ["SW_OIDC_REDIRECT_URI"]),
    )


@router.get("/callback")
async def callback(request: Request) -> Response:
    if not ready:
        raise HTTPException(503, "OIDC login is not configured")
    token: dict[str, Any] = await oauth.identity.authorize_access_token(request)
    info = token.get("userinfo")
    if not isinstance(info, dict) or not isinstance(info.get("sub"), str) or not info["sub"]:
        raise HTTPException(401, "verified OIDC identity required")
    from .local import engine

    email = info.get("email")
    verified_email = (
        email.strip().lower()
        if (
            info.get("email_verified") is True
            and isinstance(email, str)
            and len(email) <= 254
            and "@" in email
        )
        else None
    )
    identity = Identity(os.environ["SW_OIDC_ISSUER"], info["sub"])
    with Session(engine) as db, db.begin():
        session, csrf = create_session(db, identity, verified_email)
        existing = db.execute(
            text("SELECT id FROM sw_list_identity_workspaces(:issuer,:subject) LIMIT 1"),
            {"issuer": identity.issuer, "subject": identity.subject},
        ).scalar_one_or_none()
        if existing is None:
            demo_id = str(uuid4())
            db.execute(
                text("SELECT sw_create_workspace(:id,:name,:issuer,:subject)"),
                {
                    "id": demo_id,
                    "name": "Demo Workspace (Pre-filled)",
                    "issuer": identity.issuer,
                    "subject": identity.subject,
                },
            )
            seed_demo_workspace(db, demo_id)
    target = os.environ["SW_APP_ORIGIN"].rstrip("/")
    secure = target.startswith("https://")
    response = RedirectResponse(target + "/workspace")
    response.set_cookie(
        "sw_session", session, httponly=True, secure=secure, samesite="lax", max_age=28800, path="/"
    )
    response.set_cookie(
        "sw_csrf", csrf, httponly=False, secure=secure, samesite="lax", max_age=28800, path="/"
    )
    return response


@router.get("/session")
def session_info(request: Request) -> dict[str, Any]:
    from .local import engine

    token = request.cookies.get("sw_session")
    if not token:
        return {"authenticated": False, "login_available": ready, "workspaces": []}
    with Session(engine) as db:
        try:
            user = read_session(db, token, None, mutation=False)
        except HTTPException:
            return {"authenticated": False, "login_available": ready, "workspaces": []}
        workspaces = (
            db.execute(
                text("""
            SELECT id,name,role FROM sw_list_identity_workspaces(:issuer,:subject)
        """),
                {"issuer": user.issuer, "subject": user.subject},
            )
            .mappings()
            .all()
        )
        return {
            "authenticated": True,
            "login_available": ready,
            "subject": user.subject,
            "workspaces": [dict(row) for row in workspaces],
        }


class WorkspaceInput(BaseModel):
    name: str
    seed_demo: bool = False


@router.post("/workspaces", status_code=201)
def create_workspace(request: Request, body: WorkspaceInput) -> dict[str, str]:
    from .local import engine

    token = request.cookies.get("sw_session")
    if not token:
        raise HTTPException(401, "authentication required")
    name = body.name.strip()
    if not 1 <= len(name) <= 120:
        raise HTTPException(422, "invalid workspace name")
    with Session(engine) as db, db.begin():
        identity = read_session(db, token, request.headers.get("x-csrf-token"), mutation=True)
        workspace_id = str(uuid4())
        db.execute(
            text("""
            SELECT sw_create_workspace(:id,:name,:issuer,:subject)
        """),
            {
                "id": workspace_id,
                "name": name,
                "issuer": identity.issuer,
                "subject": identity.subject,
            },
        )
        if body.seed_demo:
            seed_demo_workspace(db, workspace_id)
    return {"id": workspace_id, "name": name}


class AcceptInput(BaseModel):
    invitation_token: str


@router.post("/invitations/accept")
def accept_invitation(request: Request, body: AcceptInput) -> dict[str, str]:
    from .local import engine

    token = request.cookies.get("sw_session")
    if not token:
        raise HTTPException(401, "authentication required")
    with Session(engine) as db, db.begin():
        user = read_session(db, token, request.headers.get("x-csrf-token"), mutation=True)
        email = db.execute(
            text("""
            SELECT verified_email FROM sw_web_sessions WHERE token_hash=:hash
        """),
            {"hash": _digest(token)},
        ).scalar_one_or_none()
        invitation = (
            db.execute(
                text("""
            SELECT workspace_id,role,outcome
            FROM sw_accept_invitation(:hash,:issuer,:subject,:email)
        """),
                {
                    "hash": _digest(body.invitation_token),
                    "issuer": user.issuer,
                    "subject": user.subject,
                    "email": email,
                },
            )
            .mappings()
            .one()
        )
        if invitation["outcome"] == "existing":
            raise HTTPException(409, "already a workspace member")
        if invitation["outcome"] != "accepted":
            raise HTTPException(404, "invitation is invalid or unavailable")
        return {"workspace_id": invitation["workspace_id"], "role": invitation["role"]}


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    from .local import engine

    token = request.cookies.get("sw_session")
    if not token:
        raise HTTPException(401, "authentication required")
    with Session(engine) as db, db.begin():
        read_session(db, token, request.headers.get("x-csrf-token"), mutation=True)
        db.execute(
            text("UPDATE sw_web_sessions SET revoked_at=now() WHERE token_hash=:hash"),
            {"hash": _digest(token)},
        )
    response = Response(status_code=204)
    response.delete_cookie("sw_session", path="/")
    response.delete_cookie("sw_csrf", path="/")
    issuer = os.environ.get("SW_OIDC_ISSUER", "").rstrip("/")
    client_id = os.environ.get("SW_OIDC_CLIENT_ID", "")
    app_origin = os.environ.get("SW_APP_ORIGIN", "").rstrip("/")
    if issuer.endswith(".auth0.com") and client_id and app_origin:
        query = urlencode({"client_id": client_id, "returnTo": app_origin})
        response.headers["x-oidc-logout-url"] = f"{issuer}/v2/logout?{query}"
    return response
