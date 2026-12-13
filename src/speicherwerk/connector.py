"""Read and validate simulated telemetry without issuing device commands."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx

from .simulator import freshness


@dataclass(frozen=True)
class Reading:
    event_id: str
    timestamp: datetime
    received_at: datetime
    soc_percent: Decimal
    power_kw: Decimal
    quality: str


def read_simulator(client: httpx.Client, now: datetime) -> Reading:
    response = client.get("http://127.0.0.1:8010/v1/telemetry", timeout=2.0)
    response.raise_for_status()
    data = response.json()
    try:
        stamp = datetime.fromisoformat(data["timestamp"])
        soc, power = Decimal(data["soc_percent"]), Decimal(data["power_kw"])
        if stamp.utcoffset() is None or not soc.is_finite() or not power.is_finite():
            raise ValueError("invalid telemetry")
        if (
            not 0 <= soc <= 100
            or data["source"] != "simulated"
            or data["asset_id"] != "virtual-battery-01"
            or not isinstance(data["event_id"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", data["event_id"])
        ):
            raise ValueError("invalid simulator data")
        return Reading(
            data["event_id"], stamp.astimezone(UTC), now, soc, power, freshness(stamp, now)
        )
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError("invalid simulator telemetry") from exc
