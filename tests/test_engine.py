from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from hypothesis import given, seed, settings
from hypothesis import strategies as st

from speicherwerk.checker import check_schedule
from speicherwerk.domain import Battery, Dispatch
from speicherwerk.strategies import idle, optimize, rule_based


@pytest.fixture
def battery():
    return Battery(D(100), D(100), D(100), D(".1"), D(".9"), D(".1"), D(".5"), D(1), D(1), D(10))


def test_reference_example(battery):
    prices = (D(150), D(30))
    a = optimize(battery, prices)
    b = optimize(replace(battery, reserve_soc=D(".3")), prices)
    assert a.status == b.status == "succeeded"
    assert a.report.margin_eur == D("2.7500000")
    assert b.report.margin_eur == D("2.2000000")
    assert b.report.margin_eur - a.report.margin_eur == D("-0.5500000")
    assert a.report.sales_eur == D("3.75")
    assert a.report.purchase_eur == D(".75")
    assert a.report.degradation_eur == D(".25")
    assert b.report.intervals[0].end_kwh == D(30)
    assert a.report.intervals[-1].end_kwh == D(50)
    assert rule_based(battery, prices).report.margin_eur == 0


def test_reference_full_day(battery):
    prices = (D(150),) + (D(30),) * 95
    a = optimize(battery, prices)
    b = optimize(replace(battery, reserve_soc=D(".3")), prices)
    assert a.status == b.status == "succeeded"
    assert a.report.margin_eur == D("2.7500000")
    assert b.report.margin_eur == D("2.2000000")
    assert len(a.report.intervals) == 96


def test_efficiency_and_loss(battery):
    b = replace(battery, charge_efficiency=D(".9"), discharge_efficiency=D(".9"))
    report = check_schedule(b, (D(10), D(100)), (Dispatch(D(40), D(0)), Dispatch(D(0), D("32.4"))))
    assert report.intervals[0].end_kwh == 59
    assert report.intervals[1].exported_kwh == D("8.1")
    assert report.loss_kwh == D("1.9")


@pytest.mark.parametrize(
    "prices", [(D(50), D(50)), (D(-50), D(-10)), (D(0), D(200)), (D(-100), D(100))]
)
def test_solutions_satisfy_constraints(battery, prices):
    result = optimize(battery, prices)
    assert result.status == "succeeded"
    assert result.report.margin_eur >= 0
    check_schedule(battery, prices, result.dispatch)
    if prices[0] == prices[1]:
        assert result.report.margin_eur == 0


def test_rule_pairs_and_degradation(battery):
    prices = tuple(map(D, (0, 100, 0, 100, 20, 80, 20, 80)))
    result = rule_based(battery, prices)
    assert result.report.margin_eur == D("4.50")
    assert optimize(battery, prices).report.margin_eur >= result.report.margin_eur
    costly = replace(battery, degradation_eur_mwh=D(200))
    assert rule_based(costly, prices).report.margin_eur == 0
    assert optimize(costly, prices).report.margin_eur == 0


def test_limits_and_invalid_input(battery):
    for change in [
        {"capacity_kwh": D(0)},
        {"charge_efficiency": D(0)},
        {"reserve_soc": D(".95")},
        {"initial_soc": D(".05")},
        {"degradation_eur_mwh": D(-1)},
        {"capacity_kwh": D("NaN")},
    ]:
        with pytest.raises(ValueError):
            replace(battery, **change)
    for dispatch in [
        (Dispatch(D(101), D(0)),),
        (Dispatch(D(1), D(1)),),
        (Dispatch(D(0), D(100)),),
        (Dispatch(D("NaN"), D(0)),),
    ]:
        with pytest.raises(ValueError):
            check_schedule(battery, (D(10),), dispatch)
    with pytest.raises(ValueError):
        optimize(battery, (D("Infinity"),))
    full = replace(battery, initial_soc=D(".9"))
    assert rule_based(full, (D(0), D(100))).report.margin_eur == 0
    assert idle(full, (D(-100), D(200))).report.margin_eur == 0


@pytest.mark.parametrize(
    ("code", "expected"), [(1, "limit_reached"), (2, "infeasible"), (3, "unbounded"), (4, "failed")]
)
def test_solver_failures_do_not_publish_results(battery, code, expected):
    def fake(*args, **kwargs):
        return SimpleNamespace(status=code, message="test", x=[1], mip_gap=None)

    result = optimize(battery, (D(20), D(30)), solver=fake)
    assert result.status == expected
    assert result.report is None and result.dispatch is None


def test_checker_rejects_wrong_length_and_terminal_energy(battery):
    with pytest.raises(ValueError, match="one dispatch"):
        check_schedule(battery, (D(1), D(2)), (Dispatch(D(0), D(0)),))
    with pytest.raises(ValueError, match="terminal"):
        check_schedule(battery, (D(1),), (Dispatch(D(10), D(0)),))


def test_solver_rejects_unverified_and_bad_solutions(battery):
    prices = (D(10), D(100))

    def fake_result(**kwargs):
        def fake(*args, **ignored):
            return SimpleNamespace(status=0, message="mock", **kwargs)

        return fake

    missing_proof = optimize(battery, prices, solver=fake_result(x=None, mip_gap=None))
    assert missing_proof.status == "failed"
    negative = optimize(
        battery, prices, solver=fake_result(x=[-1.0, 0, 50, 0, 0, 0, 50, 0], mip_gap=0)
    )
    assert negative.status == "failed"
    bad_schedule = optimize(
        battery, prices, solver=fake_result(x=[0, 100, 25, 0, 0, 0, 25, 0], mip_gap=0)
    )
    assert bad_schedule.status == "failed"
    bad_objective = optimize(
        battery, prices, solver=fake_result(x=[0, 0, 50, 0, 0, 0, 50, 0], mip_gap=0, fun=99)
    )
    assert bad_objective.status == "failed"


def test_time_limit_and_invalid_bounds(battery):
    with pytest.raises(ValueError, match="time limit"):
        optimize(battery, (D(1),), time_limit=0)
    with pytest.raises(ValueError, match="SoC"):
        replace(battery, min_soc=D(".9"), max_soc=D(".1"))


@seed(20261213)
@settings(max_examples=80, deadline=None)
@given(
    prices=st.lists(st.integers(-150, 500), min_size=2, max_size=8),
    reserve=st.integers(0, 50),
    eff=st.integers(60, 100),
    power=st.integers(0, 150),
    cost=st.integers(0, 80),
)
def test_optimizer_dominates_baselines(prices, reserve, eff, power, cost):
    battery = Battery(D(100), D(100), D(100), D(".1"), D(".9"), D(".1"), D(".5"), D(1), D(1), D(10))
    b = replace(
        battery,
        reserve_soc=D(reserve) / 100,
        charge_efficiency=D(eff) / 100,
        discharge_efficiency=D(eff) / 100,
        charge_kw=D(power),
        discharge_kw=D(power),
        degradation_eur_mwh=D(cost),
    )
    ps = tuple(map(D, prices))
    opt, baseline = optimize(b, ps), rule_based(b, ps)
    assert opt.status == "succeeded"
    assert opt.report.margin_eur + D(".005") >= baseline.report.margin_eur
    assert opt.report.margin_eur >= D("-.005")
