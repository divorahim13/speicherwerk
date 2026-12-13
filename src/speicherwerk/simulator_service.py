"""Read-only local simulator API. No endpoints control real or virtual devices."""

from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256

from fastapi import FastAPI

app = FastAPI(title="SpeicherWerk Battery Simulator", version="0.1.0")


def current_sample(now: datetime) -> dict[str, str]:
    instant = int(now.timestamp()) // 5 * 5
    timestamp = datetime.fromtimestamp(instant, UTC)
    # Four-hour cycle: charge 10 kW for two hours, then discharge 10 kW.
    elapsed = instant % (4 * 3600)
    if elapsed < 7200:
        energy = Decimal(40) + Decimal(10) * Decimal(elapsed) / Decimal(3600)
        power = Decimal(-10)
        mode = "charging"
    else:
        energy = Decimal(60) - Decimal(10) * Decimal(elapsed - 7200) / Decimal(3600)
        power = Decimal(10)
        mode = "discharging"
    return {
        "event_id": sha256(f"demo:{instant}".encode()).hexdigest(),
        "asset_id": "virtual-battery-01",
        "timestamp": timestamp.isoformat(),
        "soc_percent": str(energy),
        "power_kw": str(power),
        "mode": mode,
        "source": "simulated",
    }


@app.get("/v1/telemetry")
def telemetry() -> dict[str, str]:
    return current_sample(datetime.now(UTC))
