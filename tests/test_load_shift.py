from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gcstorage.fleet import (
    BaselineProfile,
    DesalinationFleet,
    FleetSchedule,
    FleetSpec,
    SweptFleet,
    read_recorded_fleet,
    tariff_peak_hours,
)
from gcstorage.forecast import PersistenceClimatology
from gcstorage.load_shift import (
    DayBlocks,
    GreedyShift,
    InfeasibleShiftError,
    LoadShift,
    PerfectForesightShift,
    RollingShift,
    ShiftPolicy,
    check_shift,
)
from gcstorage.load_shift_metrics import shift_metrics
from gcstorage.storage import DispatchLimits

POLICY_IDS = ["greedy", "rolling", "perfect"]


def policies() -> list[ShiftPolicy]:
    return [GreedyShift(), RollingShift(PersistenceClimatology()), PerfectForesightShift()]


def limits_from(absorbable: list[float], displaceable: list[float]) -> DispatchLimits:
    index = pd.date_range("2025-03-03", periods=len(absorbable), freq="1h", tz="UTC")
    curtailment = pd.Series(absorbable, index=index)
    room = pd.Series(displaceable, index=index).where(curtailment <= 0, 0.0)
    return DispatchLimits(curtailment, room)


def fixed_fleet(
    index: pd.DatetimeIndex, baseline: float, limit: float, tank: float, start: float
) -> FleetSchedule:
    return FleetSchedule(
        pd.Series(baseline, index=index), pd.Series(limit, index=index), tank, start
    )


def spec(spare: float, tank_hours: float, baseline: BaselineProfile) -> FleetSpec:
    return FleetSpec(
        daily_volume_m3=120_000.0,
        specific_energy_kwh_m3=4.0,
        spare_fraction=spare,
        tank_hours=tank_hours,
        baseline=baseline,
    )


def solar_days(days: int, seed: int, curtailment_mw: float = 40.0) -> DispatchLimits:
    rng = np.random.default_rng(seed)
    hours = np.arange(days * 24) % 24
    midday = (hours >= 11) & (hours <= 16)
    absorbable = np.where(midday, rng.uniform(0, curtailment_mw, len(hours)), 0.0)
    displaceable = np.where(midday, 0.0, rng.uniform(0, 30, len(hours)))
    return limits_from(list(absorbable), list(displaceable))


hourly_limits = st.lists(
    st.tuples(st.floats(0, 60), st.floats(0, 60)), min_size=1, max_size=96
).map(lambda pairs: limits_from([a for a, _ in pairs], [d for _, d in pairs]))
fleet_specs = st.builds(
    spec,
    spare=st.floats(0, 0.6),
    tank_hours=st.floats(0, 30),
    baseline=st.sampled_from(list(BaselineProfile)),
)


@pytest.mark.parametrize("policy_index", range(3), ids=POLICY_IDS)
@settings(max_examples=30, deadline=None)
@given(limits=hourly_limits, fleet_spec=fleet_specs, start=st.floats(0, 1))
def test_volume_bounds_and_balance_hold(
    policy_index: int, limits: DispatchLimits, fleet_spec: FleetSpec, start: float
) -> None:
    fleet_spec = FleetSpec(**{**fleet_spec.__dict__, "tank_start_fraction": start})
    fleet = SweptFleet(fleet_spec).schedule(limits.index)
    shift = policies()[policy_index].dispatch(limits, fleet)
    check_shift(shift, fleet)
    daily = np.add.reduceat(shift.delta_mw.to_numpy(), DayBlocks.of(limits.index).starts)
    assert np.abs(daily).max() < 1e-6
    total = shift_metrics(shift, limits, fleet, {}).loc["total"]
    spilled = total["spilled_above_spare_gwh"] + total["spilled_within_spare_gwh"]
    assert total["available_gwh"] == pytest.approx(total["absorbed_gwh"] + spilled, abs=1e-9)
    assert total["absorbed_gwh"] == pytest.approx(
        total["displaced_gwh"] + total["induced_curtailment_gwh"], abs=1e-8
    )
    assert total["absorbed_gwh"] <= total["available_gwh"] + 1e-12
    assert total["reduced_above_floor_gwh"] <= total["displaceable_gwh"] + 1e-12
    assert min(total["spilled_above_spare_gwh"], total["spilled_within_spare_gwh"]) >= -1e-12


@pytest.mark.parametrize("policy_index", range(3), ids=POLICY_IDS)
def test_monthly_rows_close_both_balances(policy_index: int) -> None:
    index = pd.date_range("2025-01-30", periods=24 * 4, freq="1h", tz="UTC")
    limits = solar_days(4, seed=3)
    limits = DispatchLimits(
        limits.absorbable_mw.set_axis(index), limits.displaceable_mw.set_axis(index)
    )
    fleet = SweptFleet(spec(0.2, 6.0, BaselineProfile.FLAT)).schedule(index)
    monthly = shift_metrics(policies()[policy_index].dispatch(limits, fleet), limits, fleet, {})
    assert list(monthly.index) == ["2025-01", "2025-02", "total"]
    residual = monthly["absorbed_gwh"] - monthly["displaced_gwh"]
    assert np.allclose(residual, monthly["induced_curtailment_gwh"], atol=1e-9)


@pytest.mark.parametrize("policy_index", range(3), ids=POLICY_IDS)
@pytest.mark.parametrize(
    "case",
    ["no_curtailment", "no_spare", "thermal_at_floor", "no_tank"],
)
def test_no_displacement_without_curtailment_spare_room_or_tank(
    policy_index: int, case: str
) -> None:
    limits = solar_days(5, seed=1)
    spare, tank = 0.3, 12.0
    if case == "no_curtailment":
        limits = DispatchLimits(limits.absorbable_mw * 0.0, limits.displaceable_mw)
    if case == "thermal_at_floor":
        limits = DispatchLimits(limits.absorbable_mw, limits.displaceable_mw * 0.0)
    spare = 0.0 if case == "no_spare" else spare
    tank = 0.0 if case == "no_tank" else tank
    for baseline in BaselineProfile:
        fleet = SweptFleet(spec(spare, tank, baseline)).schedule(limits.index)
        shift = policies()[policy_index].dispatch(limits, fleet)
        total = shift_metrics(shift, limits, fleet, {}).loc["total"]
        assert total["displaced_gwh"] == pytest.approx(0.0, abs=1e-9)
        assert total["reduced_above_floor_gwh"] <= 1e-9


def test_hand_computed_day() -> None:
    limits = limits_from([0.0, 8.0, 0.0, 0.0], [3.0, 0.0, 4.0, 4.0])
    fleet = fixed_fleet(limits.index, baseline=10.0, limit=20.0, tank=10.0, start=5.0)
    greedy = GreedyShift().dispatch(limits, fleet)
    perfect = PerfectForesightShift().dispatch(limits, fleet)
    assert greedy.delta_mw.tolist() == pytest.approx([0.0, 5.0, -4.0, -1.0])
    assert perfect.delta_mw.tolist()[:2] == pytest.approx([-3.0, 8.0])
    assert perfect.delta_mw.iloc[2:].sum() == pytest.approx(-5.0)
    totals = {
        name: shift_metrics(shift, limits, fleet, {}).loc["total"] * 1000
        for name, shift in (("greedy", greedy), ("perfect", perfect))
    }
    assert totals["greedy"]["absorbed_gwh"] == pytest.approx(5.0)
    assert totals["greedy"]["spilled_within_spare_gwh"] == pytest.approx(3.0)
    assert totals["perfect"]["displaced_gwh"] == pytest.approx(8.0)
    assert totals["perfect"]["spilled_within_spare_gwh"] == pytest.approx(0.0)


def test_hand_computed_forced_return_curtails_instead_of_displacing() -> None:
    limits = limits_from([0.0, 8.0, 0.0, 0.0], [4.0, 0.0, 0.0, 0.0])
    fleet = fixed_fleet(limits.index, baseline=10.0, limit=20.0, tank=10.0, start=5.0)
    shift = GreedyShift().dispatch(limits, fleet)
    assert shift.delta_mw.tolist() == pytest.approx([0.0, 5.0, 0.0, -5.0])
    total = shift_metrics(shift, limits, fleet, {}).loc["total"] * 1000
    assert total["absorbed_gwh"] == pytest.approx(5.0)
    assert total["induced_curtailment_gwh"] == pytest.approx(5.0)
    assert total["displaced_gwh"] == pytest.approx(0.0)


def test_hand_computed_co2_values_reduced_minus_added_output() -> None:
    limits = limits_from([6.0, 0.0, 0.0], [0.0, 2.0, 0.0])
    fleet = fixed_fleet(limits.index, baseline=10.0, limit=20.0, tank=10.0, start=0.0)
    shift = GreedyShift().dispatch(limits, fleet)
    assert shift.delta_mw.tolist() == pytest.approx([6.0, -2.0, -4.0])

    def half_tonne(thermal_mw: pd.Series) -> pd.Series:
        return thermal_mw * 0.5

    total = shift_metrics(shift, limits, fleet, {"flat": half_tonne}).loc["total"]
    assert total["co2_avoided_flat_t"] == pytest.approx(1.0)
    assert total["induced_curtailment_gwh"] * 1000 == pytest.approx(4.0)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_perfect_foresight_is_never_beaten(seed: int) -> None:
    limits = solar_days(10, seed=seed)
    fleet = SweptFleet(spec(0.25, 6.0, BaselineProfile.TARIFF)).schedule(limits.index)
    displaced = {
        name: shift_metrics(policy.dispatch(limits, fleet), limits, fleet, {}).loc[
            "total", "displaced_gwh"
        ]
        for name, policy in zip(POLICY_IDS, policies(), strict=True)
    }
    assert displaced["perfect"] >= displaced["rolling"] - 1e-9
    assert displaced["perfect"] >= displaced["greedy"] - 1e-9
    assert displaced["greedy"] > 0


def test_rolling_never_reads_after_its_decision_time() -> None:
    limits = solar_days(8, seed=4)
    fleet = SweptFleet(spec(0.25, 12.0, BaselineProfile.FLAT)).schedule(limits.index)
    cutoff = limits.index[24 * 5]
    future = limits.index >= cutoff
    poisoned = DispatchLimits(
        limits.absorbable_mw.where(~future, 1e4), limits.displaceable_mw.where(~future, 1e4)
    )
    honest = RollingShift(PersistenceClimatology()).dispatch(limits, fleet)
    tainted = RollingShift(PersistenceClimatology()).dispatch(poisoned, fleet)
    before = ~future
    assert np.allclose(honest.delta_mw[before], tainted.delta_mw[before])


def test_tariff_baseline_keeps_daily_volume_and_lowers_weekday_peaks() -> None:
    index = pd.date_range("2025-07-06", periods=24 * 7, freq="1h", tz="UTC")
    tariff = SweptFleet(spec(0.3, 6.0, BaselineProfile.TARIFF)).schedule(index)
    flat = SweptFleet(spec(0.3, 6.0, BaselineProfile.FLAT)).schedule(index)
    days = DayBlocks.of(index).starts
    assert np.allclose(
        np.add.reduceat(tariff.baseline_mw.to_numpy(), days),
        np.add.reduceat(flat.baseline_mw.to_numpy(), days),
    )
    peak = tariff_peak_hours(index)
    assert tariff.baseline_mw[peak].max() < flat.baseline_mw.iloc[0]
    assert (tariff.baseline_mw <= tariff.max_mw + 1e-9).all()
    no_spare = SweptFleet(spec(0.0, 6.0, BaselineProfile.TARIFF)).schedule(index)
    assert np.allclose(no_spare.baseline_mw, flat.baseline_mw)


def test_tariff_peak_hours_follow_local_time_and_weekends() -> None:
    hours = pd.DatetimeIndex(
        ["2025-07-07 09:00", "2025-07-07 14:00", "2025-07-07 08:00", "2025-07-05 10:00"],
        tz="UTC",
    )
    assert tariff_peak_hours(hours).tolist() == [True, False, False, False]


def recorded_copy(swept: FleetSchedule, path: Path) -> DesalinationFleet:
    frame = pd.DataFrame({"baseline_mw": swept.baseline_mw, "max_mw": swept.max_mw})
    frame.index.name = "time_utc"
    frame.to_csv(path)
    return read_recorded_fleet(path, swept.tank_mwh, swept.tank_start_mwh)


@pytest.mark.parametrize("source", ["swept", "recorded"])
def test_fleet_sources_honour_the_same_contract(source: str, tmp_path: Path) -> None:
    limits = solar_days(6, seed=5)
    swept = SweptFleet(spec(0.2, 12.0, BaselineProfile.TARIFF))
    fleet_source: DesalinationFleet = (
        swept if source == "swept" else recorded_copy(swept.schedule(limits.index), tmp_path / "f")
    )
    fleet = fleet_source.schedule(limits.index)
    assert fleet.index.equals(limits.index)
    assert ((fleet.baseline_mw >= 0) & (fleet.baseline_mw <= fleet.max_mw + 1e-9)).all()
    assert 0 <= fleet.tank_start_mwh <= fleet.tank_mwh
    reference = PerfectForesightShift().dispatch(limits, swept.schedule(limits.index))
    shift = PerfectForesightShift().dispatch(limits, fleet)
    check_shift(shift, fleet)
    assert np.allclose(shift.delta_mw, reference.delta_mw, atol=1e-6)


def test_recorded_fleet_refuses_missing_hours(tmp_path: Path) -> None:
    limits = solar_days(2, seed=6)
    swept = SweptFleet(spec(0.2, 12.0, BaselineProfile.FLAT)).schedule(limits.index[:24])
    recorded = recorded_copy(swept, tmp_path / "f.csv")
    with pytest.raises(ValueError, match="lacks 24 hours"):
        recorded.schedule(limits.index)


@pytest.mark.parametrize(
    ("tank_mwh", "delta", "level", "message"),
    [
        (10.0, [2.0, -2.0, 0.0], [7.0, 5.0, 5.0], None),
        (10.0, [6.0, -6.0, 0.0], [11.0, 5.0, 5.0], "load outside"),
        (6.0, [2.0, -2.0, 0.0], [7.0, 5.0, 5.0], "tank level outside"),
        (10.0, [1.0, 0.0, 0.0], [6.0, 6.0, 6.0], "volume changed"),
        (10.0, [2.0, -2.0, 0.0], [5.0, 5.0, 5.0], "does not follow"),
    ],
    ids=["valid", "power", "tank", "volume", "level"],
)
def test_check_shift_rejects_each_broken_limit(
    tank_mwh: float, delta: list[float], level: list[float], message: str | None
) -> None:
    index = pd.date_range("2025-03-03", periods=3, freq="1h", tz="UTC")
    fleet = FleetSchedule(pd.Series(5.0, index), pd.Series(10.0, index), tank_mwh, 5.0)
    shift = LoadShift(pd.Series(delta, index), pd.Series(level, index))
    if message is None:
        check_shift(shift, fleet)
        return
    with pytest.raises(InfeasibleShiftError, match=message):
        check_shift(shift, fleet)
