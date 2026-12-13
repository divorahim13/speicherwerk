"""Tests for hardware telemetry ingestion (ESP32+INA226 / Shelly / Modbus)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from speicherwerk.device_ingest import TelemetryIngestInput, normalize_ingest, verify_device_token
from speicherwerk.local import app


def test_device_ingest_derives_power_from_voltage_and_current():
    now = datetime.now(UTC)
    payload = TelemetryIngestInput(
        device_id="esp32-devkit-01",
        asset_id="esp32-mini-bess-01",
        timestamp=now,
        soc_percent=Decimal("64.5"),
        voltage_v=Decimal("4.000"),
        current_a=Decimal("-1.250"),
        source="esp32_ina226",
    )
    reading = normalize_ingest(payload, now)
    assert reading.power_kw == Decimal("-0.005000")
    assert reading.quality == "current"
    assert len(reading.event_id) == 64


def test_device_ingest_rejects_future_skew_and_bad_token(monkeypatch):
    now = datetime.now(UTC)
    payload = TelemetryIngestInput(
        device_id="esp32-devkit-01",
        asset_id="esp32-mini-bess-01",
        timestamp=now + timedelta(minutes=5),
        soc_percent=Decimal(50),
        power_w=Decimal(10),
        source="esp32_ina226",
    )
    with pytest.raises(ValueError, match="clock skew"):
        normalize_ingest(payload, now)

    monkeypatch.setenv("SW_DEVICE_INGEST_TOKEN", "secret-device-token")
    with pytest.raises(PermissionError):
        verify_device_token("127.0.0.1", None, "wrong-token")
    verify_device_token("127.0.0.1", "Bearer secret-device-token", None)

    monkeypatch.delenv("SW_DEVICE_INGEST_TOKEN", raising=False)
    with pytest.raises(PermissionError):
        verify_device_token("api.example.com", None, None)


def test_device_telemetry_http_ingest_deduplicates_and_appears_in_history(monkeypatch):
    monkeypatch.setenv("SW_DEVICE_INGEST_TOKEN", "test-esp32-token")
    client = TestClient(app)
    stamp = datetime.now(UTC).isoformat()
    body = {
        "device_id": "esp32-devkit-01",
        "asset_id": "esp32-mini-bess-01",
        "timestamp": stamp,
        "soc_percent": "78.25",
        "voltage_v": "4.110",
        "current_a": "0.520",
        "source": "esp32_ina226",
    }

    unauthorized = client.post("/v1/devices/telemetry", json=body)
    assert unauthorized.status_code == 401

    first = client.post(
        "/v1/devices/telemetry", json=body, headers={"X-Device-Token": "test-esp32-token"}
    )
    assert first.status_code == 201
    assert first.json()["accepted"] is True
    assert first.json()["duplicate"] is False

    second = client.post(
        "/v1/devices/telemetry", json=body, headers={"X-Device-Token": "test-esp32-token"}
    )
    assert second.status_code == 201
    assert second.json()["duplicate"] is True

    history = client.get("/v1/telemetry/history?source=esp32_ina226&limit=10")
    assert history.status_code == 200
    data = history.json()
    assert data["status"] == "current"
    assert data["latest"]["source"] == "esp32_ina226"
    assert data["latest"]["voltage_v"] == "4.1100"
