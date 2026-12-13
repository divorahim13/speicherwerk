"""Read-only hardware telemetry ingestion contract (ESP32+INA226, Shelly, Modbus)."""

import hmac
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .simulator import freshness

DEVICE_SOURCES = ("esp32_ina226", "shelly_plug", "modbus_rtu", "simulated")
DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_FUTURE_SKEW = timedelta(seconds=60)


class TelemetryIngestInput(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=64)
    timestamp: datetime
    soc_percent: Decimal = Field(ge=0, le=100)
    power_kw: Decimal | None = None
    power_w: Decimal | None = None
    voltage_v: Decimal | None = Field(default=None, ge=0, le=1500)
    current_a: Decimal | None = Field(default=None, ge=-5000, le=5000)
    source: Literal["esp32_ina226", "shelly_plug", "modbus_rtu", "simulated"] = "esp32_ina226"
    event_id: str | None = None

    @model_validator(mode="after")
    def validate_semantics(self) -> "TelemetryIngestInput":
        if not DEVICE_ID_RE.fullmatch(self.device_id):
            raise ValueError("invalid device_id format")
        if not DEVICE_ID_RE.fullmatch(self.asset_id):
            raise ValueError("invalid asset_id format")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must include timezone")
        if self.event_id is not None and not HEX64_RE.fullmatch(self.event_id):
            raise ValueError("event_id must be 64 lowercase hex characters")
        for num in (self.soc_percent, self.power_kw, self.power_w, self.voltage_v, self.current_a):
            if num is not None and not num.is_finite():
                raise ValueError("numeric readings must be finite")
        if self.power_kw is None:
            if self.power_w is not None:
                self.power_kw = (self.power_w / Decimal(1000)).quantize(Decimal("0.000001"))
            elif self.voltage_v is not None and self.current_a is not None:
                # Positive current_a denotes discharge/export in SpeicherWerk convention.
                self.power_kw = (self.voltage_v * self.current_a / Decimal(1000)).quantize(
                    Decimal("0.000001")
                )
            else:
                raise ValueError("power_kw, power_w, or voltage_v+current_a required")
        if abs(self.power_kw) > Decimal(100000):
            raise ValueError("power_kw magnitude out of range")
        return self


@dataclass(frozen=True)
class NormalizedReading:
    event_id: str
    measured_at: datetime
    received_at: datetime
    soc_percent: Decimal
    power_kw: Decimal
    source: str
    asset_id: str
    voltage_v: Decimal | None
    current_a: Decimal | None
    quality: str


def verify_device_token(
    host: str,
    authorization: str | None,
    x_device_token: str | None,
) -> None:
    """Enforce bearer/header device token; require explicit configuration outside loopback."""
    expected = os.environ.get("SW_DEVICE_INGEST_TOKEN", "").strip()
    provided = x_device_token or (
        authorization[7:].strip() if authorization and authorization.startswith("Bearer ") else ""
    )
    if not expected:
        if host not in {"127.0.0.1", "localhost", "testserver"}:
            raise PermissionError("device ingest token is not configured")
        return
    if not provided or not hmac.compare_digest(provided, expected):
        raise PermissionError("invalid device ingest token")


def normalize_ingest(
    payload: TelemetryIngestInput,
    now: datetime | None = None,
) -> NormalizedReading:
    """Convert validated hardware telemetry to canonical UTC reading."""
    current_time = (now or datetime.now(UTC)).astimezone(UTC)
    stamp = payload.timestamp.astimezone(UTC)
    if stamp - current_time > MAX_FUTURE_SKEW:
        raise ValueError("sample timestamp exceeds allowed clock skew")
    clamped_stamp = min(stamp, current_time)
    event_id = (
        payload.event_id
        or sha256(
            f"{payload.source}:{payload.device_id}:{payload.asset_id}:{stamp.isoformat()}".encode()
        ).hexdigest()
    )
    assert payload.power_kw is not None
    return NormalizedReading(
        event_id=event_id,
        measured_at=stamp,
        received_at=current_time,
        soc_percent=payload.soc_percent,
        power_kw=payload.power_kw,
        source=payload.source,
        asset_id=payload.asset_id,
        voltage_v=payload.voltage_v,
        current_a=payload.current_a,
        quality=freshness(clamped_stamp, current_time),
    )
