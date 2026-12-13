"""Requires the isolated PostgreSQL M2 instance on localhost:55432."""

import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from speicherwerk.calendar import market_intervals
from speicherwerk.connector import Reading
from speicherwerk.db import Run, Telemetry
from speicherwerk.local import app, engine, renew_lease, seed, work_once
from speicherwerk.strategies import idle


def test_health_and_metrics_expose_no_request_identifiers():
    client = TestClient(app)
    assert client.get("/healthz").json() == {"status": "ok", "scope": "database"}
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "speicherwerk_queued_jobs" in response.text
    assert "speicherwerk_private_queued_jobs" in response.text
    assert "speicherwerk_http_requests_total" in response.text
    assert "Authorization" not in response.text


def test_worker_entrypoint_starts_without_duplicate_metrics():
    process = subprocess.Popen(
        [sys.executable, "-m", "speicherwerk.worker"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(2)
        assert process.poll() is None, process.stderr.read().decode(errors="replace")
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_simulated_telemetry_deduplicates_and_survives_offline(monkeypatch):
    import httpx

    now = datetime.now(UTC)
    event_id = uuid4().hex * 2
    reading = Reading(event_id, now, now, Decimal(55), Decimal(-10), "current")
    monkeypatch.setattr("speicherwerk.local.read_simulator", lambda *args: reading)
    client = TestClient(app)
    result = client.get("/v1/simulator").json()
    assert result["source"] == "simulated"
    assert result["sample"]["soc_percent"] == "55.000000"
    client.get("/v1/simulator")
    with Session(engine) as db:
        assert len(db.scalars(select(Telemetry).where(Telemetry.event_id == event_id)).all()) == 1

    def offline(*args):
        raise httpx.ConnectError("test")

    monkeypatch.setattr("speicherwerk.local.read_simulator", offline)
    result = client.get("/v1/simulator").json()
    assert result["status"] == "offline"
    assert result["sample"] is not None


def test_market_day_dst():
    assert len(market_intervals(date(2026, 3, 29))) == 92
    assert len(market_intervals(date(2026, 12, 13))) == 96
    assert len(market_intervals(date(2026, 10, 25))) == 100


def test_local_run_idempotency_and_cancel():
    seed()
    client = TestClient(app)
    catalog = client.get("/v1/catalog").json()
    body = {
        "asset_revision_id": catalog["assets"][0]["id"],
        "snapshot_id": catalog["snapshots"][0]["id"],
        "reserve_soc": "0.30",
        "strategy": "milp",
    }
    key = str(uuid4())
    first = client.post("/v1/runs", json=body, headers={"Idempotency-Key": key})
    second = client.post("/v1/runs", json=body, headers={"Idempotency-Key": key})
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert (
        client.post(
            "/v1/runs", json={**body, "reserve_soc": "0.1"}, headers={"Idempotency-Key": key}
        ).status_code
        == 409
    )
    assert work_once()
    saved = client.get("/v1/runs/" + first.json()["id"]).json()
    assert saved["status"] == "succeeded"
    assert Decimal(saved["result"]["margin_eur"]) == Decimal("2.20")
    assert len(saved["result"]["intervals"]) == 96
    csv_export = client.get("/v1/runs/" + first.json()["id"] + "/export/csv")
    assert csv_export.status_code == 200
    assert len(csv_export.text.splitlines()) == 97
    pdf_export = client.get("/v1/runs/" + first.json()["id"] + "/export/pdf")
    assert pdf_export.status_code == 200
    assert pdf_export.content.startswith(b"%PDF")
    assert client.get("/v1/runs/" + first.json()["id"] + "/export/xlsx").status_code == 404
    repeated = client.post(
        "/v1/runs/" + first.json()["id"] + "/rerun", headers={"Idempotency-Key": str(uuid4())}
    )
    assert repeated.status_code == 202
    assert repeated.json()["id"] != first.json()["id"]
    assert work_once()
    comparison = client.get(
        "/v1/compare", params={"a": first.json()["id"], "b": repeated.json()["id"]}
    )
    assert comparison.status_code == 200
    assert Decimal(comparison.json()["difference_eur"]) == 0
    second_run = client.post(
        "/v1/runs", json=body, headers={"Idempotency-Key": str(uuid4())}
    ).json()
    cancel = client.post("/v1/runs/" + second_run["id"] + "/cancel")
    assert cancel.json()["status"] == "cancelled"
    assert client.post("/v1/runs/" + second_run["id"] + "/cancel").status_code == 409
    assert (
        client.get(
            "/v1/compare", params={"a": first.json()["id"], "b": second_run["id"]}
        ).status_code
        == 409
    )
    assert client.get("/v1/catalog", headers={"Host": "example.com"}).status_code == 403
    assert (
        client.post(
            "/v1/runs",
            json=body,
            headers={"Idempotency-Key": str(uuid4()), "Origin": "https://example.com"},
        ).status_code
        == 403
    )


def test_expired_lease_recovered():
    seed()
    client = TestClient(app)
    catalog = client.get("/v1/catalog").json()
    body = {
        "asset_revision_id": catalog["assets"][0]["id"],
        "snapshot_id": catalog["snapshots"][0]["id"],
        "reserve_soc": "0.1",
    }
    run_id = client.post("/v1/runs", json=body, headers={"Idempotency-Key": str(uuid4())}).json()[
        "id"
    ]
    with Session(engine) as db:
        run = db.scalar(select(Run).where(Run.id == run_id).with_for_update())
        run.status = "running"
        run.attempt = 1
        run.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert work_once()
    result = client.get("/v1/runs/" + run_id).json()
    assert result["status"] == "succeeded"
    assert result["attempt"] == 2


def test_worker_cannot_publish_after_losing_lease(monkeypatch):
    seed()
    client = TestClient(app)
    catalog = client.get("/v1/catalog").json()
    body = {
        "asset_revision_id": catalog["assets"][0]["id"],
        "snapshot_id": catalog["snapshots"][0]["id"],
        "reserve_soc": "0.1",
    }
    run_id = client.post("/v1/runs", json=body, headers={"Idempotency-Key": str(uuid4())}).json()[
        "id"
    ]

    def stale_solver(battery, prices):
        with Session(engine) as db:
            run = db.get(Run, run_id)
            run.attempt += 1
            db.commit()
        return idle(battery, prices)

    monkeypatch.setattr("speicherwerk.local.optimize", stale_solver)
    assert work_once()
    with Session(engine) as db:
        run = db.get(Run, run_id)
        assert run.status == "running"
        assert run.result is None
        run.status = "cancelled"
        db.commit()


def test_heartbeat_renews_only_current_lease():
    seed()
    client = TestClient(app)
    catalog = client.get("/v1/catalog").json()
    body = {
        "asset_revision_id": catalog["assets"][0]["id"],
        "snapshot_id": catalog["snapshots"][0]["id"],
        "reserve_soc": "0.1",
    }
    run_id = client.post("/v1/runs", json=body, headers={"Idempotency-Key": str(uuid4())}).json()[
        "id"
    ]
    with Session(engine) as db:
        run = db.get(Run, run_id)
        run.status, run.attempt = "running", 1
        old = datetime.now(UTC) + timedelta(seconds=5)
        run.lease_until = old
        db.commit()

    class SingleWait:
        calls = 0

        def wait(self, seconds):
            assert seconds == 15
            self.calls += 1
            return self.calls > 1

    renew_lease(run_id, 1, SingleWait())
    with Session(engine) as db:
        run = db.get(Run, run_id)
        assert run.lease_until > old
        run.status = "cancelled"
        db.commit()


def test_temporary_failure_retries_with_backoff(monkeypatch):
    seed()
    client = TestClient(app)
    catalog = client.get("/v1/catalog").json()
    body = {
        "asset_revision_id": catalog["assets"][0]["id"],
        "snapshot_id": catalog["snapshots"][0]["id"],
        "reserve_soc": "0.1",
    }
    run_id = client.post("/v1/runs", json=body, headers={"Idempotency-Key": str(uuid4())}).json()[
        "id"
    ]

    def failure(battery, prices):
        raise OSError("temporary test failure")

    monkeypatch.setattr("speicherwerk.local.optimize", failure)
    for expected_attempt, delay in [(1, 5), (2, 30)]:
        before = datetime.now(UTC)
        assert work_once()
        with Session(engine) as db:
            run = db.get(Run, run_id)
            assert run.status == "queued"
            assert run.attempt == expected_attempt
            assert run.available_at >= before + timedelta(seconds=delay)
            run.available_at = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()
    assert work_once()
    assert client.get("/v1/runs/" + run_id).json()["status"] == "failed"


def test_allowed_hosts_respects_cloud_env_while_blocking_untrusted(monkeypatch):
    monkeypatch.setenv("SW_ALLOWED_HOSTS", "api.speicherwerk.example")
    monkeypatch.setenv("SW_APP_ORIGIN", "https://app.speicherwerk.example")
    client = TestClient(app)
    assert client.get("/healthz", headers={"host": "api.speicherwerk.example"}).status_code == 200
    assert (
        client.get(
            "/healthz",
            headers={
                "host": "api.speicherwerk.example",
                "origin": "https://app.speicherwerk.example",
            },
        ).status_code
        == 200
    )
    assert client.get("/healthz", headers={"host": "evil.example"}).status_code == 403


def test_drain_pending_and_embedded_worker_hook(monkeypatch):
    from speicherwerk.worker import drain_pending

    assert drain_pending() >= 0
    monkeypatch.setenv("SW_EMBEDDED_WORKER", "1")
    monkeypatch.setenv("SW_AUTO_SEED", "1")
    with TestClient(app) as client:
        res = client.get("/auth/session")
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store"
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert client.get("/healthz").status_code == 200
