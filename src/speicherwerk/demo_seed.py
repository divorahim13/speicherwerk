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

    primary_snapshot_id = ""
    primary_points: tuple[_PricePoint, ...] = ()
    for day, offset in ((date(2026, 12, 12), Decimal("4.00")), (date(2026, 12, 13), Decimal(0))):
        points = _demo_price_curve(day, offset)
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
        primary_snapshot_id = snapshot_id
        primary_points = points

    prices = tuple(point.price_eur_mwh for point in primary_points)
    for reserve_str in ("0.1", "0.3"):
        reserve = Decimal(reserve_str)
        battery_cfg = {key: Decimal(value) for key, value in DEMO_ASSET_CONFIG.items()}
        battery_cfg["reserve_soc"] = reserve
        outcome = optimize(Battery(**battery_cfg), prices)
        payload = format_run_payload(primary_points, outcome)
        req_hash = sha256(
            f"demo:{workspace_id}:{asset_id}:{primary_snapshot_id}:{reserve_str}".encode()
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
                "id": str(uuid4()),
                "asset": asset_id,
                "snapshot": primary_snapshot_id,
                "reserve": reserve,
                "key": f"demo-run-{reserve_str}",
                "hash": req_hash,
                "result": json.dumps(payload),
                "message": outcome.message,
            },
        )
