"""M2 local service with synthetic data and a separate worker."""

import json
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse, Response

from .calendar import market_intervals
from .connector import read_simulator
from .db import AssetRevision, Price, Run, Snapshot, Telemetry, normalize_db_url
from .device_ingest import TelemetryIngestInput, normalize_ingest, verify_device_token
from .domain import Battery
from .market import SMARD_SOURCE_LABEL, fetch_smard_day
from .metrics_push import maybe_push_metrics
from .reports import csv_report, pdf_report
from .simulator import freshness
from .strategies import idle, optimize, rule_based

URL = normalize_db_url(
    os.environ.get("SW_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "postgresql+psycopg://swlocal@127.0.0.1:55432/postgres"
)
engine = create_engine(URL, pool_pre_ping=True)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if os.environ.get("SW_AUTO_SEED", "").strip() == "1":
        try:
            seed()
        except SQLAlchemyError:
            log.exception("auto-seed on startup failed")
    if os.environ.get("SW_EMBEDDED_WORKER", "").strip() == "1":
        wake_embedded_worker()
    yield


app = FastAPI(title="SpeicherWerk local M2", version="0.2.0", lifespan=_lifespan)
CONFIG = {
    "capacity_kwh": "100",
    "charge_kw": "100",
    "discharge_kw": "100",
    "min_soc": "0.1",
    "max_soc": "0.9",
    "reserve_soc": "0.1",
    "initial_soc": "0.5",
    "charge_efficiency": "1",
    "discharge_efficiency": "1",
    "degradation_eur_mwh": "10",
}
log = logging.getLogger(__name__)
REQUESTS = Counter(
    "speicherwerk_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
LATENCY = Histogram(
    "speicherwerk_http_request_seconds", "HTTP request duration", ["method", "route"]
)
QUEUE = Gauge("speicherwerk_queued_jobs", "Queued synthetic optimization jobs")
PRIVATE_QUEUE = Gauge("speicherwerk_private_queued_jobs", "Queued private optimization jobs")
DEVICE_INGEST = Counter(
    "speicherwerk_device_ingest_total", "Hardware telemetry ingest events", ["source", "outcome"]
)


def _allowed_hosts() -> set[str]:
    hosts = {"127.0.0.1", "localhost", "testserver"}
    extra = os.environ.get("SW_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower()
        if cleaned:
            hosts.add(cleaned)
    for var in ("SW_API_ORIGIN", "SW_APP_ORIGIN"):
        raw = os.environ.get(var, "").strip()
        if raw:
            parsed_host = urlparse(raw).hostname
            if parsed_host:
                hosts.add(parsed_host.lower())
    return hosts


_WORKER_WAKE = threading.Event()
_WORKER_STARTED = threading.Event()


def _embedded_worker_loop() -> None:
    from .private_worker import private_work_once

    while True:
        _WORKER_WAKE.wait()
        _WORKER_WAKE.clear()
        try:
            while work_once() or private_work_once():
                pass
        except (OSError, SQLAlchemyError):
            log.exception("embedded worker iteration failed")


def wake_embedded_worker() -> None:
    """Wake the in-process event-driven worker when SW_EMBEDDED_WORKER=1."""
    if os.environ.get("SW_EMBEDDED_WORKER", "").strip() != "1":
        return
    if not _WORKER_STARTED.is_set():
        _WORKER_STARTED.set()
        threading.Thread(
            target=_embedded_worker_loop, name="sw-embedded-worker", daemon=True
        ).start()
    _WORKER_WAKE.set()


@app.middleware("http")
async def local_only(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    host = request.headers.get("host", "").split(":")[0].lower()
    origin = request.headers.get("origin")
    if host not in _allowed_hosts():
        return JSONResponse(status_code=403, content={"detail": "host access not allowed"})
    if origin:
        parsed = urlparse(origin)
        configured = {
            os.environ.get(v, "").rstrip("/")
            for v in ("SW_APP_ORIGIN", "SW_API_ORIGIN")
            if os.environ.get(v, "").strip()
        }
        if origin.rstrip("/") not in configured and (
            parsed.scheme != "http"
            or parsed.hostname not in {"localhost", "127.0.0.1"}
            or parsed.port not in {3000, 8008}
        ):
            return JSONResponse(status_code=403, content={"detail": "origin not allowed"})
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.url.path.startswith(("/auth/", "/v1/private/")):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("Pragma", "no-cache")
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUESTS.labels(request.method, route, str(status)).inc()
        LATENCY.labels(request.method, route).observe(time.perf_counter() - started)
        maybe_push_metrics(_refresh_queue_gauges)


def _refresh_queue_gauges() -> None:
    try:
        with engine.connect() as connection:
            queued = connection.execute(
                text("SELECT count(*) FROM runs WHERE status='queued'")
            ).scalar_one()
            private_queued = connection.execute(
                text("SELECT sw_private_queue_depth()")
            ).scalar_one()
        QUEUE.set(queued)
        PRIVATE_QUEUE.set(private_queued)
    except SQLAlchemyError:
        log.debug("queue gauge refresh skipped")


def seed() -> None:
    with Session(engine) as db:
        if not db.scalar(select(AssetRevision).limit(1)):
            db.add(
                AssetRevision(
                    asset_id="synthetic-asset", revision=1, name="Beispielspeicher", config=CONFIG
                )
            )
        for day in (date(2026, 12, 13), date(2026, 3, 29), date(2026, 10, 25)):
            stamps = market_intervals(day)
            values = [Decimal(150)] + [Decimal(30)] * (len(stamps) - 1)
            digest = sha256(
                json.dumps([day.isoformat(), [str(v) for v in values]]).encode()
            ).hexdigest()
            snapshot = db.scalar(select(Snapshot).where(Snapshot.checksum == digest))
            if not snapshot:
                snapshot = Snapshot(day=day, label="Synthetische Preise", checksum=digest)
                db.add(snapshot)
                db.flush()
                db.add_all(
                    [
                        Price(snapshot_id=snapshot.id, start_utc=t, eur_mwh=p)
                        for t, p in zip(stamps, values, strict=True)
                    ]
                )
        db.commit()


def battery_from(config: dict[str, str], reserve: Decimal) -> Battery:
    return replace(Battery(**{k: Decimal(v) for k, v in config.items()}), reserve_soc=reserve)


class RunRequest(BaseModel):
    asset_revision_id: str
    snapshot_id: str
    reserve_soc: Decimal = Field(ge=0, le=1)
    strategy: str = "milp"


class RevisionRequest(BaseModel):
    base_revision_id: str
    config: dict[str, str]


@app.get("/healthz")
def health() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "database unavailable") from exc
    return {"status": "ok", "scope": "database"}


@app.get("/metrics")
def metrics() -> Response:
    try:
        with engine.connect() as connection:
            queued = connection.execute(
                text("SELECT count(*) FROM runs WHERE status='queued'")
            ).scalar_one()
            private_queued = connection.execute(
                text("SELECT sw_private_queue_depth()")
            ).scalar_one()
        QUEUE.set(queued)
        PRIVATE_QUEUE.set(private_queued)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "database unavailable") from exc
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.get("/v1/simulator")
def simulated_telemetry() -> dict[str, Any]:
    connected = False
    try:
        with httpx.Client(trust_env=False) as client:
            reading = read_simulator(client, datetime.now(UTC))
        with Session(engine) as db:
            db.execute(
                insert(Telemetry)
                .values(
                    event_id=reading.event_id,
                    measured_at=reading.timestamp,
                    received_at=reading.received_at,
                    soc_percent=reading.soc_percent,
                    power_kw=reading.power_kw,
                )
                .on_conflict_do_nothing(index_elements=["event_id"])
            )
            db.commit()
        connected = True
    except (httpx.HTTPError, ValueError):
        log.warning("simulator unavailable or invalid")
    with Session(engine) as db:
        latest = db.scalar(select(Telemetry).order_by(Telemetry.measured_at.desc()).limit(1))
        if latest is None:
            return {"source": "simulated", "status": "offline", "sample": None}
        quality = freshness(latest.measured_at, datetime.now(UTC))
        return {
            "source": "simulated",
            "status": quality if connected else "offline",
            "sample": {
                "timestamp": latest.measured_at.isoformat(),
                "received_at": latest.received_at.isoformat(),
                "soc_percent": str(latest.soc_percent),
                "power_kw": str(latest.power_kw),
                "quality": quality,
            },
        }


@app.post("/v1/devices/telemetry", status_code=201)
def ingest_device_telemetry(
    body: TelemetryIngestInput,
    request: Request,
    authorization: str | None = Header(default=None),
    x_device_token: str | None = Header(default=None),
) -> dict[str, Any]:
    host = request.headers.get("host", "").split(":")[0]
    try:
        verify_device_token(host, authorization, x_device_token)
    except PermissionError as exc:
        DEVICE_INGEST.labels(body.source, "rejected").inc()
        raise HTTPException(401, str(exc)) from exc
    try:
        reading = normalize_ingest(body, datetime.now(UTC))
    except ValueError as exc:
        DEVICE_INGEST.labels(body.source, "invalid").inc()
        raise HTTPException(422, str(exc)) from exc
    with Session(engine) as db:
        inserted = db.execute(
            insert(Telemetry)
            .values(
                event_id=reading.event_id,
                measured_at=reading.measured_at,
                received_at=reading.received_at,
                soc_percent=reading.soc_percent,
                power_kw=reading.power_kw,
                source=reading.source,
                asset_id=reading.asset_id,
                voltage_v=reading.voltage_v,
                current_a=reading.current_a,
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
            .returning(Telemetry.event_id)
        ).scalar_one_or_none()
        db.commit()
    duplicate = inserted is None
    DEVICE_INGEST.labels(reading.source, "duplicate" if duplicate else "accepted").inc()
    return {
        "accepted": True,
        "duplicate": duplicate,
        "event_id": reading.event_id,
        "source": reading.source,
        "asset_id": reading.asset_id,
        "quality": reading.quality,
    }


@app.get("/v1/telemetry/history")
def telemetry_history(limit: int = 60, source: str | None = None) -> dict[str, Any]:
    capped = max(1, min(limit, 240))
    now = datetime.now(UTC)
    with Session(engine) as db:
        stmt = select(Telemetry).order_by(Telemetry.measured_at.desc()).limit(capped)
        if source:
            stmt = (
                select(Telemetry)
                .where(Telemetry.source == source)
                .order_by(Telemetry.measured_at.desc())
                .limit(capped)
            )
        rows = list(reversed(db.scalars(stmt).all()))
    if not rows:
        return {"status": "offline", "latest": None, "samples": []}
    latest = rows[-1]
    age = (now - latest.measured_at).total_seconds()
    quality = "offline" if age < 0 or age > 60 else "stale" if age > 15 else "current"
    return {
        "status": quality,
        "latest": {
            "event_id": latest.event_id,
            "source": latest.source,
            "asset_id": latest.asset_id,
            "timestamp": latest.measured_at.isoformat(),
            "received_at": latest.received_at.isoformat(),
            "soc_percent": str(latest.soc_percent),
            "power_kw": str(latest.power_kw),
            "voltage_v": str(latest.voltage_v) if latest.voltage_v is not None else None,
            "current_a": str(latest.current_a) if latest.current_a is not None else None,
            "quality": quality,
        },
        "samples": [
            {
                "event_id": row.event_id,
                "source": row.source,
                "asset_id": row.asset_id,
                "timestamp": row.measured_at.isoformat(),
                "soc_percent": str(row.soc_percent),
                "power_kw": str(row.power_kw),
                "voltage_v": str(row.voltage_v) if row.voltage_v is not None else None,
                "current_a": str(row.current_a) if row.current_a is not None else None,
            }
            for row in rows
        ],
    }


@app.post("/v1/market/smard", status_code=201)
def fetch_public_smard(day: date) -> dict[str, Any]:
    try:
        with httpx.Client(trust_env=False) as client:
            market_day = fetch_smard_day(client, day)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "SMARD market feed unavailable") from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    with Session(engine) as db:
        existing = db.scalar(select(Snapshot).where(Snapshot.checksum == market_day.checksum))
        if existing:
            return {
                "id": existing.id,
                "day": existing.day.isoformat(),
                "label": existing.label,
                "intervals": len(market_day.rows),
                "duplicate": True,
                "delayed": market_day.delayed,
            }
        snapshot = Snapshot(day=day, label=market_day.source, checksum=market_day.checksum)
        db.add(snapshot)
        db.flush()
        db.add_all(
            [
                Price(snapshot_id=snapshot.id, start_utc=stamp, eur_mwh=eur)
                for stamp, eur in market_day.rows
            ]
        )
        db.commit()
        return {
            "id": snapshot.id,
            "day": snapshot.day.isoformat(),
            "label": snapshot.label,
            "intervals": len(market_day.rows),
            "duplicate": False,
            "delayed": market_day.delayed,
        }


def show_run(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "status": run.status,
        "reserve_soc": str(run.reserve_soc),
        "asset_revision_id": run.asset_revision_id,
        "snapshot_id": run.snapshot_id,
        "strategy": run.strategy,
        "created_at": run.created_at.isoformat(),
        "attempt": run.attempt,
        "result": run.result,
        "message": run.message,
    }


@app.get("/v1/catalog")
def catalog() -> dict[str, Any]:
    with Session(engine) as db:
        assets = db.scalars(select(AssetRevision)).all()
        snapshots = db.scalars(select(Snapshot)).all()
        return {
            "assets": [
                {"id": a.id, "name": a.name, "revision": a.revision, "config": a.config}
                for a in assets
            ],
            "snapshots": [
                {"id": s.id, "day": s.day.isoformat(), "label": s.label, "checksum": s.checksum}
                for s in snapshots
            ],
        }


@app.post("/v1/assets/revisions", status_code=201)
def create_revision(body: RevisionRequest) -> dict[str, Any]:
    with Session(engine) as db:
        base = db.scalar(
            select(AssetRevision).where(AssetRevision.id == body.base_revision_id).with_for_update()
        )
        if not base:
            raise HTTPException(404, "revision not found")
        latest = db.scalar(
            select(AssetRevision)
            .where(AssetRevision.asset_id == base.asset_id)
            .order_by(AssetRevision.revision.desc())
            .limit(1)
        )
        if not latest or latest.id != base.id:
            raise HTTPException(409, "asset revision changed")
        try:
            battery_from(body.config, Decimal(body.config["reserve_soc"]))
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            raise HTTPException(422, "invalid battery configuration") from exc
        revision = AssetRevision(
            asset_id=base.asset_id, revision=base.revision + 1, name=base.name, config=body.config
        )
        db.add(revision)
        db.commit()
        return {"id": revision.id, "revision": revision.revision, "config": revision.config}


@app.post("/v1/runs", status_code=202)
def create_run(
    body: RunRequest, idempotency_key: str = Header(min_length=1, max_length=100)
) -> dict[str, Any]:
    if body.strategy not in {"idle", "rule_based", "milp"}:
        raise HTTPException(422, "unknown strategy")
    canonical = body.model_dump(mode="json")
    digest = sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()
    with Session(engine) as db:
        existing = db.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
        if existing:
            if existing.request_hash != digest:
                raise HTTPException(409, "idempotency key already used")
            return show_run(existing)
        asset = db.get(AssetRevision, body.asset_revision_id)
        snap = db.get(Snapshot, body.snapshot_id)
        if not asset or not snap:
            raise HTTPException(404, "asset or snapshot not found")
        try:
            battery_from(asset.config, body.reserve_soc)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        stamps = db.scalars(
            select(Price.start_utc).where(Price.snapshot_id == snap.id).order_by(Price.start_utc)
        ).all()
        if tuple(stamps) != market_intervals(snap.day):
            raise HTTPException(422, "incomplete price snapshot")
        run = Run(
            idempotency_key=idempotency_key,
            request_hash=digest,
            asset_revision_id=asset.id,
            snapshot_id=snap.id,
            reserve_soc=body.reserve_soc,
            strategy=body.strategy,
            created_at=datetime.now(UTC),
            status="queued",
        )
        db.add(run)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
            if not existing or existing.request_hash != digest:
                raise HTTPException(409, "idempotency key already used") from None
            return show_run(existing)
        db.refresh(run)
        wake_embedded_worker()
        return show_run(run)


@app.get("/v1/runs")
def list_runs() -> list[dict[str, Any]]:
    with Session(engine) as db:
        return [
            show_run(r) for r in db.scalars(select(Run).order_by(Run.created_at.desc()).limit(20))
        ]


@app.get("/v1/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    with Session(engine) as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "run not found")
        return show_run(run)


@app.get("/v1/runs/{run_id}/export/{file_format}")
def export_synthetic(run_id: str, file_format: str) -> Response:
    with Session(engine) as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "run not found")
        snapshot = db.get(Snapshot, run.snapshot_id)
        if not snapshot or snapshot.label not in {"Synthetische Preise", SMARD_SOURCE_LABEL}:
            raise HTTPException(403, "source not permitted for synthetic export")
        if run.status != "succeeded" or not run.result:
            raise HTTPException(409, "run is not complete")
        if file_format == "csv":
            content = csv_report(show_run(run))
            media = "text/csv; charset=utf-8"
        elif file_format == "pdf":
            asset = db.get(AssetRevision, run.asset_revision_id)
            if not asset:
                raise HTTPException(409, "asset revision missing")
            content = pdf_report(
                show_run(run),
                snapshot.day.isoformat(),
                snapshot.label,
                asset.config,
                snapshot.checksum,
            )
            media = "application/pdf"
        else:
            raise HTTPException(404, "unknown format")
        return Response(
            content,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="speicherwerk-{run.id}.{file_format}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


@app.post("/v1/runs/{run_id}/cancel", status_code=202)
def cancel_run(run_id: str) -> dict[str, Any]:
    with Session(engine) as db:
        run = db.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if not run:
            raise HTTPException(404, "run not found")
        if run.status == "queued":
            run.status = "cancelled"
        elif run.status == "running":
            run.status = "cancel_requested"
        else:
            raise HTTPException(409, "run already final or cancellation requested")
        db.commit()
        return show_run(run)


@app.post("/v1/runs/{run_id}/rerun", status_code=202)
def rerun(
    run_id: str, idempotency_key: str = Header(min_length=1, max_length=100)
) -> dict[str, Any]:
    with Session(engine) as db:
        run = db.get(Run, run_id)
        if not run:
            raise HTTPException(404, "run not found")
        body = RunRequest(
            asset_revision_id=run.asset_revision_id,
            snapshot_id=run.snapshot_id,
            reserve_soc=run.reserve_soc,
            strategy=run.strategy,
        )
    return create_run(body, idempotency_key)


@app.get("/v1/compare")
def compare(a: str, b: str) -> dict[str, Any]:
    with Session(engine) as db:
        left, right = db.get(Run, a), db.get(Run, b)
        if not left or not right:
            raise HTTPException(404, "run not found")
        if (
            left.status != "succeeded"
            or right.status != "succeeded"
            or not left.result
            or not right.result
        ):
            raise HTTPException(409, "runs are not complete")
        if left.snapshot_id != right.snapshot_id:
            raise HTTPException(422, "snapshots do not match")
        return {
            "a": show_run(left),
            "b": show_run(right),
            "difference_eur": str(
                Decimal(str(right.result["margin_eur"])) - Decimal(str(left.result["margin_eur"]))
            ),
        }


def renew_lease(run_id: str, attempt: int, stop: threading.Event) -> None:
    while not stop.wait(15):
        try:
            now = datetime.now(UTC)
            with Session(engine) as db:
                changed = db.execute(
                    update(Run)
                    .where(
                        Run.id == run_id,
                        Run.attempt == attempt,
                        Run.status == "running",
                        Run.lease_until > now,
                    )
                    .values(lease_until=now + timedelta(seconds=60))
                    .returning(Run.id)
                )
                updated_id = changed.scalar_one_or_none()
                db.commit()
                if updated_id is None:
                    return
        except (OSError, SQLAlchemyError):
            # A transient database outage must be visible. Expiry prevents stale publication.
            log.exception("worker lease renewal failed for %s", run_id)
            return


def work_once() -> bool:
    now = datetime.now(UTC)
    with Session(engine) as db:
        run = db.scalar(
            select(Run)
            .where(
                or_(
                    (Run.status == "queued")
                    & or_(Run.available_at.is_(None), Run.available_at <= now),
                    (Run.status.in_(["running", "cancel_requested"])) & (Run.lease_until < now),
                )
            )
            .order_by(Run.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not run:
            return False
        if run.status == "cancel_requested":
            run.status = "cancelled"
            db.commit()
            return True
        run.status, run.attempt, run.lease_until = (
            "running",
            run.attempt + 1,
            now + timedelta(seconds=60),
        )
        run_id, attempt = run.id, run.attempt
        asset = db.get(AssetRevision, run.asset_revision_id)
        if not asset:
            run.status, run.message = "failed", "asset revision missing"
            db.commit()
            return True
        rows = db.scalars(
            select(Price).where(Price.snapshot_id == run.snapshot_id).order_by(Price.start_utc)
        ).all()
        battery = battery_from(asset.config, run.reserve_soc)
        prices = tuple(row.eur_mwh for row in rows)
        timestamps = [row.start_utc.isoformat() for row in rows]
        strategy = run.strategy
        db.commit()
    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(
        target=renew_lease, args=(run_id, attempt, stop_heartbeat), daemon=True
    )
    heartbeat.start()
    try:
        outcome = {"milp": optimize, "idle": idle, "rule_based": rule_based}[strategy](
            battery, prices
        )
        result: dict[str, object] | None = None
        if outcome.report and outcome.dispatch:
            result = {
                "margin_eur": str(outcome.report.margin_eur),
                "sales_eur": str(outcome.report.sales_eur),
                "purchase_eur": str(outcome.report.purchase_eur),
                "degradation_eur": str(outcome.report.degradation_eur),
                "solver_version": outcome.solver_version,
                "gap": outcome.gap,
                "intervals": [
                    {
                        "time": ts,
                        **{k: str(v) for k, v in asdict(row).items()},
                        "charge_kw": str(action.charge_kw),
                        "discharge_kw": str(action.discharge_kw),
                    }
                    for ts, row, action in zip(
                        timestamps, outcome.report.intervals, outcome.dispatch, strict=True
                    )
                ],
            }
        status = {"limit_reached": "timed_out"}.get(outcome.status, outcome.status)
        message = outcome.message
    except OSError as exc:
        status, result, message = "temporary_failure", None, str(exc)[:1000]
    except (ArithmeticError, ValueError, RuntimeError, TypeError) as exc:
        status, result, message = "failed", None, str(exc)[:1000]
    finally:
        stop_heartbeat.set()
        heartbeat.join()
    with Session(engine) as db:
        current = db.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if (
            current
            and current.attempt == attempt
            and current.lease_until
            and current.lease_until > datetime.now(UTC)
        ):
            if current.status == "cancel_requested":
                current.status, current.result = "cancelled", None
            elif current.status == "running":
                if status == "temporary_failure" and attempt < 3:
                    current.status = "queued"
                    current.available_at = datetime.now(UTC) + timedelta(
                        seconds=(5 if attempt == 1 else 30)
                    )
                    current.message = message
                else:
                    current.status, current.result, current.message = (
                        "failed" if status == "temporary_failure" else status,
                        result,
                        message,
                    )
            db.commit()
    return True


from .auth import setup as setup_auth
from .private import router as private_router

app.include_router(private_router)
setup_auth(app)
