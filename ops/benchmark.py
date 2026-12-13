"""Measure staging read latency with synthetic data only."""

import argparse
import asyncio
import csv
import math
import time
from pathlib import Path

import httpx


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


async def run(url: str, seconds: int, warmup_seconds: int, concurrency: int, output: Path) -> None:
    warmup_end = time.monotonic() + warmup_seconds
    started = warmup_end
    records: list[tuple[int, float, int, str]] = []

    async def user(number: int, client: httpx.AsyncClient) -> None:
        while time.monotonic() - started < seconds:
            before = time.perf_counter()
            status, error = 0, ""
            try:
                response = await client.get(url)
                status = response.status_code
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            now = time.monotonic()
            elapsed = (time.perf_counter() - before) * 1000
            if now >= warmup_end:
                records.append((number, elapsed, status, error))
            await asyncio.sleep(max(0, 1 - (time.perf_counter() - before)))

    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        await asyncio.gather(*(user(i, client) for i in range(concurrency)))
    with output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("user", "latency_ms", "status", "error"))
        writer.writerows(records)
    good = [latency for _, latency, status, _ in records if status == 200]
    print(
        f"warmup_s={warmup_seconds} requests={len(records)} "
        f"successes={len(good)} failures={len(records) - len(good)}"
    )
    if good:
        print(f"p50_ms={percentile(good, 0.5):.2f} p95_ms={percentile(good, 0.95):.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8009/v1/catalog")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--warmup-seconds", type=int, default=60)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds < 1 or args.warmup_seconds < 0 or args.concurrency < 1:
        parser.error("duration and concurrency must be valid")
    asyncio.run(run(args.url, args.seconds, args.warmup_seconds, args.concurrency, args.output))
