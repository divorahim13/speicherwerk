"""Exercise private flows with non-superuser effective PostgreSQL roles."""

from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from speicherwerk.auth import create_session
from speicherwerk.calendar import market_intervals
from speicherwerk.identity import Identity
from speicherwerk.local import CONFIG, URL, app, engine
from speicherwerk.private_worker import private_work_once


def restricted_engine(role):
    eng = create_engine(URL)

    @event.listens_for(eng, "connect")
    def assume_role(connection, _record):
        previous = connection.autocommit
        connection.autocommit = True
        connection.execute("SET ROLE " + role)
        connection.autocommit = previous

    return eng


def test_private_api_and_worker_with_least_privilege(monkeypatch):
    api_engine = restricted_engine("sw_m3_api")
    worker_engine = restricted_engine("sw_m3_scheduler")
    subject = "role-test-" + uuid4().hex
    identity = Identity("https://test.invalid", subject)
    with Session(engine) as db, db.begin():
        session, csrf = create_session(db, identity)
    with api_engine.connect() as connection:
        assert connection.execute(text("SELECT current_user")).scalar_one() == "sw_m3_api"
        assert connection.execute(text("SELECT count(*) FROM sw_private_assets")).scalar_one() == 0
    monkeypatch.setattr("speicherwerk.local.engine", api_engine)
    client = TestClient(app)
    client.cookies.set("sw_session", session)
    headers = {"x-csrf-token": csrf}
    workspace = client.post("/auth/workspaces", headers=headers, json={"name": "Role test"})
    assert workspace.status_code == 201
    ws = workspace.json()["id"]
    prefix = "/v1/private/workspaces/" + ws
    asset = client.post(
        prefix + "/assets", headers=headers, json={"name": "Battery", "config": CONFIG}
    )
    assert asset.status_code == 201
    day = date(2026, 12, 13)
    rows = ["start_utc,end_utc,price_eur_mwh,market_zone"]
    for stamp in market_intervals(day):
        rows.append(f"{stamp.isoformat()},{(stamp + timedelta(minutes=15)).isoformat()},30,DE-LU")
    imported = client.post(
        prefix + "/imports?day=2026-12-13",
        headers={**headers, "content-type": "text/csv"},
        content="\n".join(rows),
    )
    assert imported.status_code == 201
    run = client.post(
        prefix + "/runs",
        headers={**headers, "Idempotency-Key": uuid4().hex},
        json={
            "asset_id": asset.json()["id"],
            "snapshot_id": imported.json()["id"],
            "reserve_soc": "0.1",
            "strategy": "milp",
        },
    )
    assert run.status_code == 202
    monkeypatch.setattr("speicherwerk.local.engine", worker_engine)
    assert private_work_once()
    monkeypatch.setattr("speicherwerk.local.engine", api_engine)
    finished = client.get(prefix + "/runs/" + run.json()["id"])
    assert finished.status_code == 200
    assert finished.json()["status"] == "succeeded"
    api_engine.dispose()
    worker_engine.dispose()


def test_api_cannot_claim_jobs_or_bypass_tenant_policy():
    api_engine = restricted_engine("sw_m3_api")
    with api_engine.connect() as connection:
        assert connection.execute(text("SELECT current_user")).scalar_one() == "sw_m3_api"
        assert not connection.execute(
            text("SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user")
        ).scalar_one()
        with pytest.raises(ProgrammingError):
            connection.execute(text("SELECT sw_claim_private_job()"))
    api_engine.dispose()
