"""Official German/Luxembourg (DE-LU) day-ahead spot price connector via SMARD.de."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any

import httpx

from .calendar import market_intervals

SMARD_BASE = "https://www.smard.de/app/chart_data/4169/DE"
SMARD_INDEX_URL = f"{SMARD_BASE}/index_quarterhour.json"
SMARD_SOURCE_LABEL = "SMARD (Bundesnetzagentur, DE-LU · CC BY 4.0)"
TIMEOUT = 8.0


@dataclass(frozen=True)
class SmardMarketDay:
    day: date
    rows: tuple[tuple[datetime, Decimal], ...]
    checksum: str
    source: str
    fetched_at: datetime
    delayed: bool


def select_chunk_timestamps(index_timestamps: list[int], day: date) -> tuple[int, ...]:
    """Return SMARD weekly chunk timestamps covering the requested Berlin market day."""
    if not index_timestamps:
        raise ValueError("SMARD index contains no timestamps")
    ordered = sorted(int(ts) for ts in index_timestamps)
    expected = market_intervals(day)
    start_ms = int(expected[0].timestamp() * 1000)
    end_ms = int(expected[-1].timestamp() * 1000)
    pos = bisect_right(ordered, start_ms)
    chosen: list[int] = []
    if pos > 0:
        chosen.append(ordered[pos - 1])
    for ts in ordered[pos:]:
        if ts <= end_ms:
            chosen.append(ts)
        else:
            break
    if not chosen:
        raise ValueError("no SMARD chunk available for requested day")
    return tuple(chosen)


def parse_smard_day(
    series: list[list[Any]],
    day: date,
    fetched_at: datetime | None = None,
) -> SmardMarketDay:
    """Validate 15-minute SMARD DE-LU price tuples against the Berlin market calendar."""
    now = (fetched_at or datetime.now(UTC)).astimezone(UTC)
    expected = market_intervals(day)
    expected_set = set(expected)
    parsed: dict[datetime, Decimal] = {}
    for entry in series:
        if not isinstance(entry, list | tuple) or len(entry) < 2:
            raise ValueError("invalid SMARD series entry")
        ts_raw, price_raw = entry[0], entry[1]
        if price_raw is None:
            continue
        try:
            ts_ms = int(ts_raw)
            stamp = datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
            if stamp not in expected_set:
                continue
            value = Decimal(str(price_raw))
            exponent = value.as_tuple().exponent
            if (
                not value.is_finite()
                or not isinstance(exponent, int)
                or exponent < -6
                or abs(value) >= Decimal(100000000000000)
            ):
                raise ValueError("price precision or magnitude out of range")
        except (TypeError, ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"invalid SMARD point: {exc}") from exc
        parsed[stamp] = value
    if tuple(sorted(parsed)) != expected:
        raise ValueError("SMARD market day incomplete or not yet published")
    ordered_rows = tuple((stamp, parsed[stamp]) for stamp in expected)
    canonical = "\n".join(f"{stamp.isoformat()},{val.normalize()}" for stamp, val in ordered_rows)
    checksum = sha256(f"smard-de-lu\n{canonical}".encode()).hexdigest()
    # Day-ahead settlement should cover ahead of stale 36h threshold for current-day checks.
    delayed = (now - ordered_rows[-1][0]).total_seconds() > 36 * 3600
    return SmardMarketDay(
        day=day,
        rows=ordered_rows,
        checksum=checksum,
        source=SMARD_SOURCE_LABEL,
        fetched_at=now,
        delayed=delayed,
    )


def fetch_smard_index(client: httpx.Client) -> list[int]:
    response = client.get(SMARD_INDEX_URL, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    timestamps = payload.get("timestamps") if isinstance(payload, dict) else None
    if not isinstance(timestamps, list) or not timestamps:
        raise ValueError("invalid SMARD index response")
    return [int(item) for item in timestamps]


def fetch_smard_day(
    client: httpx.Client,
    day: date,
    now: datetime | None = None,
) -> SmardMarketDay:
    """Fetch and validate a full 15-minute DE-LU market day from SMARD.de."""
    index = fetch_smard_index(client)
    chunks = select_chunk_timestamps(index, day)
    combined: list[list[Any]] = []
    for chunk_ts in chunks:
        url = f"{SMARD_BASE}/4169_DE_quarterhour_{chunk_ts}.json"
        response = client.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        body = response.json()
        series = body.get("series") if isinstance(body, dict) else None
        if not isinstance(series, list):
            raise TypeError("invalid SMARD series payload")
        combined.extend(series)
    return parse_smard_day(combined, day, fetched_at=now)
