import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from speicherwerk.calendar import market_intervals
from speicherwerk.connector import read_simulator
from speicherwerk.imports import parse_market_csv
from speicherwerk.simulator import freshness, simulate
from speicherwerk.simulator_service import current_sample


def csv_for(day):
    file = io.StringIO(newline="")
    writer = csv.writer(file)
    writer.writerow(("start_utc", "end_utc", "price_eur_mwh", "market_zone"))
    for timestamp in market_intervals(day):
        writer.writerow(
            (
                timestamp.isoformat(),
                (timestamp + timedelta(minutes=15)).isoformat(),
                "-10.2",
                "DE-LU",
            )
        )
    return file.getvalue().encode()


@pytest.mark.parametrize(
    ("day", "length"),
    [(date(2026, 3, 29), 92), (date(2026, 12, 13), 96), (date(2026, 10, 25), 100)],
)
def test_csv_complete_dst(day, length):
    result = parse_market_csv(csv_for(day), day)
    assert len(result.rows) == length
    assert result.rows[0][1] == Decimal("-10.2")
    assert parse_market_csv(csv_for(day), day).checksum == result.checksum


def test_csv_rejects_gap_and_conflicting_duplicate():
    day = date(2026, 12, 13)
    content = csv_for(day).decode().splitlines()
    with pytest.raises(ValueError, match="missing"):
        parse_market_csv(("\n".join(content[:-1])).encode(), day)
    changed = content[1].replace("-10.2", "20")
    with pytest.raises(ValueError, match="conflicting"):
        parse_market_csv(("\n".join(content + [changed])).encode(), day)
    duplicate = parse_market_csv(("\n".join(content + [content[1]])).encode(), day)
    assert duplicate.duplicates == 1


def test_simulation_reproducible_and_clamped():
    start = datetime(2026, 12, 13, tzinfo=UTC)
    args = (start, 2, Decimal(100), Decimal("0.5"), Decimal(3600), "seed")
    first = simulate(*args)
    assert first == simulate(*args)
    assert first[0].soc == 45
    assert first[0].power_kw == 3600
    assert first[1].soc == 40
    empty = simulate(start, 1, Decimal(100), Decimal("0.01"), Decimal(3600), "seed")
    assert empty[0].soc == 0
    assert empty[0].power_kw == 720
    assert freshness(start, start + timedelta(seconds=15)) == "current"
    assert freshness(start, start + timedelta(seconds=16)) == "stale"
    assert freshness(start, start + timedelta(seconds=61)) == "offline"


def test_read_only_simulator_connector():
    now = datetime(2026, 12, 13, tzinfo=UTC)
    payload = current_sample(now)
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    with httpx.Client(transport=transport) as client:
        reading = read_simulator(client, now)
    assert reading.quality == "current"
    assert reading.soc_percent >= 0
    assert reading.event_id == payload["event_id"]
    assert payload["source"] == "simulated"
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={**payload, "soc_percent": "NaN"})
    )
    with httpx.Client(transport=transport) as client, pytest.raises(ValueError):
        read_simulator(client, now)
