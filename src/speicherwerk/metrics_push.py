"""Activity-triggered OTLP/HTTP metrics push for zero-idle-cost Grafana Cloud."""

import base64
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
from prometheus_client import REGISTRY

log = logging.getLogger(__name__)
PROCESS_START_NS = str(time.time_ns())
_LOCK = threading.Lock()
_LAST_PUSH_MONO = 0.0
_PUSH_IN_FLIGHT = False


def otlp_config() -> tuple[str, str, str] | None:
    url = os.environ.get("SW_OTLP_METRICS_URL", "").strip()
    instance_id = os.environ.get("SW_OTLP_INSTANCE_ID", "").strip()
    token = os.environ.get("SW_OTLP_API_TOKEN", "").strip()
    if not (url and instance_id and token):
        return None
    return url, instance_id, token


def _attrs(labels: dict[str, str]) -> list[dict[str, Any]]:
    return [{"key": k, "value": {"stringValue": v}} for k, v in sorted(labels.items())]


def build_otlp_payload(now_ns: str | None = None) -> dict[str, Any]:
    """Serialize SpeicherWerk Prometheus metrics into OTLP/HTTP JSON."""
    stamp_ns = now_ns or str(time.time_ns())
    metrics: list[dict[str, Any]] = [
        {
            "name": "speicherwerk_up",
            "gauge": {"dataPoints": [{"timeUnixNano": stamp_ns, "asInt": "1"}]},
        }
    ]
    for family in REGISTRY.collect():
        if not family.name.startswith("speicherwerk_"):
            continue
        if family.type == "gauge":
            points = [
                {
                    "attributes": _attrs(sample.labels),
                    "timeUnixNano": stamp_ns,
                    "asDouble": float(sample.value),
                }
                for sample in family.samples
                if sample.name == family.name
            ]
            if points:
                metrics.append({"name": family.name, "gauge": {"dataPoints": points}})
        elif family.type == "counter":
            points = [
                {
                    "attributes": _attrs(sample.labels),
                    "startTimeUnixNano": PROCESS_START_NS,
                    "timeUnixNano": stamp_ns,
                    "asDouble": float(sample.value),
                }
                for sample in family.samples
                if sample.name == f"{family.name}_total"
            ]
            if points:
                metrics.append(
                    {
                        "name": f"{family.name}_total",
                        "sum": {
                            "dataPoints": points,
                            "aggregationTemporality": 2,
                            "isMonotonic": True,
                        },
                    }
                )
        elif family.type == "histogram":
            for suffix in ("_count", "_sum"):
                points = [
                    {
                        "attributes": _attrs(sample.labels),
                        "startTimeUnixNano": PROCESS_START_NS,
                        "timeUnixNano": stamp_ns,
                        "asDouble": float(sample.value),
                    }
                    for sample in family.samples
                    if sample.name == f"{family.name}{suffix}"
                ]
                if points:
                    metrics.append(
                        {
                            "name": f"{family.name}{suffix}",
                            "sum": {
                                "dataPoints": points,
                                "aggregationTemporality": 2,
                                "isMonotonic": True,
                            },
                        }
                    )
    return {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "speicherwerk-api"}},
                        {"key": "deployment.environment", "value": {"stringValue": "production"}},
                    ]
                },
                "scopeMetrics": [{"scope": {"name": "speicherwerk.metrics"}, "metrics": metrics}],
            }
        ]
    }


def push_once(
    config: tuple[str, str, str],
    refresh_queues: Callable[[], None] | None = None,
    client: httpx.Client | None = None,
) -> bool:
    url, instance_id, token = config
    if refresh_queues is not None:
        refresh_queues()
    auth = base64.b64encode(f"{instance_id}:{token}".encode()).decode()
    payload = build_otlp_payload()
    headers = {"Authorization": f"Basic {auth}"}
    if client is not None:
        res = client.post(url, json=payload, headers=headers, timeout=5.0)
        res.raise_for_status()
        return True
    with httpx.Client(trust_env=False, timeout=5.0) as managed:
        res = managed.post(url, json=payload, headers=headers)
        res.raise_for_status()
    return True


def maybe_push_metrics(refresh_queues: Callable[[], None] | None = None) -> None:
    """Trigger a throttled background push only while HTTP requests are active."""
    global _LAST_PUSH_MONO, _PUSH_IN_FLIGHT
    config = otlp_config()
    if config is None:
        return
    interval = max(10.0, float(os.environ.get("SW_OTLP_PUSH_INTERVAL_SECONDS", "30")))
    now = time.monotonic()
    with _LOCK:
        if _PUSH_IN_FLIGHT or (now - _LAST_PUSH_MONO) < interval:
            return
        _PUSH_IN_FLIGHT = True
        _LAST_PUSH_MONO = now

    def _run() -> None:
        global _PUSH_IN_FLIGHT
        try:
            push_once(config, refresh_queues=refresh_queues)
        except (httpx.HTTPError, OSError, RuntimeError):
            log.warning("Grafana OTLP metrics push failed", exc_info=True)
        finally:
            with _LOCK:
                _PUSH_IN_FLIGHT = False

    threading.Thread(target=_run, name="sw-otlp-push", daemon=True).start()
