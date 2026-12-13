"""Synthetic ESP32+INA226 hardware protocol emulator and telemetry benchmark."""

import argparse
import asyncio
import math
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


def build_esp32_sample(
    step: int,
    base_time: datetime,
    device_id: str = "esp32-devkit-01",
    asset_id: str = "esp32-mini-bess-01",
) -> dict[str, object]:
    """Produce deterministic ESP32+INA226 readings (charge -> idle -> discharge)."""
    phase = step % 30
    if phase < 12:
        current_a = Decimal("-0.950")
        voltage_v = Decimal("3.820") + Decimal("0.025") * phase
        soc = Decimal("42.0") + Decimal("2.5") * phase
    elif phase < 15:
        current_a = Decimal("0.000")
        voltage_v = Decimal("4.120")
        soc = Decimal("72.0")
    else:
        drain = phase - 15
        current_a = Decimal("0.480")
        voltage_v = Decimal("4.080") - Decimal("0.020") * drain
        soc = max(Decimal("10.0"), Decimal("72.0") - Decimal("2.0") * drain)
    power_w = (voltage_v * current_a).quantize(Decimal("0.0001"))
    stamp = (base_time - timedelta(seconds=step * 2)).astimezone(UTC)
    return {
        "device_id": device_id,
        "asset_id": asset_id,
        "timestamp": stamp.isoformat(),
        "soc_percent": str(soc),
        "power_w": str(power_w),
        "voltage_v": str(voltage_v),
        "current_a": str(current_a),
        "source": "esp32_ina226",
    }


async def run_benchmark(base_url: str, total_requests: int, concurrency: int, token: str) -> None:
    ingest_url = f"{base_url.rstrip('/')}/v1/devices/telemetry"
    history_url = f"{base_url.rstrip('/')}/v1/telemetry/history?source=esp32_ina226&limit=20"
    headers = {"X-Device-Token": token} if token else {}
    now = datetime.now(UTC)
    latencies: list[float] = []
    accepted = 0
    duplicates = 0
    failures = 0

    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        # Step 1: Verify idempotent replay on identical timestamp sample.
        probe = build_esp32_sample(0, now)
        first = await client.post(ingest_url, json=probe, headers=headers)
        second = await client.post(ingest_url, json=probe, headers=headers)
        if (
            first.status_code != 201
            or second.status_code != 201
            or not second.json().get("duplicate")
        ):
            raise RuntimeError(
                f"Idempotency probe failed: {first.status_code} / {second.status_code}"
            )

        # Step 2: Concurrent synthetic ESP32+INA226 burst benchmark.
        queue: asyncio.Queue[int] = asyncio.Queue()
        for step in range(1, total_requests + 1):
            queue.put_nowait(step)

        started = time.perf_counter()

        async def worker() -> None:
            nonlocal accepted, duplicates, failures
            while not queue.empty():
                step = queue.get_nowait()
                payload = build_esp32_sample(step, now)
                t0 = time.perf_counter()
                try:
                    res = await client.post(ingest_url, json=payload, headers=headers)
                    elapsed_ms = (time.perf_counter() - t0) * 1000
                    if res.status_code == 201:
                        latencies.append(elapsed_ms)
                        if res.json().get("duplicate"):
                            duplicates += 1
                        else:
                            accepted += 1
                    else:
                        failures += 1
                except httpx.HTTPError:
                    failures += 1
                finally:
                    queue.task_done()

        await asyncio.gather(*(worker() for _ in range(concurrency)))
        total_s = time.perf_counter() - started

        # Step 3: Verify history endpoint exposes latest esp32_ina226 reading cleanly.
        hist = await client.get(history_url)
        hist.raise_for_status()
        samples = hist.json().get("samples", [])
        rps = total_requests / total_s if total_s > 0 else 0.0
        print(
            f"requests={total_requests} concurrency={concurrency} accepted={accepted} "
            f"duplicates={duplicates} failures={failures} history_samples={len(samples)} "
            f"throughput_rps={rps:.1f}"
        )
        if latencies:
            print(
                f"p50_ms={percentile(latencies, 0.5):.2f} "
                f"p95_ms={percentile(latencies, 0.95):.2f} "
                f"p99_ms={percentile(latencies, 0.99):.2f}"
            )
        if failures > 0:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8008")
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--token", default="")
    args = parser.parse_args()
    asyncio.run(run_benchmark(args.url, args.requests, args.concurrency, args.token))
