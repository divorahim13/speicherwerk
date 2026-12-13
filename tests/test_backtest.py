from datetime import date, timedelta
from decimal import Decimal

import pytest

from speicherwerk.backtest import run_backtest
from speicherwerk.calendar import market_intervals
from speicherwerk.domain import Battery

D = Decimal


def battery():
    return Battery(D(100), D(100), D(100), D(".1"), D(".9"), D(".1"), D(".5"), D(1), D(1), D(10))


def test_backtest_sums_independent_days():
    start = date(2026, 12, 13)
    days = {}
    for offset in range(3):
        day = start + timedelta(days=offset)
        days[day] = (D(150),) + (D(30),) * (len(market_intervals(day)) - 1)
    result = run_backtest(battery(), days, "milp")
    assert result.complete
    assert result.total_margin_eur == D("8.25")
    assert all(d.status == "succeeded" for d in result.days)


def test_backtest_does_not_publish_partial_sum():
    start = date(2026, 12, 13)
    days = {start + timedelta(days=i): (D(30),) * 96 for i in range(7)}
    days[start + timedelta(days=6)] = (D(30),) * 95
    result = run_backtest(battery(), days, "idle")
    assert not result.complete
    assert result.total_margin_eur is None
    assert result.days[-1].status == "invalid"
    with pytest.raises(ValueError, match="consecutive"):
        run_backtest(battery(), {start: (D(1),), start + timedelta(days=2): (D(1),)}, "idle")
