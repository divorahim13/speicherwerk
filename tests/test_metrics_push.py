"""Tests for activity-triggered OTLP/HTTP Grafana Cloud metrics export."""

import httpx

from speicherwerk import metrics_push
from speicherwerk.local import QUEUE, REQUESTS


def test_build_otlp_payload_includes_speicherwerk_metrics():
    QUEUE.set(2)
    REQUESTS.labels("GET", "/healthz", "200").inc()
    payload = metrics_push.build_otlp_payload(now_ns="1700000000000000000")
    resource_metrics = payload["resourceMetrics"][0]
    metric_names = {m["name"] for m in resource_metrics["scopeMetrics"][0]["metrics"]}
    assert "speicherwerk_up" in metric_names
    assert "speicherwerk_queued_jobs" in metric_names
    assert "speicherwerk_http_requests_total" in metric_names
    assert "speicherwerk_http_request_seconds_count" in metric_names


def test_push_once_sends_basic_auth_and_json_payload():
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        ok = metrics_push.push_once(
            ("https://otlp.example.invalid/otlp/v1/metrics", "1963070", "tok-123"),
            client=client,
        )
    assert ok is True
    assert seen["url"] == "https://otlp.example.invalid/otlp/v1/metrics"
    assert str(seen["auth"]).startswith("Basic ")


def test_maybe_push_metrics_noop_when_unconfigured(monkeypatch):
    monkeypatch.delenv("SW_OTLP_METRICS_URL", raising=False)
    monkeypatch.delenv("SW_OTLP_INSTANCE_ID", raising=False)
    monkeypatch.delenv("SW_OTLP_API_TOKEN", raising=False)
    assert metrics_push.otlp_config() is None
    metrics_push.maybe_push_metrics()
