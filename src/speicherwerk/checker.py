"""Independently check a proposed schedule and calculate its economics."""

from dataclasses import dataclass
from decimal import Decimal

from .domain import DT, Battery, Dispatch, validate_prices

D = Decimal


@dataclass(frozen=True)
class IntervalResult:
    start_kwh: Decimal
    end_kwh: Decimal
    imported_kwh: Decimal
    exported_kwh: Decimal
    price_eur_mwh: Decimal
    margin_eur: Decimal


@dataclass(frozen=True)
class Report:
    intervals: tuple[IntervalResult, ...]
    sales_eur: Decimal
    purchase_eur: Decimal
    degradation_eur: Decimal
    margin_eur: Decimal
    loss_kwh: Decimal
    equivalent_cycles: Decimal


def check_schedule(
    battery: Battery, prices: tuple[Decimal, ...], dispatch: tuple[Dispatch, ...]
) -> Report:
    validate_prices(prices)
    if len(prices) != len(dispatch):
        raise ValueError("one dispatch per price is required")
    energy = battery.initial_energy
    e_tol = max(D(1), battery.capacity_kwh) * D("0.000001")
    power_tol = max(D(1), battery.charge_kw, battery.discharge_kw) * D("0.000001")
    sales = purchase = degradation = imported = exported = battery_out = D(0)
    intervals = []
    for price, action in zip(prices, dispatch, strict=True):
        c, d = action.charge_kw, action.discharge_kw
        if not all(isinstance(v, Decimal) and v.is_finite() for v in (c, d)):
            raise ValueError("dispatch must use finite Decimals")
        if (
            c < 0
            or d < 0
            or c > battery.charge_kw + power_tol
            or d > battery.discharge_kw + power_tol
        ):
            raise ValueError("power limit violated")
        if c > power_tol and d > power_tol:
            raise ValueError("simultaneous charge and discharge")
        start = energy
        imp, exp = c * DT, d * DT
        energy += imp * battery.charge_efficiency - exp / battery.discharge_efficiency
        if not battery.min_energy - e_tol <= energy <= battery.max_energy + e_tol:
            raise ValueError("energy limit violated")
        s, p = price * exp / 1000, price * imp / 1000
        deg = battery.degradation_eur_mwh * exp / 1000
        sales += s
        purchase += p
        degradation += deg
        imported += imp
        exported += exp
        battery_out += exp / battery.discharge_efficiency
        intervals.append(IntervalResult(start, energy, imp, exp, price, s - p - deg))
    if abs(energy - battery.initial_energy) > e_tol:
        raise ValueError("terminal energy differs from initial energy")
    return Report(
        tuple(intervals),
        sales,
        purchase,
        degradation,
        sales - purchase - degradation,
        imported - exported - (energy - battery.initial_energy),
        battery_out / battery.capacity_kwh,
    )
