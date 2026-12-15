import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gcstorage.chira_metrics import FLOOR_GAP_BANDS, dispatch_metrics, spill_by_floor_gap
from gcstorage.forecast import OracleForecaster, PersistenceClimatology, SplitForecaster
from gcstorage.policies import (
    GreedyPolicy,
    PerfectForesightPolicy,
    RollingPolicy,
    StoragePolicy,
)
from gcstorage.storage import DispatchLimits, StorageSpec, check_dispatch, dispatch_limits

PLANT = StorageSpec(energy_mwh=400.0, pump_mw=60.0, turbine_mw=50.0, round_trip_efficiency=0.75)
POLICIES: list[StoragePolicy] = [
    GreedyPolicy(),
    RollingPolicy(PersistenceClimatology()),
    PerfectForesightPolicy(),
]
POLICY_IDS = ["greedy", "rolling", "perfect"]


def limits_from(absorbable: list[float], displaceable: list[float]) -> DispatchLimits:
    index = pd.date_range("2025-03-01", periods=len(absorbable), freq="1h", tz="UTC")
    pump = pd.Series(absorbable, index=index)
    turbine = pd.Series(displaceable, index=index).where(pump <= 0, 0.0)
    return DispatchLimits(pump, turbine)


def daily_cycle(days: int, seed: int) -> DispatchLimits:
    rng = np.random.default_rng(seed)
    hours = np.arange(days * 24) % 24
    midday = (hours >= 11) & (hours <= 16)
    absorbable = np.where(midday, rng.uniform(0, 80, len(hours)), 0.0)
    displaceable = np.where(midday, 0.0, rng.uniform(0, 70, len(hours)))
    return limits_from(list(absorbable), list(displaceable))


hourly_limits = st.lists(
    st.tuples(st.floats(0, 100), st.floats(0, 100)), min_size=1, max_size=72
).map(lambda pairs: limits_from([a for a, _ in pairs], [d for _, d in pairs]))


@pytest.mark.parametrize("policy", POLICIES, ids=POLICY_IDS)
@settings(max_examples=25, deadline=None)
@given(limits=hourly_limits, efficiency=st.floats(0.4, 1.0))
def test_energy_balance_and_limits_hold(
    policy: StoragePolicy, limits: DispatchLimits, efficiency: float
) -> None:
    plant = StorageSpec(400.0, 60.0, 50.0, efficiency)
    dispatch = policy.dispatch(limits, plant)
    check_dispatch(dispatch, limits, plant)
    assert not ((dispatch.pump_mw > 1e-9) & (dispatch.turbine_mw > 1e-9)).any()
    metrics = dispatch_metrics(dispatch, limits, plant, {})
    assert (metrics["losses_gwh"] >= -1e-9).all()
    total = metrics.loc["total"]
    eta = plant.leg_efficiency
    pumped, generated = dispatch.pump_mw.sum() / 1000, dispatch.turbine_mw.sum() / 1000
    assert total["losses_gwh"] == pytest.approx(
        pumped * (1 - eta) + generated * (1 / eta - 1), abs=1e-7
    )
    assert total["end_stock_gwh"] == pytest.approx(dispatch.soc_mwh.iloc[-1] / 1000, abs=1e-9)
    assert total["absorbed_gwh"] == pytest.approx(
        total["displaced_gwh"] + total["losses_gwh"] + total["end_stock_gwh"], abs=1e-7
    )
    spilled = total["spilled_pump_limited_gwh"] + total["spilled_reservoir_full_gwh"]
    assert total["available_gwh"] == pytest.approx(total["absorbed_gwh"] + spilled, abs=1e-7)
    assert total["spilled_pump_limited_gwh"] == pytest.approx(
        (limits.absorbable_mw - plant.pump_mw).clip(lower=0).sum() / 1000, abs=1e-9
    )
    assert total["spilled_reservoir_full_gwh"] >= -1e-9


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_perfect_foresight_beats_rolling_beats_no_storage(seed: int) -> None:
    limits = daily_cycle(days=12, seed=seed)
    displaced = {
        name: policy.dispatch(limits, PLANT).turbine_mw.sum()
        for name, policy in zip(POLICY_IDS, POLICIES, strict=True)
    }
    assert displaced["perfect"] >= displaced["rolling"] - 1e-3
    assert displaced["perfect"] >= displaced["greedy"] - 1e-3
    assert displaced["rolling"] > 0.0


def test_rolling_policy_never_reads_the_future() -> None:
    limits = daily_cycle(days=10, seed=3)
    cut = pd.Timestamp("2025-03-06", tz="UTC")
    future = limits.index >= cut
    poisoned = DispatchLimits(
        limits.absorbable_mw.where(~future, 1e4), limits.displaceable_mw.where(~future, 0.0)
    )
    policy = RollingPolicy(PersistenceClimatology())
    clean = policy.dispatch(limits, PLANT)
    dirty = policy.dispatch(poisoned, PLANT)
    past = ~future
    assert np.allclose(clean.pump_mw[past], dirty.pump_mw[past])
    assert np.allclose(clean.turbine_mw[past], dirty.turbine_mw[past])


def test_metrics_match_hand_computed_values() -> None:
    plant = StorageSpec(1000.0, 200.0, 200.0, round_trip_efficiency=0.81)
    limits = limits_from([100.0, 0.0], [0.0, 500.0])
    dispatch = GreedyPolicy().dispatch(limits, plant)
    total = dispatch_metrics(dispatch, limits, plant, {"flat": lambda mw: mw * 0.7}).loc["total"]
    assert dispatch.turbine_mw.iloc[1] == pytest.approx(81.0)
    assert total["absorbed_gwh"] == pytest.approx(0.1)
    assert total["displaced_gwh"] == pytest.approx(0.081)
    assert total["co2_avoided_flat_t"] == pytest.approx(56.7)
    assert total["losses_gwh"] == pytest.approx(0.019)
    assert total["equivalent_cycles"] == pytest.approx(0.09)


def test_balance_terms_match_hand_computed_values() -> None:
    plant = StorageSpec(60.0, 80.0, 200.0, round_trip_efficiency=0.81)
    limits = limits_from([100.0, 0.0], [0.0, 27.0])
    dispatch = GreedyPolicy().dispatch(limits, plant)
    total = dispatch_metrics(dispatch, limits, plant, {}).loc["total"]
    assert total["absorbed_gwh"] == pytest.approx(0.06 / 0.9)
    assert total["displaced_gwh"] == pytest.approx(0.027)
    assert total["losses_gwh"] == pytest.approx(0.06 / 0.9 * 0.1 + 0.027 / 9)
    assert total["end_stock_gwh"] == pytest.approx(0.03)
    assert total["available_gwh"] == pytest.approx(0.1)
    assert total["spilled_pump_limited_gwh"] == pytest.approx(0.02)
    assert total["spilled_reservoir_full_gwh"] == pytest.approx(0.08 - 0.06 / 0.9)
    assert total["displaceable_gwh"] == pytest.approx(0.027)


def test_limits_follow_the_synchronous_rule() -> None:
    index = pd.date_range("2025-01-01", periods=3, freq="1h", tz="UTC")
    conditions = pd.DataFrame(
        {"curtailment": [5.0, 0.0, 0.0], "thermal": [150.0, 230.0, 140.0], "thermal_floor": 150.0},
        index=index,
    )
    headline = dispatch_limits(conditions, "curtailment", "above_floor")
    assert headline.displaceable_mw.tolist() == [0.0, 80.0, 0.0]
    relaxed = dispatch_limits(conditions, "curtailment", "above_floor", floor_relaxation_mw=60.0)
    assert relaxed.displaceable_mw.tolist() == [0.0, 140.0, 50.0]
    counted = dispatch_limits(conditions, "curtailment", "counts_toward_floor")
    assert counted.displaceable_mw.tolist() == [0.0, 230.0, 140.0]


def test_forecast_blends_yesterday_with_recent_mean() -> None:
    index = pd.date_range("2025-03-01", periods=48, freq="1h", tz="UTC")
    limits = DispatchLimits(
        pd.Series([0.0] * 24 + [10.0] * 24, index=index), pd.Series(2.0, index=index)
    )
    target = pd.date_range("2025-03-03", periods=2, freq="1h", tz="UTC")
    forecast = PersistenceClimatology(persistence_weight=0.5, climatology_days=2).forecast(
        limits, target
    )
    assert forecast.absorbable_mw.tolist() == [7.5, 7.5]
    assert forecast.displaceable_mw.tolist() == [2.0, 2.0]


def test_oracle_and_split_forecasts_take_each_limit_from_its_source() -> None:
    limits = daily_cycle(days=3, seed=4)
    target = limits.index[30:40]
    history = limits.before(target[0])
    naive = PersistenceClimatology()
    oracle = OracleForecaster(limits).forecast(history, target)
    assert np.array_equal(oracle.absorbable_mw, limits.absorbable_mw[target])
    assert np.array_equal(oracle.displaceable_mw, limits.displaceable_mw[target])
    split = SplitForecaster(naive, OracleForecaster(limits)).forecast(history, target)
    assert np.array_equal(split.absorbable_mw, naive.forecast(history, target).absorbable_mw)
    assert np.array_equal(split.displaceable_mw, limits.displaceable_mw[target])


@settings(max_examples=50, deadline=None)
@given(limits=hourly_limits, efficiency=st.floats(0.4, 1.0), energy=st.floats(10.0, 400.0))
def test_greedy_matches_perfect_foresight_when_hours_are_disjoint(
    limits: DispatchLimits, efficiency: float, energy: float
) -> None:
    plant = StorageSpec(energy, 60.0, 50.0, efficiency)
    greedy = GreedyPolicy().dispatch(limits, plant).turbine_mw.sum()
    perfect = PerfectForesightPolicy().dispatch(limits, plant).turbine_mw.sum()
    assert greedy == pytest.approx(perfect, rel=1e-6, abs=1e-6)


def test_spill_by_floor_gap_is_hand_computed() -> None:
    index = pd.date_range("2025-05-05", periods=4, freq="1h", tz="UTC")
    limits = DispatchLimits(
        pd.Series([60.0, 50.0, 10.0, 0.0], index), pd.Series([0.0, 0.0, 0.0, 20.0], index)
    )
    plant = StorageSpec(energy_mwh=50.0, pump_mw=40.0, turbine_mw=35.0, round_trip_efficiency=1.0)
    dispatch = GreedyPolicy().dispatch(limits, plant)
    gap = pd.Series([0.0, 30.0, 45.0, 100.0], index)
    table = spill_by_floor_gap(dispatch, limits, plant, gap)
    assert table.index.tolist() == [*(label for label, _ in FLOOR_GAP_BANDS), "total"]
    pump_limited = table["spilled_pump_limited_gwh"] * 1000
    reservoir_full = table["spilled_reservoir_full_gwh"] * 1000
    assert pump_limited.tolist() == pytest.approx([20, 10, 0, 0, 30])
    assert reservoir_full.tolist() == pytest.approx([0, 30, 10, 0, 40])
    shares = table["share_of_residual_spill"].tolist()
    assert shares == pytest.approx([2 / 7, 4 / 7, 1 / 7, 0, 1])
    assert table["curtailed_hours"].tolist() == [1, 1, 1, 0, 3]
