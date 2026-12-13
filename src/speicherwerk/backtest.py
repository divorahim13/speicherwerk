"""Evaluate complete market days independently using the existing battery model."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Literal

from .calendar import market_intervals
from .domain import Battery
from .strategies import Result, idle, optimize, rule_based

Strategy = Literal["idle", "rule_based", "milp"]


@dataclass(frozen=True)
class DailyResult:
    day: date
    status: str
    margin_eur: Decimal | None
    error: str = ""


@dataclass(frozen=True)
class BacktestResult:
    days: tuple[DailyResult, ...]
    total_margin_eur: Decimal | None
    complete: bool
    assumption: str = "Known historical prices; no cross-midnight arbitrage"


def run_backtest(
    battery: Battery, days: dict[date, tuple[Decimal, ...]], strategy: Strategy
) -> BacktestResult:
    ordered = sorted(days)
    if not 1 <= len(ordered) <= 31:
        raise ValueError("a backtest must contain 1 to 31 days")
    if any(second != first + timedelta(days=1) for first, second in pairwise(ordered)):
        raise ValueError("days must be consecutive")
    algorithms = {"idle": idle, "rule_based": rule_based, "milp": optimize}
    if strategy not in algorithms:
        raise ValueError("unknown strategy")
    results = []
    for day in ordered:
        prices = days[day]
        if len(prices) != len(market_intervals(day)):
            results.append(DailyResult(day, "invalid", None, "incomplete day"))
            continue
        try:
            result: Result = algorithms[strategy](battery, prices)
        except (ValueError, ArithmeticError, RuntimeError) as exc:
            results.append(DailyResult(day, "failed", None, str(exc)))
            continue
        if result.status != "succeeded" or result.report is None:
            results.append(DailyResult(day, result.status, None, result.message))
            continue
        results.append(DailyResult(day, "succeeded", result.report.margin_eur))
    complete = all(item.margin_eur is not None for item in results)
    total = sum((item.margin_eur for item in results if item.margin_eur is not None), Decimal(0))
    return BacktestResult(tuple(results), total if complete else None, complete)
