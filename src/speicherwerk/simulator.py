"""Deterministic five-second telemetry for a virtual battery."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

D = Decimal
STEP = timedelta(seconds=5)


@dataclass(frozen=True)
class Sample:
    event_id: str
    timestamp: datetime
    soc: Decimal
    power_kw: Decimal
    status: str = "Simuliert"


def simulate(
    start: datetime,
    count: int,
    capacity_kwh: Decimal,
    initial_soc: Decimal,
    power_kw: Decimal,
    seed: str,
) -> tuple[Sample, ...]:
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("start time must include a timezone")
    for value in (capacity_kwh, initial_soc, power_kw):
        if not value.is_finite():
            raise ValueError("simulation inputs must be finite")
    if capacity_kwh <= 0 or not D(0) <= initial_soc <= D(1) or not 0 <= count <= 17280:
        raise ValueError("invalid simulation configuration")
    energy = capacity_kwh * initial_soc
    samples = []
    for index in range(count):
        timestamp = start.astimezone(UTC) + STEP * index
        # Positive power exports. The actual power is clipped at the physical boundary.
        energy_change = -power_kw * D(5) / D(3600)
        next_energy = min(capacity_kwh, max(D(0), energy + energy_change))
        actual_kw = (energy - next_energy) * D(3600) / D(5)
        event = sha256(f"{seed}:{timestamp.isoformat()}".encode()).hexdigest()
        samples.append(Sample(event, timestamp, next_energy / capacity_kwh * 100, actual_kw))
        energy = next_energy
    return tuple(samples)


def freshness(sample_time: datetime, now: datetime) -> str:
    age = (now - sample_time).total_seconds()
    if age < 0:
        raise ValueError("sample is in the future")
    return "offline" if age > 60 else "stale" if age > 15 else "current"
