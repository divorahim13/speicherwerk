"""Validated values in kWh, kW and EUR/MWh."""

from dataclasses import dataclass, fields
from decimal import Decimal

D = Decimal
DT = D("0.25")


@dataclass(frozen=True)
class Battery:
    capacity_kwh: Decimal
    charge_kw: Decimal
    discharge_kw: Decimal
    min_soc: Decimal
    max_soc: Decimal
    reserve_soc: Decimal
    initial_soc: Decimal
    charge_efficiency: Decimal
    discharge_efficiency: Decimal
    degradation_eur_mwh: Decimal

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{field.name} must be a finite Decimal")
        if self.capacity_kwh <= 0 or self.charge_kw < 0 or self.discharge_kw < 0:
            raise ValueError("capacity must be positive and power limits nonnegative")
        if not D(0) <= self.min_soc <= self.max_soc <= D(1):
            raise ValueError("invalid SoC limits")
        if not D(0) <= self.reserve_soc <= self.max_soc:
            raise ValueError("invalid reserve")
        if not max(self.min_soc, self.reserve_soc) <= self.initial_soc <= self.max_soc:
            raise ValueError("initial SoC must meet effective limits")
        if not (D(0) < self.charge_efficiency <= 1 and D(0) < self.discharge_efficiency <= 1):
            raise ValueError("efficiency must be in (0, 1]")
        if self.degradation_eur_mwh < 0:
            raise ValueError("degradation cost must be nonnegative")

    @property
    def initial_energy(self) -> Decimal:
        return self.capacity_kwh * self.initial_soc

    @property
    def min_energy(self) -> Decimal:
        return self.capacity_kwh * max(self.min_soc, self.reserve_soc)

    @property
    def max_energy(self) -> Decimal:
        return self.capacity_kwh * self.max_soc


@dataclass(frozen=True)
class Dispatch:
    charge_kw: Decimal
    discharge_kw: Decimal


def validate_prices(prices: tuple[Decimal, ...]) -> None:
    if not prices or any(not isinstance(p, Decimal) or not p.is_finite() for p in prices):
        raise ValueError("prices must be nonempty finite Decimals")
