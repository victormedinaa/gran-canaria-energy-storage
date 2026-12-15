from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gcstorage.chira_metrics import TOTAL_LABEL
from gcstorage.combined import (
    Pair,
    after_shift,
    joint,
    lexicographic_shift_first,
    lexicographic_storage_first,
    pair_totals,
    shift_first,
    storage_first,
)
from gcstorage.config import load_desalination_config
from gcstorage.desalination import (
    METRICS,
    ShiftKey,
    curtailment_by_local_hour,
    fleet_table,
    headline_summary,
    run_keys,
)
from gcstorage.fleet import BaselineProfile, FleetSchedule, FleetSpec, SweptFleet
from gcstorage.forecast import PersistenceClimatology
from gcstorage.load_shift import GreedyShift, PerfectForesightShift, RollingShift, ShiftPolicy
from gcstorage.load_shift_metrics import account
from gcstorage.official import MONTH_LABEL
from gcstorage.policies import GreedyPolicy, PerfectForesightPolicy, RollingPolicy, StoragePolicy
from gcstorage.storage import DispatchLimits, StorageSpec, check_dispatch

from .helpers import REPO_ROOT

PLANT = StorageSpec(energy_mwh=150.0, pump_mw=40.0, turbine_mw=35.0, round_trip_efficiency=0.75)
FAMILIES: dict[str, tuple[StoragePolicy, ShiftPolicy]] = {
    "greedy": (GreedyPolicy(), GreedyShift()),
    "rolling": (RollingPolicy(PersistenceClimatology()), RollingShift(PersistenceClimatology())),
    "perfect": (PerfectForesightPolicy(), PerfectForesightShift()),
}


OrderSolver = Callable[[DispatchLimits, tuple[StorageSpec, FleetSchedule]], Pair]


def zero(_: pd.Series) -> pd.Series:
    return _ * 0.0


def limits_for(days: int, seed: int, peak_mw: float) -> DispatchLimits:
    rng = np.random.default_rng(seed)
    index = pd.date_range("2025-05-05", periods=days * 24, freq="1h", tz="UTC")
    midday = (index.hour >= 11) & (index.hour <= 16)
    curtailment = np.where(midday, rng.uniform(0, peak_mw, len(index)), 0.0)
    room = np.where(midday, 0.0, rng.uniform(0, 40, len(index)))
    return DispatchLimits(pd.Series(curtailment, index), pd.Series(room, index))


def fleet_for(spare: float) -> SweptFleet:
    return SweptFleet(FleetSpec(150_000.0, 4.0, spare, 12.0, BaselineProfile.TARIFF))


@pytest.mark.parametrize("family", list(FAMILIES))
@settings(max_examples=10, deadline=None)
@given(seed=st.integers(0, 10_000), peak=st.floats(1.0, 120.0), spare=st.floats(0, 0.5))
def test_pairs_never_absorb_more_than_the_curtailment(
    family: str, seed: int, peak: float, spare: float
) -> None:
    limits = limits_for(3, seed, peak)
    fleet = fleet_for(spare).schedule(limits.index)
    storage_policy, shift_policy = FAMILIES[family]
    dispatch = storage_policy.dispatch(limits, PLANT)
    check_dispatch(dispatch, limits, PLANT)
    pairs = [
        storage_first(limits, dispatch, fleet, shift_policy),
        shift_first(limits, (PLANT, fleet), FAMILIES[family]),
    ]
    if family == "perfect":
        pairs.append(joint(limits, (PLANT, fleet)))
    available = limits.absorbable_mw.sum() / 1000
    for pair in pairs:
        totals = pair_totals(pair, PLANT, zero)
        assert totals["available_gwh"] == pytest.approx(available)
        assert totals["net_absorbed_gwh"] <= available + 1e-9
        hourly = account(pair.shift, pair.shift_limits)
        taken = pair.dispatch.pump_mw + hourly.absorbed - hourly.induced_curtailment
        assert (taken <= limits.absorbable_mw + 1e-6).all()


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_joint_optimum_is_at_least_either_perfect_order(seed: int) -> None:
    limits = limits_for(4, seed, 80.0)
    fleet = fleet_for(0.3).schedule(limits.index)
    dispatch = PerfectForesightPolicy().dispatch(limits, PLANT)
    combined = {
        "storage_first": storage_first(limits, dispatch, fleet, PerfectForesightShift()),
        "shift_first": shift_first(limits, (PLANT, fleet), FAMILIES["perfect"]),
        "joint": joint(limits, (PLANT, fleet)),
    }
    displaced = {
        name: pair_totals(pair, PLANT, zero)["combined_displaced_gwh"]
        for name, pair in combined.items()
    }
    assert displaced["joint"] >= displaced["storage_first"] - 1e-7
    assert displaced["joint"] >= displaced["shift_first"] - 1e-7


def test_spill_split_is_pro_rata_to_curtailment_above_the_pump_rating() -> None:
    index = pd.date_range("2025-05-05", periods=4, freq="1h", tz="UTC")
    limits = DispatchLimits(
        pd.Series([60.0, 60.0, 0.0, 0.0], index), pd.Series([0.0, 0.0, 50.0, 50.0], index)
    )
    plant = StorageSpec(energy_mwh=50.0, pump_mw=40.0, turbine_mw=35.0, round_trip_efficiency=1.0)
    fleet = FleetSchedule(pd.Series(5.0, index), pd.Series(10.0, index), 10.0, 0.0)
    dispatch = GreedyPolicy().dispatch(limits, plant)
    pair = storage_first(limits, dispatch, fleet, GreedyShift())
    assert pair.shift.delta_mw.tolist() == pytest.approx([5.0, 5.0, -5.0, -5.0])
    totals = pair_totals(pair, plant, zero)
    assert totals["desalination_from_pump_limited_gwh"] * 1000 == pytest.approx(5.0 + 5.0 * 0.4)
    assert totals["desalination_from_other_spill_gwh"] * 1000 == pytest.approx(5.0 * 0.6)
    reverse = pair_totals(shift_first(limits, (plant, fleet), FAMILIES["greedy"]), plant, zero)
    assert np.isnan(reverse["desalination_from_pump_limited_gwh"])


def test_residual_after_shift_hands_back_induced_curtailment_and_added_thermal() -> None:
    index = pd.date_range("2025-05-05", periods=3, freq="1h", tz="UTC")
    limits = DispatchLimits(pd.Series([5.0, 0.0, 0.0], index), pd.Series([0.0, 1.0, 0.0], index))
    fleet = SweptFleet(FleetSpec(24_000.0, 1.0, 0.5, 10.0, tank_start_fraction=0.0))
    schedule = fleet.schedule(index)
    shift = GreedyShift().dispatch(limits, schedule)
    assert shift.delta_mw.tolist() == pytest.approx([1.0, -1.0, 0.0])
    residual = after_shift(limits, shift)
    assert residual.absorbable_mw.tolist() == pytest.approx([4.0, 0.0, 0.0])
    assert residual.displaceable_mw.tolist() == pytest.approx([0.0, 0.0, 0.0])


def test_committed_config_grid_has_sweep_and_band_blocks() -> None:
    config = load_desalination_config(REPO_ROOT / "configs" / "desalination.yaml")
    keys = run_keys(config, ("central", "high", "neutral"))
    sweep = 2 * 2 * 3 * 7 * 4
    band_extra = 2 * 2 * 3 * (3 * 3 - 1)
    start_extra = 2 * 2 * 3 * 3 * (3 - 1)
    assert len(keys) == sweep + band_extra + start_extra
    assert len(set(keys)) == len(keys)
    assert {key.shape for key in keys} == {"central", "high", "neutral"}
    assert {key.tank_start_fraction for key in keys} == {0.0, 0.5, 1.0}
    off_centre = [key for key in keys if key.tank_start_fraction != 0.5]
    assert {key.spare_fraction for key in off_centre} == {0.1}
    assert {key.specific_energy_kwh_m3 for key in off_centre} == {3.93}


def synthetic_total(key: ShiftKey) -> float:
    shape_offset = {"central": 0.0, "high": 100.0, "neutral": -100.0}[key.shape]
    return 10.0 * key.tank_start_fraction + key.specific_energy_kwh_m3 + shape_offset


def test_headline_summary_separates_shape_start_and_grid_bands() -> None:
    config = load_desalination_config(REPO_ROOT / "configs" / "desalination.yaml")
    shapes = ("central", "high", "neutral")
    rows = [
        {**asdict(key), **dict.fromkeys(METRICS, synthetic_total(key))}
        for key in run_keys(config, shapes)
    ]
    runs = pd.DataFrame(rows).assign(**{MONTH_LABEL: TOTAL_LABEL})
    summary = headline_summary(runs, config, shapes).set_index(["fleet", "baseline", "policy"])
    row = summary[summary["metric"] == "displaced_gwh"].loc[("island", "flat", "perfect")]
    assert row["central"] == pytest.approx(5.0 + 3.93)
    assert (row["shape_min"], row["shape_max"]) == pytest.approx((-100 + 8.93, 100 + 8.93))
    assert (row["start_min"], row["start_max"]) == pytest.approx((3.93, 13.93))
    assert (row["grid_min"], row["grid_max"]) == pytest.approx((-100 + 3.93, 100 + 13.93))


def test_config_rejects_a_central_value_outside_its_sweep(tmp_path: Path) -> None:
    text = (REPO_ROOT / "configs" / "desalination.yaml").read_text(encoding="utf-8")
    path = tmp_path / "bad.yaml"
    path.write_text(text.replace("central_tank_hours: 12.0", "central_tank_hours: 9.0"))
    with pytest.raises(ValueError, match="central value"):
        load_desalination_config(path)


def test_fleet_table_matches_hand_computed_sizes() -> None:
    config = load_desalination_config(REPO_ROOT / "configs" / "desalination.yaml")
    table = fleet_table(config).set_index(["fleet", "specific_energy_kwh_m3"])
    island = table.loc[("island", 4.1)]
    assert island["mean_mw"] == pytest.approx(233_151 * 4.1 / 24 / 1000)
    assert island["annual_energy_gwh"] == pytest.approx(233_151 * 4.1 * 365 / 1e6)
    assert island["max_mw"] == pytest.approx(island["mean_mw"] / 0.9)
    assert island["tank_mwh"] == pytest.approx(12 * island["mean_mw"])


def test_curtailment_by_local_hour_shares_are_hand_computed() -> None:
    index = pd.date_range("2025-07-07 08:00", periods=4, freq="1h", tz="UTC")
    limits = DispatchLimits(pd.Series([2.0, 6.0, 0.0, 0.0], index), pd.Series(0.0, index))
    table = curtailment_by_local_hour({"central": limits})["central"]
    assert table["9"] == pytest.approx(2.0)
    assert table["10"] == pytest.approx(6.0)
    assert table["peak_share"] == pytest.approx(0.75)
    assert table["peak_hours_share"] == pytest.approx(0.75)


def test_midday_shares_separate_weekdays_from_weekends() -> None:
    index = pd.DatetimeIndex(["2025-07-12 09:00", "2025-07-14 09:00", "2025-07-14 23:00"], tz="UTC")
    limits = DispatchLimits(pd.Series([4.0, 4.0, 2.0], index), pd.Series(0.0, index))
    table = curtailment_by_local_hour({"central": limits})["central"]
    assert table["midday_share"] == pytest.approx(0.8)
    assert table["weekday_midday_share"] == pytest.approx(0.4)
    assert table["peak_share"] == pytest.approx(0.4)
    assert table["night_share"] == pytest.approx(0.2)


@pytest.mark.parametrize(
    "baseline", [[5.0, 0.0, 5.0], [5.0, 5.0, 0.0]], ids=["cut_late", "cut_early"]
)
@pytest.mark.parametrize(
    "order", [lexicographic_storage_first, lexicographic_shift_first], ids=["chira", "load"]
)
def test_lexicographic_orders_do_not_depend_on_tie_breaks(
    baseline: list[float], order: OrderSolver
) -> None:
    index = pd.date_range("2025-05-05", periods=3, freq="1h", tz="UTC")
    limits = DispatchLimits(pd.Series([10.0, 0.0, 0.0], index), pd.Series([0.0, 5.0, 5.0], index))
    plant = StorageSpec(energy_mwh=5.0, pump_mw=5.0, turbine_mw=5.0, round_trip_efficiency=1.0)
    fleet = FleetSchedule(pd.Series(baseline, index), pd.Series(10.0, index), 10.0, 0.0)
    pair = order(limits, (plant, fleet))
    totals = pair_totals(pair, plant, zero)
    assert totals["chira_displaced_gwh"] * 1000 == pytest.approx(5.0, abs=1e-3)
    assert totals["desalination_displaced_gwh"] * 1000 == pytest.approx(5.0, abs=1e-3)
    assert totals["combined_displaced_gwh"] * 1000 == pytest.approx(10.0, abs=1e-3)
