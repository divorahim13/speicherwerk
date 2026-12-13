from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from speicherwerk.backtest import run_backtest
from speicherwerk.backup import backup_local, decrypt_dump, encrypt_dump, restore_local
from speicherwerk.calendar import market_intervals
from speicherwerk.domain import Battery
from speicherwerk.identity import Identity
from speicherwerk.imports import parse_market_csv
from speicherwerk.local import CONFIG, app, engine
from speicherwerk.private_worker import private_work_once
from speicherwerk.simulator import freshness, simulate
from speicherwerk.simulator_service import app as sim_app
from speicherwerk.simulator_service import current_sample


def _setup_workspace(name: str = "AT12 Org") -> str:
    ws_id = "at12-" + uuid4().hex
    with Session(engine) as db:
        db.execute(
            text("INSERT INTO sw_workspaces(id,name) VALUES (:id,:name)"),
            {"id": ws_id, "name": name},
        )
        db.execute(
            text("""
            INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
            VALUES (:id,'test','analyst-at12','analyst'),(:id,'test','viewer-at12','viewer')
        """),
            {"id": ws_id},
        )
        db.commit()
    return ws_id


def test_at12_31_day_backtest_failure_on_day_7_and_retry_recovery(monkeypatch):
    ws_id = _setup_workspace()
    monkeypatch.setattr("speicherwerk.private.verify_token", lambda token: Identity("test", token))
    client = TestClient(app)
    headers_analyst = {"Authorization": "Bearer analyst-at12"}
    headers_viewer = {"Authorization": "Bearer viewer-at12"}
    prefix = f"/v1/private/workspaces/{ws_id}"

    asset_res = client.post(
        prefix + "/assets",
        headers=headers_analyst,
        json={"name": "AT12 Battery", "config": CONFIG},
    )
    assert asset_res.status_code == 201
    asset_id = asset_res.json()["id"]

    start_day = date(2026, 11, 1)
    snapshot_ids: list[str] = []
    for offset in range(31):
        day = start_day + timedelta(days=offset)
        csv_lines = ["start_utc,end_utc,price_eur_mwh,market_zone"]
        for idx, stamp in enumerate(market_intervals(day)):
            price = "150" if idx == 0 else "30"
            csv_lines.append(
                f"{stamp.isoformat()},{(stamp + timedelta(minutes=15)).isoformat()},{price},DE-LU"
            )
        imp = client.post(
            f"{prefix}/imports?day={day.isoformat()}&allow_export=true",
            headers={**headers_analyst, "content-type": "text/csv"},
            content="\n".join(csv_lines),
        )
        assert imp.status_code == 201
        snapshot_ids.append(imp.json()["id"])

    bt = client.post(
        prefix + "/backtests",
        headers={**headers_analyst, "Idempotency-Key": uuid4().hex},
        json={
            "asset_id": asset_id,
            "snapshot_ids": snapshot_ids,
            "reserve_soc": "0.10",
            "strategy": "milp",
        },
    )
    assert bt.status_code == 202
    backtest_id = bt.json()["id"]

    # Force Day 7 (index 6) to fail before worker processes queue
    before = client.get(f"{prefix}/backtests/{backtest_id}", headers=headers_viewer).json()
    assert len(before["days"]) == 31
    day7_run_id = before["days"][6]["run_id"]
    with Session(engine) as db, db.begin():
        db.execute(
            text("SET LOCAL ROLE sw_m3_runtime"),
        )
        db.execute(
            text("SELECT set_config('sw.workspace_id', :ws, true)"),
            {"ws": ws_id},
        )
        db.execute(
            text(
                "UPDATE sw_private_runs SET status='failed', message='simulated solver fault' "
                "WHERE id=:run_id"
            ),
            {"run_id": day7_run_id},
        )

    # Drain all remaining 30 queued days
    processed = 0
    while private_work_once():
        processed += 1
    assert processed >= 30

    partial = client.get(f"{prefix}/backtests/{backtest_id}", headers=headers_viewer).json()
    assert partial["complete"] is False
    assert partial["failed_days"] == 1
    assert partial["total_margin_eur"] is None
    assert partial["days"][6]["status"] == "failed"

    # Viewer cannot trigger retry; Analyst triggers retry for Day 7 only
    assert (
        client.post(f"{prefix}/backtests/{backtest_id}/retry", headers=headers_viewer).status_code
        == 404
    )
    retry = client.post(f"{prefix}/backtests/{backtest_id}/retry", headers=headers_analyst)
    assert retry.status_code == 202
    assert retry.json()["retried_days"] == 1

    while private_work_once():
        pass

    recovered = client.get(f"{prefix}/backtests/{backtest_id}", headers=headers_viewer).json()
    assert recovered["complete"] is True
    assert recovered["failed_days"] == 0
    assert len(recovered["days"]) == 31
    assert len({d["day"] for d in recovered["days"]}) == 31
    assert recovered["total_margin_eur"] is not None
    assert "E" not in recovered["total_margin_eur"]
    assert Decimal(recovered["total_margin_eur"]) > Decimal(0)

    # Missing backtest retry returns 404
    assert (
        client.post(f"{prefix}/backtests/nonexistent/retry", headers=headers_analyst).status_code
        == 404
    )


def test_private_run_cancel_and_decimal_zero_format(monkeypatch):
    ws_id = _setup_workspace("Cancel Zero Org")
    monkeypatch.setattr("speicherwerk.private.verify_token", lambda token: Identity("test", token))
    client = TestClient(app)
    headers = {"Authorization": "Bearer analyst-at12"}
    prefix = f"/v1/private/workspaces/{ws_id}"

    asset = client.post(
        prefix + "/assets", headers=headers, json={"name": "Zero Asset", "config": CONFIG}
    ).json()
    day = date(2026, 12, 1)
    flat_csv = "\n".join(
        ["start_utc,end_utc,price_eur_mwh,market_zone"]
        + [
            f"{t.isoformat()},{(t + timedelta(minutes=15)).isoformat()},0,DE-LU"
            for t in market_intervals(day)
        ]
    )
    snap = client.post(
        f"{prefix}/imports?day={day.isoformat()}",
        headers={**headers, "content-type": "text/csv"},
        content=flat_csv,
    ).json()

    queued = client.post(
        prefix + "/runs",
        headers={**headers, "Idempotency-Key": uuid4().hex},
        json={
            "asset_id": asset["id"],
            "snapshot_id": snap["id"],
            "reserve_soc": "0.10",
            "strategy": "idle",
        },
    ).json()
    cancelled = client.post(f"{prefix}/runs/{queued['id']}/cancel", headers=headers)
    assert cancelled.status_code == 202
    assert cancelled.json()["status"] in ("cancelled", "cancel_requested")

    bt = client.post(
        prefix + "/backtests",
        headers={**headers, "Idempotency-Key": uuid4().hex},
        json={
            "asset_id": asset["id"],
            "snapshot_ids": [snap["id"]],
            "reserve_soc": "0.10",
            "strategy": "idle",
        },
    ).json()
    while private_work_once():
        pass
    summary = client.get(f"{prefix}/backtests/{bt['id']}", headers=headers).json()
    assert summary["complete"] is True
    assert summary["total_margin_eur"] == "0"


def test_backup_and_csv_validation_guards(tmp_path: Path):
    key = Fernet.generate_key()
    with pytest.raises(ValueError, match="custom dump"):
        encrypt_dump(b"NOTPG", key)

    encrypted = encrypt_dump(b"PGDMP_SYNTHETIC_OK", key)
    assert decrypt_dump(encrypted, key) == b"PGDMP_SYNTHETIC_OK"

    wrong_key = Fernet.generate_key()
    with pytest.raises(ValueError, match="incorrect key"):
        decrypt_dump(encrypted, wrong_key)

    bad_payload = Fernet(key).encrypt(b"NOT_PGDMP_PAYLOAD")
    with pytest.raises(ValueError, match="not a PostgreSQL dump"):
        decrypt_dump(bad_payload, key)

    with pytest.raises(ValueError, match="invalid local database name"):
        backup_local(Path("."), tmp_path / "out.enc", key, database="INVALID-DB;")
    with pytest.raises(ValueError, match="sw_drill_"):
        restore_local(Path("."), tmp_path / "out.enc", key, database="postgres")

    day = date(2026, 12, 13)
    with pytest.raises(ValueError, match="UTF-8"):
        parse_market_csv(b"\xff\xfe\x00", day)
    with pytest.raises(ValueError, match="invalid CSV columns"):
        parse_market_csv(b"wrong,headers\n1,2\n", day)
    with pytest.raises(ValueError, match="UTC"):
        parse_market_csv(
            b"start_utc,end_utc,price_eur_mwh,market_zone\n2026-12-13T00:00:00+01:00,2026-12-13T00:15:00+01:00,10,DE-LU\n",
            day,
        )
    with pytest.raises(ValueError, match="duration or market zone"):
        parse_market_csv(
            b"start_utc,end_utc,price_eur_mwh,market_zone\n2026-12-13T00:00:00+00:00,2026-12-13T00:15:00+00:00,10,FR\n",
            day,
        )
    with pytest.raises(ValueError, match="conflicting duplicate"):
        parse_market_csv(
            b"start_utc,end_utc,price_eur_mwh,market_zone\n"
            b"2026-12-12T23:00:00+00:00,2026-12-12T23:15:00+00:00,10,DE-LU\n"
            b"2026-12-12T23:00:00+00:00,2026-12-12T23:15:00+00:00,15,DE-LU\n",
            day,
        )


def test_backtest_boundaries_and_simulator_validation(monkeypatch):
    battery = Battery(
        Decimal(100),
        Decimal(100),
        Decimal(100),
        Decimal(".1"),
        Decimal(".9"),
        Decimal(".1"),
        Decimal(".5"),
        Decimal(1),
        Decimal(1),
        Decimal(10),
    )
    start = date(2026, 12, 1)
    too_many = {start + timedelta(days=i): (Decimal(10),) * 96 for i in range(32)}
    with pytest.raises(ValueError, match="1 to 31 days"):
        run_backtest(battery, too_many, "idle")
    with pytest.raises(ValueError, match="unknown strategy"):
        run_backtest(battery, {start: (Decimal(10),) * 96}, "unknown")  # type: ignore[arg-type]

    from speicherwerk.strategies import Result

    monkeypatch.setattr(
        "speicherwerk.backtest.optimize",
        lambda *_args, **_kwargs: Result("infeasible", None, None, "no schedule meets limits"),
    )
    infeasible = run_backtest(
        battery, {start: (Decimal(10),) * len(market_intervals(start))}, "milp"
    )
    assert not infeasible.complete
    assert infeasible.total_margin_eur is None
    assert infeasible.days[0].status == "infeasible"

    def _boom(*_args, **_kwargs):
        raise RuntimeError("solver boom")

    monkeypatch.setattr("speicherwerk.backtest.idle", _boom)
    errored = run_backtest(battery, {start: (Decimal(10),) * len(market_intervals(start))}, "idle")
    assert not errored.complete
    assert errored.days[0].status == "failed"

    with pytest.raises(ValueError, match="timezone"):
        simulate(datetime(2026, 12, 13, 0, 0), 1, Decimal(100), Decimal(".5"), Decimal(10), "s")
    with pytest.raises(ValueError, match="finite"):
        simulate(
            datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
            1,
            Decimal(100),
            Decimal("NaN"),
            Decimal(10),
            "s",
        )
    with pytest.raises(ValueError, match="invalid simulation configuration"):
        simulate(
            datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
            1,
            Decimal(0),
            Decimal(".5"),
            Decimal(10),
            "s",
        )
    with pytest.raises(ValueError, match="future"):
        freshness(
            datetime(2026, 12, 13, 1, 0, tzinfo=UTC), datetime(2026, 12, 13, 0, 0, tzinfo=UTC)
        )

    discharge_sample = current_sample(datetime(2026, 12, 13, 2, 30, tzinfo=UTC))
    assert discharge_sample["mode"] == "discharging"
    assert discharge_sample["source"] == "simulated"
    sim_res = TestClient(sim_app).get("/v1/telemetry")
    assert sim_res.status_code == 200
    assert sim_res.json()["asset_id"] == "virtual-battery-01"
