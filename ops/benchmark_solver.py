"""Measure one-day MILP wall time with deterministic synthetic prices."""

import argparse
import csv
import math
import random
import time
from decimal import Decimal
from pathlib import Path

from speicherwerk.domain import Battery
from speicherwerk.strategies import optimize


def main(output: Path) -> None:
    randomizer = random.Random(20261213)
    battery = Battery(
        Decimal(100),
        Decimal(100),
        Decimal(100),
        Decimal("0.1"),
        Decimal("0.9"),
        Decimal("0.1"),
        Decimal("0.5"),
        Decimal("0.95"),
        Decimal("0.95"),
        Decimal(10),
    )
    rows = []
    for iteration in range(100):
        prices = tuple(Decimal(randomizer.randrange(-100, 251)) for _ in range(96))
        started = time.perf_counter()
        outcome = optimize(battery, prices)
        rows.append((iteration, (time.perf_counter() - started) * 1000, outcome.status))
    with output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("iteration", "wall_ms", "status"))
        writer.writerows(rows)
    succeeded = sorted(row[1] for row in rows if row[2] == "succeeded")
    print(f"runs={len(rows)} successes={len(succeeded)} failures={len(rows) - len(succeeded)}")
    if succeeded:
        print(
            f"p50_ms={succeeded[math.ceil(len(succeeded) * 0.5) - 1]:.2f} "
            f"p95_ms={succeeded[math.ceil(len(succeeded) * 0.95) - 1]:.2f}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    main(parser.parse_args().output)
