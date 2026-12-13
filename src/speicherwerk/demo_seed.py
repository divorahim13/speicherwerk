"""Populate a newly provisioned demo workspace with ready-to-inspect assets, days, and runs."""

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from .calendar import market_intervals
from .domain import Battery
from .private_worker import format_run_payload, set_workspace
from .strategies import optimize

BERLIN = ZoneInfo("Europe/Berlin")
DEMO_ASSET_CONFIG: dict[str, str] = {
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


@dataclass(frozen=True)
class _PricePoint:
    start_utc: datetime
    price_eur_mwh: Decimal


def _demo_price_curve(day: date, offset_eur: Decimal) -> tuple[_PricePoint, ...]:
    """Build a deterministic 15-min German spot-style price profile across a Berlin market day."""
    points: list[_PricePoint] = []
    for stamp in market_intervals(day):
        local_hour = stamp.astimezone(BERLIN).hour
        if local_hour < 5:
            base = Decimal("28.00")
        elif 7 <= local_hour < 10:
            base = Decimal("138.00")
        elif 11 <= local_hour < 15:
            base = Decimal("18.00")
        elif 17 <= local_hour < 21:
            base = Decimal("162.00")
        else:
            base = Decimal("64.00")
        points.append(_PricePoint(start_utc=stamp, price_eur_mwh=base + offset_eur))
    return tuple(points)


def seed_demo_workspace(db: Session, workspace_id: str) -> None:
    """Seed one battery asset, two exportable days, and two completed MILP comparison runs."""
    set_workspace(db, workspace_id)
    asset_id = str(uuid4())
    db.execute(
        text("""
        INSERT INTO sw_private_assets (workspace_id,id,asset_key,revision,name,config)
        VALUES (:workspace,:id,:id,1,'Standard-Speicher 100 kWh',CAST(:config AS jsonb))
    """),
        {"workspace": workspace_id, "id": asset_id, "config": json.dumps(DEMO_ASSET_CONFIG)},
    )

    seeded_days: list[tuple[date, str, tuple[_PricePoint, ...]]] = []
    for day, peak_bonus in (
        (date(2026, 12, 12), Decimal("14.00")),
        (date(2026, 12, 13), Decimal(0)),
    ):
        points = _demo_price_curve(day, Decimal(0))
        if peak_bonus:
            points = tuple(
                _PricePoint(
                    start_utc=p.start_utc,
                    price_eur_mwh=p.price_eur_mwh
                    + (peak_bonus if p.price_eur_mwh > 100 else Decimal(0)),
                )
                for p in points
            )
        checksum = sha256(
            json.dumps(
                [day.isoformat(), [[p.start_utc.isoformat(), str(p.price_eur_mwh)] for p in points]]
            ).encode()
        ).hexdigest()
        snapshot_id = str(uuid4())
        db.execute(
            text("""
            INSERT INTO sw_private_snapshots (workspace_id,id,day,checksum,source,allow_export)
            VALUES (:workspace,:id,:day,:checksum,'demo_de_lu',true)
        """),
            {"workspace": workspace_id, "id": snapshot_id, "day": day, "checksum": checksum},
        )
        db.execute(
            text("""
            INSERT INTO sw_private_prices (workspace_id,snapshot_id,start_utc,price_eur_mwh)
            VALUES (:workspace,:snapshot,:start,:price)
        """),
            [
                {
                    "workspace": workspace_id,
                    "snapshot": snapshot_id,
                    "start": point.start_utc,
                    "price": point.price_eur_mwh,
                }
                for point in points
            ],
        )
        seeded_days.append((day, snapshot_id, points))

    def _insert_succeeded_run(
        day_val: date, snapshot_id: str, points: tuple[_PricePoint, ...], reserve_str: str, key: str
    ) -> str:
        reserve = Decimal(reserve_str)
        battery_cfg = {key_: Decimal(val) for key_, val in DEMO_ASSET_CONFIG.items()}
        battery_cfg["reserve_soc"] = reserve
        outcome = optimize(Battery(**battery_cfg), tuple(p.price_eur_mwh for p in points))
        payload = format_run_payload(points, outcome)
        run_id = str(uuid4())
        req_hash = sha256(
            f"demo:{workspace_id}:{asset_id}:{snapshot_id}:{reserve_str}:{day_val.isoformat()}".encode()
        ).hexdigest()
        db.execute(
            text("""
            INSERT INTO sw_private_runs (
                workspace_id,id,asset_id,snapshot_id,reserve_soc,strategy,
                idempotency_key,request_hash,status,attempt,result,message
            ) VALUES (
                :workspace,:id,:asset,:snapshot,:reserve,'milp',
                :key,:hash,'succeeded',1,CAST(:result AS jsonb),:message
            )
        """),
            {
                "workspace": workspace_id,
                "id": run_id,
                "asset": asset_id,
                "snapshot": snapshot_id,
                "reserve": reserve,
                "key": key,
                "hash": req_hash,
                "result": json.dumps(payload),
                "message": outcome.message,
            },
        )
        return run_id

    day_prev, snap_prev, pts_prev = seeded_days[0]
    day_curr, snap_curr, pts_curr = seeded_days[1]
    run_prev = _insert_succeeded_run(day_prev, snap_prev, pts_prev, "0.1", "demo-run-prev-0.1")
    run_curr_10 = _insert_succeeded_run(day_curr, snap_curr, pts_curr, "0.1", "demo-run-0.1")
    _insert_succeeded_run(day_curr, snap_curr, pts_curr, "0.3", "demo-run-0.3")

    backtest_id = str(uuid4())
    bt_hash = sha256(f"demo-bt:{workspace_id}:{asset_id}".encode()).hexdigest()
    db.execute(
        text("""
        INSERT INTO sw_backtests(workspace_id,id,asset_id,idempotency_key,request_hash,reserve_soc,strategy)
        VALUES (:workspace,:id,:asset,'demo-backtest-2d',:hash,0.1,'milp')
    """),
        {"workspace": workspace_id, "id": backtest_id, "asset": asset_id, "hash": bt_hash},
    )
    for bt_day, bt_run in ((day_prev, run_prev), (day_curr, run_curr_10)):
        db.execute(
            text("""
            INSERT INTO sw_backtest_days(workspace_id,backtest_id,day,run_id)
            VALUES (:workspace,:backtest,:day,:run)
        """),
            {"workspace": workspace_id, "backtest": backtest_id, "day": bt_day, "run": bt_run},
        )
