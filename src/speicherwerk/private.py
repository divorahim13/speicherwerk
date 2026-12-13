"""Private workspace API. The synthetic demo remains a separate data store."""

import itertools
import json
import os
import secrets
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from typing import Annotated, Any, Literal
from uuid import uuid4

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.responses import Response

from .auth import read_session
from .calendar import market_intervals
from .domain import Battery
from .identity import Action, Identity, OIDCVerifier, authorize
from .imports import MAX_BYTES, parse_market_csv
from .market import fetch_smard_day
from .reports import csv_report, pdf_report

router = APIRouter(prefix="/v1/private/workspaces/{workspace_id}")


@lru_cache(maxsize=1)
def configured_verifier() -> OIDCVerifier:
    return OIDCVerifier(
        issuer=os.environ.get("SW_OIDC_ISSUER", ""),
        audience=os.environ.get("SW_OIDC_AUDIENCE", ""),
        jwks_url=os.environ.get("SW_OIDC_JWKS", ""),
    )


def verify_token(token: str) -> Identity:
    return configured_verifier().verify(token)


def tenant_session(
    workspace_id: str, request: Request, authorization: str | None = Header(default=None)
) -> Iterator[Session]:
    from .local import engine

    with Session(engine) as db, db.begin():
        if authorization and authorization.startswith("Bearer "):
            try:
                identity = verify_token(authorization[7:])
            except ValueError as exc:
                raise HTTPException(503, "identity provider is not configured") from exc
            except jwt.PyJWTError as exc:
                raise HTTPException(
                    401, "invalid access token", headers={"WWW-Authenticate": "Bearer"}
                ) from exc
        elif request.cookies.get("sw_session"):
            identity = read_session(
                db,
                request.cookies["sw_session"],
                request.headers.get("x-csrf-token"),
                mutation=request.method not in {"GET", "HEAD"},
            )
        else:
            raise HTTPException(
                401, "authentication required", headers={"WWW-Authenticate": "Bearer"}
            )
        db.execute(
            text("SELECT set_config('sw.workspace_id', :workspace, true)"),
            {"workspace": workspace_id},
        )
        member = db.execute(
            text("""
                SELECT role FROM sw_memberships
                WHERE workspace_id=:workspace AND issuer=:issuer AND subject=:subject
                  AND revoked_at IS NULL
            """),
            {"workspace": workspace_id, "issuer": identity.issuer, "subject": identity.subject},
        ).scalar_one_or_none()
        action: Action = "read" if request.method in {"GET", "HEAD"} else "edit"
        if not member or not authorize(member, action):
            raise HTTPException(404, "workspace or resource not found")
        db.info["workspace_role"] = member
        db.info["workspace_identity"] = identity
        # Runtime role must not own tables or bypass row security.
        safe = db.execute(
            text("""
                SELECT NOT rolsuper AND NOT rolbypassrls
                FROM pg_roles WHERE rolname='sw_m3_runtime'
            """)
        ).scalar_one_or_none()
        if safe is not True:
            raise HTTPException(503, "workspace database role unavailable")
        db.execute(text("SET LOCAL ROLE sw_m3_runtime"))
        db.execute(
            text("SELECT set_config('sw.workspace_id', :workspace, true)"),
            {"workspace": workspace_id},
        )
        yield db
        if request.method not in {"GET", "HEAD"}:
            route = getattr(request.scope.get("route"), "path", "unknown")
            db.execute(
                text("""
                INSERT INTO sw_audit_events(workspace_id,id,issuer,subject,action,resource)
                VALUES (:workspace,:id,:issuer,:subject,:action,:resource)
            """),
                {
                    "workspace": workspace_id,
                    "id": str(uuid4()),
                    "issuer": identity.issuer,
                    "subject": identity.subject,
                    "action": request.method,
                    "resource": route,
                },
            )


class AssetInput(BaseModel):
    name: str
    config: dict[str, str]


TenantDB = Annotated[Session, Depends(tenant_session)]


class InvitationInput(BaseModel):
    email: str
    role: Literal["analyst", "viewer"]


@router.get("/members")
def members(db: TenantDB) -> list[dict[str, Any]]:
    if db.info["workspace_role"] != "owner":
        raise HTTPException(403, "owner role required")
    rows = db.execute(
        text("""
        SELECT issuer,subject,role,revoked_at FROM sw_memberships ORDER BY subject
    """)
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/audit")
def audit_events(db: TenantDB) -> list[dict[str, Any]]:
    if db.info["workspace_role"] != "owner":
        raise HTTPException(403, "owner role required")
    rows = db.execute(
        text("""
        SELECT id,issuer,subject,action,resource,created_at
        FROM sw_audit_events ORDER BY created_at DESC LIMIT 100
    """)
    ).mappings()
    return [dict(row) for row in rows]


@router.post("/invitations", status_code=201)
def invite(workspace_id: str, body: InvitationInput, db: TenantDB) -> dict[str, Any]:
    if db.info["workspace_role"] != "owner":
        raise HTTPException(403, "owner role required")
    email = body.email.strip().lower()
    if len(email) > 254 or email.count("@") != 1 or any(ch.isspace() for ch in email):
        raise HTTPException(422, "invalid email")
    token = secrets.token_urlsafe(32)
    identity = db.info["workspace_identity"]
    expiry = datetime.now(UTC) + timedelta(days=7)
    db.execute(
        text("""
        INSERT INTO sw_invitations(token_hash,workspace_id,issuer,email,role,expires_at)
        VALUES (:hash,:workspace,:issuer,:email,:role,:expiry)
    """),
        {
            "hash": sha256(token.encode()).hexdigest(),
            "workspace": workspace_id,
            "issuer": identity.issuer,
            "email": email,
            "role": body.role,
            "expiry": expiry,
        },
    )
    return {"invitation_token": token, "expires_at": expiry.isoformat()}


class RevokeInput(BaseModel):
    issuer: str
    subject: str


@router.post("/members/revoke")
def revoke_member(workspace_id: str, body: RevokeInput, db: TenantDB) -> dict[str, str]:
    if db.info["workspace_role"] != "owner":
        raise HTTPException(403, "owner role required")
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:workspace, 0))"),
        {"workspace": workspace_id},
    )
    member = db.execute(
        text("""
        SELECT role FROM sw_memberships WHERE issuer=:issuer AND subject=:subject
            AND revoked_at IS NULL FOR UPDATE
    """),
        {"issuer": body.issuer, "subject": body.subject},
    ).scalar_one_or_none()
    if not member:
        raise HTTPException(404, "member not found")
    if member == "owner":
        owners = db.execute(
            text("""
            SELECT count(*) FROM sw_memberships WHERE role='owner' AND revoked_at IS NULL
        """)
        ).scalar_one()
        if owners <= 1:
            raise HTTPException(409, "cannot revoke the last owner")
    db.execute(
        text("""
        UPDATE sw_memberships SET revoked_at=now() WHERE issuer=:issuer AND subject=:subject
    """),
        {"issuer": body.issuer, "subject": body.subject},
    )
    return {"status": "revoked"}


@router.get("/assets")
def list_assets(db: TenantDB) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, asset_key, revision, name, config FROM sw_private_assets ORDER BY name, revision"
        )
    ).mappings()
    return [dict(row) for row in rows]


@router.post("/assets", status_code=201)
def create_asset(workspace_id: str, body: AssetInput, db: TenantDB) -> dict[str, str]:
    if not 1 <= len(body.name.strip()) <= 120:
        raise HTTPException(422, "invalid asset name")
    try:
        Battery(**{key: Decimal(value) for key, value in body.config.items()})
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, "invalid battery configuration") from exc
    asset_id = str(uuid4())
    db.execute(
        text("""
        INSERT INTO sw_private_assets (workspace_id,id,asset_key,revision,name,config)
        VALUES (:workspace,:id,:id,1,:name,CAST(:config AS jsonb))
    """),
        {
            "workspace": workspace_id,
            "id": asset_id,
            "name": body.name.strip(),
            "config": json.dumps(body.config),
        },
    )
    return {"id": asset_id}


@router.post("/assets/{revision_id}/revisions", status_code=201)
def revise_asset(
    workspace_id: str, revision_id: str, body: AssetInput, db: TenantDB
) -> dict[str, Any]:
    if not 1 <= len(body.name.strip()) <= 120:
        raise HTTPException(422, "invalid asset name")
    try:
        Battery(**{key: Decimal(value) for key, value in body.config.items()})
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, "invalid battery configuration") from exc
    previous = (
        db.execute(
            text("""
        SELECT asset_key, revision FROM sw_private_assets WHERE id=:id FOR UPDATE
    """),
            {"id": revision_id},
        )
        .mappings()
        .one_or_none()
    )
    if previous is None:
        raise HTTPException(404, "revision not found")
    latest = db.execute(
        text("""
        SELECT max(revision) FROM sw_private_assets WHERE asset_key=:key
    """),
        {"key": previous["asset_key"]},
    ).scalar_one()
    if previous["revision"] != latest:
        raise HTTPException(409, "asset revision changed")
    new_id = str(uuid4())
    db.execute(
        text("""
        INSERT INTO sw_private_assets (workspace_id,id,asset_key,revision,name,config)
        VALUES (:workspace,:id,:key,:revision,:name,CAST(:config AS jsonb))
    """),
        {
            "workspace": workspace_id,
            "id": new_id,
            "key": previous["asset_key"],
            "revision": latest + 1,
            "name": body.name.strip(),
            "config": json.dumps(body.config),
        },
    )
    return {"id": new_id, "revision": latest + 1}


class RunInput(BaseModel):
    asset_id: str
    snapshot_id: str
    reserve_soc: Decimal = Field(ge=0, le=1)
    strategy: Literal["milp", "idle", "rule_based"] = "milp"


class BacktestInput(BaseModel):
    asset_id: str
    snapshot_ids: list[str] = Field(min_length=1, max_length=31)
    reserve_soc: Decimal = Field(ge=0, le=1)
    strategy: Literal["milp", "idle", "rule_based"] = "milp"


@router.post("/backtests", status_code=202)
def create_backtest(
    workspace_id: str,
    body: BacktestInput,
    db: TenantDB,
    idempotency_key: str = Header(min_length=1, max_length=100),
) -> dict[str, Any]:
    if len(set(body.snapshot_ids)) != len(body.snapshot_ids):
        raise HTTPException(422, "duplicate snapshots")
    if (
        db.execute(
            text("SELECT id FROM sw_private_assets WHERE id=:id"), {"id": body.asset_id}
        ).scalar_one_or_none()
        is None
    ):
        raise HTTPException(404, "asset not found")
    rows = (
        db.execute(
            text("""
        SELECT id,day FROM sw_private_snapshots WHERE id=ANY(:ids) ORDER BY day
    """),
            {"ids": body.snapshot_ids},
        )
        .mappings()
        .all()
    )
    if len(rows) != len(body.snapshot_ids):
        raise HTTPException(404, "snapshot not found")
    if any(
        right["day"] != left["day"] + timedelta(days=1) for left, right in itertools.pairwise(rows)
    ):
        raise HTTPException(422, "market days must be consecutive")
    request_hash = sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    backtest_id = str(uuid4())
    inserted = db.execute(
        text("""
        INSERT INTO sw_backtests(workspace_id,id,asset_id,idempotency_key,request_hash,reserve_soc,strategy)
        VALUES (:workspace,:id,:asset,:key,:hash,:reserve,:strategy)
        ON CONFLICT (workspace_id,idempotency_key) DO NOTHING RETURNING id
    """),
        {
            "workspace": workspace_id,
            "id": backtest_id,
            "asset": body.asset_id,
            "key": idempotency_key,
            "hash": request_hash,
            "reserve": body.reserve_soc,
            "strategy": body.strategy,
        },
    ).scalar_one_or_none()
    if not inserted:
        existing = (
            db.execute(
                text("""
            SELECT id,request_hash FROM sw_backtests WHERE idempotency_key=:key
        """),
                {"key": idempotency_key},
            )
            .mappings()
            .one()
        )
        if existing["request_hash"] != request_hash:
            raise HTTPException(409, "idempotency key already used")
        return {"id": existing["id"], "status": "queued"}
    for row in rows:
        daily = create_private_run(
            workspace_id,
            RunInput(
                asset_id=body.asset_id,
                snapshot_id=row["id"],
                reserve_soc=body.reserve_soc,
                strategy=body.strategy,
            ),
            db,
            idempotency_key=f"bt:{backtest_id}:{row['day'].isoformat()}",
        )
        db.execute(
            text("""
            INSERT INTO sw_backtest_days(workspace_id,backtest_id,day,run_id)
            VALUES (:workspace,:backtest,:day,:run)
        """),
            {
                "workspace": workspace_id,
                "backtest": backtest_id,
                "day": row["day"],
                "run": daily["id"],
            },
        )
    return {"id": backtest_id, "status": "queued"}


@router.get("/backtests")
def list_backtests(db: TenantDB) -> list[dict[str, Any]]:
    rows = db.execute(
        text("""
        SELECT id,asset_id,reserve_soc,strategy,created_at FROM sw_backtests
        ORDER BY created_at DESC LIMIT 50
    """)
    ).mappings()
    return [dict(row) for row in rows]


def _format_decimal(value: Decimal) -> str:
    rendered = format(value, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


@router.get("/backtests/{backtest_id}")
def get_backtest(backtest_id: str, db: TenantDB) -> dict[str, Any]:
    found = db.execute(
        text("SELECT id FROM sw_backtests WHERE id=:id FOR UPDATE"), {"id": backtest_id}
    ).scalar_one_or_none()
    if not found:
        raise HTTPException(404, "backtest not found")
    rows = (
        db.execute(
            text("""
        SELECT d.day,r.id,r.status,r.result,r.message
        FROM sw_backtest_days d JOIN sw_private_runs r
          ON r.workspace_id=d.workspace_id AND r.id=d.run_id
        WHERE d.backtest_id=:id ORDER BY d.day
    """),
            {"id": backtest_id},
        )
        .mappings()
        .all()
    )
    complete = bool(rows) and all(row["status"] == "succeeded" and row["result"] for row in rows)
    failed_days = sum(1 for row in rows if row["status"] in ("failed", "timed_out"))
    total = (
        sum((Decimal(row["result"]["margin_eur"]) for row in rows), Decimal(0))
        if complete
        else None
    )
    return {
        "id": backtest_id,
        "complete": complete,
        "failed_days": failed_days,
        "total_margin_eur": _format_decimal(total) if total is not None else None,
        "assumption": "known historical prices; no cross-midnight arbitrage",
        "days": [
            {
                "day": row["day"],
                "run_id": row["id"],
                "status": row["status"],
                "margin_eur": row["result"]["margin_eur"] if row["result"] else None,
                "message": row["message"],
            }
            for row in rows
        ],
    }


@router.post("/backtests/{backtest_id}/retry", status_code=202)
def retry_backtest(workspace_id: str, backtest_id: str, db: TenantDB) -> dict[str, int]:
    """Replace only failed daily runs, retaining the previous runs for history."""
    if not db.execute(
        text("SELECT id FROM sw_backtests WHERE id=:id"), {"id": backtest_id}
    ).scalar_one_or_none():
        raise HTTPException(404, "backtest not found")
    failed = (
        db.execute(
            text("""
            SELECT d.day,r.asset_id,r.snapshot_id,r.reserve_soc,r.strategy
            FROM sw_backtest_days d JOIN sw_private_runs r
              ON r.workspace_id=d.workspace_id AND r.id=d.run_id
            WHERE d.backtest_id=:id AND r.status IN ('failed','timed_out')
            ORDER BY d.day FOR UPDATE OF d
        """),
            {"id": backtest_id},
        )
        .mappings()
        .all()
    )
    for row in failed:
        replacement = create_private_run(
            workspace_id,
            RunInput(
                asset_id=row["asset_id"],
                snapshot_id=row["snapshot_id"],
                reserve_soc=row["reserve_soc"],
                strategy=row["strategy"],
            ),
            db,
            idempotency_key=f"retry:{uuid4()}",
        )
        db.execute(
            text("""
                UPDATE sw_backtest_days SET run_id=:run
                WHERE backtest_id=:id AND day=:day
            """),
            {"run": replacement["id"], "id": backtest_id, "day": row["day"]},
        )
    return {"retried_days": len(failed)}


@router.post("/runs", status_code=202)
def create_private_run(
    workspace_id: str,
    body: RunInput,
    db: TenantDB,
    idempotency_key: str = Header(min_length=1, max_length=100),
) -> dict[str, Any]:
    asset = db.execute(
        text("SELECT config FROM sw_private_assets WHERE id=:id"), {"id": body.asset_id}
    ).scalar_one_or_none()
    snapshot = db.execute(
        text("SELECT day FROM sw_private_snapshots WHERE id=:id"), {"id": body.snapshot_id}
    ).scalar_one_or_none()
    if asset is None or snapshot is None:
        raise HTTPException(404, "asset or snapshot not found")
    try:
        config = {key: Decimal(value) for key, value in asset.items()}
        config["reserve_soc"] = body.reserve_soc
        Battery(**config)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, "invalid reserve") from exc
    times = (
        db.execute(
            text("""
        SELECT start_utc FROM sw_private_prices WHERE snapshot_id=:id ORDER BY start_utc
    """),
            {"id": body.snapshot_id},
        )
        .scalars()
        .all()
    )
    if tuple(times) != market_intervals(snapshot):
        raise HTTPException(422, "incomplete snapshot")
    request_hash = sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    new_id = str(uuid4())
    inserted = db.execute(
        text("""
        INSERT INTO sw_private_runs (workspace_id,id,asset_id,snapshot_id,reserve_soc,strategy,
                                     idempotency_key,request_hash,status)
        VALUES (:workspace,:id,:asset,:snapshot,:reserve,:strategy,:key,:hash,'queued')
        ON CONFLICT (workspace_id,idempotency_key) DO NOTHING RETURNING id
    """),
        {
            "workspace": workspace_id,
            "id": new_id,
            "asset": body.asset_id,
            "snapshot": body.snapshot_id,
            "reserve": body.reserve_soc,
            "strategy": body.strategy,
            "key": idempotency_key,
            "hash": request_hash,
        },
    ).scalar_one_or_none()
    if inserted:
        from .local import wake_embedded_worker

        wake_embedded_worker()
        return {"id": new_id, "status": "queued"}
    previous = (
        db.execute(
            text("""
        SELECT id,request_hash,status FROM sw_private_runs WHERE idempotency_key=:key
    """),
            {"key": idempotency_key},
        )
        .mappings()
        .one()
    )
    if previous["request_hash"] != request_hash:
        raise HTTPException(409, "idempotency key already used")
    return {"id": previous["id"], "status": previous["status"]}


@router.get("/runs")
def list_private_runs(db: TenantDB) -> list[dict[str, Any]]:
    rows = db.execute(
        text("""
        SELECT id,asset_id,snapshot_id,reserve_soc,strategy,status,attempt,created_at,message,
               result->>'margin_eur' AS margin_eur
        FROM sw_private_runs ORDER BY created_at DESC LIMIT 50
    """)
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/runs/{run_id}")
def get_private_run(run_id: str, db: TenantDB) -> dict[str, Any]:
    row = (
        db.execute(
            text("""
        SELECT id,asset_id,snapshot_id,reserve_soc,strategy,status,attempt,created_at,result,message
        FROM sw_private_runs WHERE id=:id
    """),
            {"id": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        raise HTTPException(404, "run not found")
    return dict(row)


@router.get("/runs/{run_id}/export/{file_format}")
def export_private_run(run_id: str, file_format: str, db: TenantDB) -> Response:
    run = get_private_run(run_id, db)
    if run["status"] != "succeeded" or not run["result"]:
        raise HTTPException(409, "run is not complete")
    source = (
        db.execute(
            text("""
        SELECT day,source,checksum,allow_export FROM sw_private_snapshots WHERE id=:id
    """),
            {"id": run["snapshot_id"]},
        )
        .mappings()
        .one()
    )
    if not source["allow_export"]:
        raise HTTPException(403, "export is not enabled for this source")
    asset = db.execute(
        text("SELECT config FROM sw_private_assets WHERE id=:id"), {"id": run["asset_id"]}
    ).scalar_one()
    report = {**run, "asset_revision_id": run["asset_id"]}
    if file_format == "csv":
        content, media = csv_report(report), "text/csv; charset=utf-8"
    elif file_format == "pdf":
        content = pdf_report(
            report, source["day"].isoformat(), source["source"], asset, source["checksum"]
        )
        media = "application/pdf"
    else:
        raise HTTPException(404, "unknown format")
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="speicherwerk-{run_id}.{file_format}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/compare")
def compare_private_runs(a: str, b: str, db: TenantDB) -> dict[str, Any]:
    left, right = get_private_run(a, db), get_private_run(b, db)
    if left["snapshot_id"] != right["snapshot_id"]:
        raise HTTPException(422, "snapshots do not match")
    if left["status"] != "succeeded" or right["status"] != "succeeded":
        raise HTTPException(409, "runs are not complete")
    difference = Decimal(right["result"]["margin_eur"]) - Decimal(left["result"]["margin_eur"])
    return {"a": left, "b": right, "difference_eur": str(difference)}


@router.post("/runs/{run_id}/cancel", status_code=202)
def cancel_private_run(run_id: str, db: TenantDB) -> dict[str, str]:
    status = db.execute(
        text("""
        UPDATE sw_private_runs SET status=CASE
            WHEN status='queued' THEN 'cancelled' ELSE 'cancel_requested' END
        WHERE id=:id AND status IN ('queued','running') RETURNING status
    """),
        {"id": run_id},
    ).scalar_one_or_none()
    if not status:
        raise HTTPException(409, "run not found or no longer cancellable")
    return {"status": status}


@router.get("/snapshots")
def snapshots(db: TenantDB) -> list[dict[str, Any]]:
    rows = db.execute(
        text("""
        SELECT id, day, checksum, source, allow_export, created_at FROM sw_private_snapshots
        ORDER BY day DESC LIMIT 100
    """)
    ).mappings()
    return [dict(row) for row in rows]


def _store_private_snapshot(
    db: Session,
    workspace_id: str,
    day: date,
    checksum: str,
    rows: tuple[tuple[datetime, Decimal], ...],
    source: str,
    allow_export: bool,
) -> tuple[str, bool]:
    snapshot_id = str(uuid4())
    existing = db.execute(
        text("""
        INSERT INTO sw_private_snapshots (workspace_id,id,day,checksum,source,allow_export)
        VALUES (:workspace,:id,:day,:checksum,:source,:allow_export)
        ON CONFLICT (workspace_id,checksum) DO NOTHING RETURNING id
    """),
        {
            "workspace": workspace_id,
            "id": snapshot_id,
            "day": day,
            "checksum": checksum,
            "source": source,
            "allow_export": allow_export,
        },
    ).scalar_one_or_none()
    if not existing:
        existing_id = db.execute(
            text("""
            SELECT id FROM sw_private_snapshots WHERE workspace_id=:workspace AND checksum=:checksum
        """),
            {"workspace": workspace_id, "checksum": checksum},
        ).scalar_one()
        return str(existing_id), True
    db.execute(
        text("""
        INSERT INTO sw_private_prices (workspace_id,snapshot_id,start_utc,price_eur_mwh)
        VALUES (:workspace,:snapshot,:start,:price)
    """),
        [
            {"workspace": workspace_id, "snapshot": snapshot_id, "start": stamp, "price": price}
            for stamp, price in rows
        ],
    )
    return snapshot_id, False


@router.post("/imports", status_code=201)
async def import_csv(
    workspace_id: str, day: date, request: Request, db: TenantDB, allow_export: bool = False
) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0] != "text/csv":
        raise HTTPException(415, "text/csv required")
    contents = bytearray()
    async for chunk in request.stream():
        contents.extend(chunk)
        if len(contents) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds size limit")
    try:
        parsed = parse_market_csv(bytes(contents), day)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    snapshot_id, duplicate = _store_private_snapshot(
        db, workspace_id, day, parsed.checksum, parsed.rows, "user_csv", allow_export
    )
    if duplicate:
        return {"id": snapshot_id, "intervals": len(parsed.rows), "duplicate_import": True}
    return {
        "id": snapshot_id,
        "intervals": len(parsed.rows),
        "duplicate_import": False,
        "duplicate_rows": parsed.duplicates,
    }


@router.post("/imports/smard", status_code=201)
def import_smard(
    workspace_id: str, day: date, db: TenantDB, allow_export: bool = True
) -> dict[str, Any]:
    import httpx

    try:
        with httpx.Client(trust_env=False) as client:
            market_day = fetch_smard_day(client, day)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "SMARD market feed unavailable") from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    snapshot_id, duplicate = _store_private_snapshot(
        db,
        workspace_id,
        day,
        market_day.checksum,
        market_day.rows,
        "smard_de_lu",
        allow_export,
    )
    return {
        "id": snapshot_id,
        "intervals": len(market_day.rows),
        "duplicate_import": duplicate,
        "source_label": market_day.source,
        "delayed": market_day.delayed,
    }
