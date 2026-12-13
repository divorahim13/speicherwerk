"""Idle, chronological rule-based and MILP scheduling strategies."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from .checker import Report, check_schedule
from .domain import DT, Battery, Dispatch, validate_prices

D = Decimal


@dataclass(frozen=True)
class Result:
    status: str
    strategy: str
    dispatch: tuple[Dispatch, ...] | None = None
    report: Report | None = None
    solver_version: str | None = None
    gap: float | None = None
    message: str = ""
    time_limit_seconds: float | None = None


def _success(
    strategy: str, battery: Battery, prices: tuple[Decimal, ...], actions: Sequence[Dispatch]
) -> Result:
    schedule = tuple(actions)
    return Result("succeeded", strategy, schedule, check_schedule(battery, prices, schedule))


def idle(battery: Battery, prices: tuple[Decimal, ...]) -> Result:
    validate_prices(prices)
    return _success("idle", battery, prices, [Dispatch(D(0), D(0)) for _ in prices])


def _quantile(prices: tuple[Decimal, ...], q: Decimal) -> Decimal:
    values = sorted(prices)
    position = D(len(values) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def rule_based(battery: Battery, prices: tuple[Decimal, ...]) -> Result:
    validate_prices(prices)
    low, high = _quantile(prices, D("0.25")), _quantile(prices, D("0.75"))
    actions = [Dispatch(D(0), D(0)) for _ in prices]
    start = 0
    while start < len(prices):
        pair = None
        for i in range(start, len(prices)):
            if prices[i] >= low:
                continue
            for j in range(i + 1, len(prices)):
                if prices[j] <= high:
                    continue
                efficiency = battery.charge_efficiency * battery.discharge_efficiency
                if (
                    prices[j] * efficiency - prices[i] - battery.degradation_eur_mwh * efficiency
                    > 0
                ):
                    pair = (i, j)
                    break
            if pair is not None:
                break
        if pair is None:
            break
        i, j = pair
        imported = min(
            battery.charge_kw * DT,
            (battery.max_energy - battery.initial_energy) / battery.charge_efficiency,
            battery.discharge_kw * DT / (battery.charge_efficiency * battery.discharge_efficiency),
        )
        actions[i] = Dispatch(imported / DT, D(0))
        actions[j] = Dispatch(
            D(0), imported * battery.charge_efficiency * battery.discharge_efficiency / DT
        )
        start = j + 1
    return _success("rule_based", battery, prices, actions)


def optimize(
    battery: Battery,
    prices: tuple[Decimal, ...],
    time_limit: float = 30.0,
    solver: Callable[..., object] = milp,
) -> Result:
    validate_prices(prices)
    if not np.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("time limit must be finite and positive")
    n = len(prices)
    # Per interval variables are charge, discharge, end energy, and charge-mode binary.
    c = np.zeros(4 * n)
    lb, ub = np.zeros(4 * n), np.zeros(4 * n)
    integrality = np.zeros(4 * n, dtype=int)
    a = lil_matrix((3 * n + 1, 4 * n))
    lower = np.full(3 * n + 1, -np.inf)
    upper = np.zeros(3 * n + 1)
    for t, price in enumerate(prices):
        charge, discharge, energy, mode = 4 * t, 4 * t + 1, 4 * t + 2, 4 * t + 3
        c[charge] = float(price * DT / 1000)
        c[discharge] = float((battery.degradation_eur_mwh - price) * DT / 1000)
        lb[energy], ub[energy] = float(battery.min_energy), float(battery.max_energy)
        ub[charge], ub[discharge], ub[mode] = (
            float(battery.charge_kw),
            float(battery.discharge_kw),
            1,
        )
        integrality[mode] = 1
        a[3 * t, energy] = 1
        a[3 * t, charge] = -float(DT * battery.charge_efficiency)
        a[3 * t, discharge] = float(DT / battery.discharge_efficiency)
        if t:
            a[3 * t, 4 * (t - 1) + 2] = -1
            lower[3 * t] = upper[3 * t] = 0
        else:
            lower[3 * t] = upper[3 * t] = float(battery.initial_energy)
        a[3 * t + 1, charge], a[3 * t + 1, mode] = 1, -float(battery.charge_kw)
        a[3 * t + 2, discharge], a[3 * t + 2, mode] = 1, float(battery.discharge_kw)
        upper[3 * t + 2] = float(battery.discharge_kw)
    a[3 * n, 4 * (n - 1) + 2] = 1
    lower[3 * n] = upper[3 * n] = float(battery.initial_energy)
    raw = solver(
        c,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(a.tocsr(), lower, upper),
        options={"time_limit": time_limit, "mip_rel_gap": 0.0001},
    )
    status = getattr(raw, "status", None)
    message = str(getattr(raw, "message", "unknown solver result"))
    gap = getattr(raw, "mip_gap", None)
    common = {
        "solver_version": scipy.__version__,
        "gap": gap,
        "message": message,
        "time_limit_seconds": time_limit,
    }
    if status != 0:
        label = {1: "limit_reached", 2: "infeasible", 3: "unbounded"}.get(
            status if isinstance(status, int) else -1, "failed"
        )
        return Result(label, "milp", **common)
    x = getattr(raw, "x", None)
    if x is None or gap is None or not np.isfinite(gap) or gap > 0.0001 + 1e-9:
        return Result(
            "failed",
            "milp",
            message="solver did not prove required optimality",
            solver_version=scipy.__version__,
            gap=gap,
            time_limit_seconds=time_limit,
        )
    if any(not np.isfinite(v) or v < -1e-7 for v in x):
        return Result(
            "failed",
            "milp",
            message="invalid numerical solver output",
            solver_version=scipy.__version__,
            gap=gap,
            time_limit_seconds=time_limit,
        )
    actions = tuple(
        Dispatch(D(str(max(0.0, float(x[4 * t])))), D(str(max(0.0, float(x[4 * t + 1])))))
        for t in range(n)
    )
    try:
        report = check_schedule(battery, prices, actions)
    except ValueError as exc:
        return Result(
            "failed",
            "milp",
            message=f"independent check failed: {exc}",
            solver_version=scipy.__version__,
            gap=gap,
            time_limit_seconds=time_limit,
        )
    objective = getattr(raw, "fun", None)
    if objective is None or abs(report.margin_eur + D(str(objective))) > D("0.005"):
        return Result(
            "failed",
            "milp",
            message="objective reconciliation failed",
            solver_version=scipy.__version__,
            gap=gap,
            time_limit_seconds=time_limit,
        )
    return Result("succeeded", "milp", actions, report, **common)
