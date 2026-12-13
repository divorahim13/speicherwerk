"""Tests for the official SMARD.de DE-LU day-ahead market connector (AT-16)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from speicherwerk.calendar import market_intervals
from speicherwerk.local import app
from speicherwerk.market import (
    SMARD_SOURCE_LABEL,
    fetch_smard_day,
    parse_smard_day,
    select_chunk_timestamps,
)


def _smard_series_for_day(day: date) -> list[list[object]]:
    stamps = market_intervals(day)
    return [
        [int(stamp.timestamp() * 1000), float(Decimal("45.5") + Decimal(i % 12))]
        for i, stamp in enumerate(stamps)
    ]


def test_select_chunk_timestamps_spans_midnight_and_dst():
    day = date(2026, 3, 29)  # 92 intervals
    stamps = market_intervals(day)
    start_ms = int(stamps[0].timestamp() * 1000)
    mid_ms = int(stamps[40].timestamp() * 1000)
    next_week_ms = int((stamps[-1] + timedelta(hours=2)).timestamp() * 1000)
    chunks = select_chunk_timestamps(
        [start_ms - 86_400_000, mid_ms, next_week_ms],
        day,
    )
    assert chunks == (start_ms - 86_400_000, mid_ms)


def test_parse_smard_day_supports_dst_and_detects_staleness():
    for day, count in (
        (date(2026, 3, 29), 92),
        (date(2026, 12, 13), 96),
        (date(2026, 10, 25), 100),
    ):
        series = _smard_series_for_day(day)
        parsed = parse_smard_day(
            series,
            day,
            fetched_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=6),
        )
        assert len(parsed.rows) == count
        assert parsed.source == SMARD_SOURCE_LABEL
        assert not parsed.delayed

    # Delayed check: >36h after market day end flags delayed=True (AT-16).
    old_day = date(2026, 1, 10)
    old_series = _smard_series_for_day(old_day)
    stale_parsed = parse_smard_day(
        old_series,
        old_day,
        fetched_at=datetime(2026, 1, 13, 12, 0, tzinfo=UTC),
    )
    assert stale_parsed.delayed


def test_parse_smard_day_rejects_incomplete_null_series():
    day = date(2026, 12, 13)
    series = _smard_series_for_day(day)
    series[10][1] = None
    with pytest.raises(ValueError, match="incomplete"):
        parse_smard_day(series, day)


def test_fetch_smard_day_with_mock_transport():
    day = date(2026, 12, 13)
    series = _smard_series_for_day(day)
    chunk_ts = int(series[0][0])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/index_quarterhour.json"):
            return httpx.Response(200, json={"timestamps": [chunk_ts]})
        if request.url.path.endswith(f"/4169_DE_quarterhour_{chunk_ts}.json"):
            return httpx.Response(200, json={"series": series})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        market_day = fetch_smard_day(
            client,
            day,
            now=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
        )
    assert market_day.day == day
    assert len(market_day.rows) == 96


def test_public_smard_endpoint_imports_and_deduplicates(monkeypatch):
    day = date(2026, 12, 13)
    series = _smard_series_for_day(day)
    # Offset value slightly using unique decimal so test snapshot checksum stays isolated.
    series[0][1] = float(Decimal("99.123") + Decimal(int(uuid4().hex[:3], 16) % 50))
    parsed = parse_smard_day(series, day, fetched_at=datetime(2026, 12, 13, 12, 0, tzinfo=UTC))
    monkeypatch.setattr("speicherwerk.local.fetch_smard_day", lambda *args, **kwargs: parsed)

    client = TestClient(app)
    first = client.post("/v1/market/smard?day=2026-12-13")
    assert first.status_code == 201
    assert first.json()["intervals"] == 96
    assert first.json()["duplicate"] is False

    second = client.post("/v1/market/smard?day=2026-12-13")
    assert second.status_code == 201
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]
