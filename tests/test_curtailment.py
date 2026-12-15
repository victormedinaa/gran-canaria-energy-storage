import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gcstorage import columns as col
from gcstorage.calibration import renewable_headroom
from gcstorage.conditions import hourly_conditions
from gcstorage.config import CurtailmentConfig
from gcstorage.curtailment import (
    CurtailmentBand,
    CurtailmentSource,
    EstimatedCurtailment,
    EstimationInputs,
    RecordedCurtailment,
    alternate_days,
    estimate_curtailment,
    fit_power_curve,
    thermal_floor,
    unconstrained_hours,
)
from gcstorage.errors import CoverageError
from gcstorage.official import local_month_labels
from gcstorage.shapes import SHAPE_NAMES, ShapeInputs, build_shape, calibrate_shape
from gcstorage.weather import SHORTWAVE, WIND_SPEED

SETTINGS = CurtailmentConfig()
WIND_MW = 100.0
PV_MW = 50.0
PV_RATIO = 0.8


def true_wind_factor(speed: np.ndarray) -> np.ndarray:
    return np.clip((speed - 3.0) / 9.0, 0.0, 1.0)


def synthetic_inputs(curtailed_fraction: float = 0.5) -> tuple[EstimationInputs, pd.Series]:
    rng = np.random.default_rng(7)
    index = pd.date_range("2023-06-01", periods=24 * 60, freq="1h", tz="UTC", name=col.TIME_INDEX)
    speed = rng.uniform(0.0, 15.0, len(index))
    hour = index.hour.to_numpy()
    ghi = np.clip(np.sin((hour - 6) / 12 * np.pi), 0.0, None) * 900.0
    wind_potential = WIND_MW * true_wind_factor(speed)
    pv_potential = PV_MW * PV_RATIO * ghi / 1000.0
    thermal = pd.Series(rng.uniform(200.0, 400.0, len(index)), index=index)
    floor = thermal_floor(thermal, SETTINGS.floor_quantile)
    free = unconstrained_hours(thermal, floor, SETTINGS.central_margin_mw).to_numpy()
    keep = np.where(free, 1.0, 1.0 - curtailed_fraction)
    observed = pd.DataFrame(0.0, index=index, columns=list(col.POWER_COLUMNS))
    observed[col.WIND] = wind_potential * keep
    observed[col.SOLAR_PV] = pv_potential * keep
    observed[col.COMBINED_CYCLE] = thermal
    injected = pd.Series((wind_potential + pv_potential) * (1.0 - keep), index=index)
    weather = pd.DataFrame({WIND_SPEED: speed, SHORTWAVE: ghi}, index=index)
    capacity = pd.DataFrame({col.WIND: WIND_MW, col.SOLAR_PV: PV_MW}, index=index)
    return EstimationInputs.aligned(observed, weather, capacity), injected


def test_central_estimate_recovers_injected_curtailment() -> None:
    inputs, injected = synthetic_inputs()
    band = estimate_curtailment(inputs, SETTINGS).estimate
    assert band.central.sum() == pytest.approx(injected.sum(), rel=0.05)
    assert band.low.sum() <= injected.sum() <= band.high.sum()


def test_estimate_is_zero_on_unconstrained_hours() -> None:
    inputs, _ = synthetic_inputs()
    band = estimate_curtailment(inputs, SETTINGS).estimate
    floor = thermal_floor(inputs.thermal, SETTINGS.floor_quantile)
    central_free = unconstrained_hours(inputs.thermal, floor, SETTINGS.central_margin_mw)
    always_free = unconstrained_hours(inputs.thermal, floor, max(SETTINGS.margins_mw))
    assert (band.central[central_free] == 0.0).all()
    assert (band.high[always_free] == 0.0).all()


def test_no_curtailment_gives_small_estimate() -> None:
    inputs, injected = synthetic_inputs(curtailed_fraction=0.0)
    band = estimate_curtailment(inputs, SETTINGS).estimate
    potential = inputs.observed[list(col.VARIABLE_RENEWABLE)].sum(axis=1).sum()
    assert injected.sum() == 0.0
    assert band.central.sum() < 0.02 * potential


def test_diagnostics_report_holdout_scores_per_year() -> None:
    inputs, _ = synthetic_inputs(curtailed_fraction=0.0)
    diagnostics = estimate_curtailment(inputs, SETTINGS).diagnostics
    assert diagnostics.index.tolist() == [2023]
    assert diagnostics.loc[2023, "wind_nrmse"] < 0.05


def contract_sources() -> list[CurtailmentSource]:
    inputs, injected = synthetic_inputs()
    estimated = estimate_curtailment(inputs, SETTINGS)
    months = local_month_labels(pd.DatetimeIndex(injected.index))
    official = injected.groupby(months.to_numpy()).sum() * 1.5
    floor = thermal_floor(inputs.thermal, SETTINGS.floor_quantile)
    shaped = ShapeInputs(estimated.estimate, official, inputs.observed, floor)
    headroom = renewable_headroom(inputs)
    calibrated = [
        calibrate_shape(build_shape(name, SETTINGS.central_margin_mw), shaped, headroom)
        for name in SHAPE_NAMES
    ]
    return [estimated, RecordedCurtailment(injected), *calibrated]


SOURCE_IDS = ["estimated", "recorded", *(f"calibrated_{name}" for name in SHAPE_NAMES)]


@pytest.mark.parametrize("source", contract_sources(), ids=SOURCE_IDS)
def test_curtailment_source_contract(source: CurtailmentSource) -> None:
    index = pd.date_range("2023-06-10", periods=48, freq="1h", tz="UTC")
    band = source.band(index)
    assert band.central.index.equals(index)
    assert (band.low >= 0.0).all()
    assert (band.low <= band.central).all()
    assert (band.central <= band.high).all()
    outside = pd.date_range("2030-01-01", periods=3, freq="1h", tz="UTC")
    with pytest.raises(CoverageError):
        source.band(outside)


def test_recorded_curtailment_reads_csv(tmp_path) -> None:
    path = tmp_path / "official.csv"
    path.write_text("time_utc,curtailment_mw\n2025-01-01T00:00:00Z,4.5\n", encoding="utf-8")
    index = pd.DatetimeIndex(["2025-01-01T00:00:00Z"])
    assert RecordedCurtailment.from_csv(path).band(index).central.iloc[0] == 4.5


def test_band_rejects_disordered_bounds() -> None:
    index = pd.date_range("2025-01-01", periods=2, freq="1h", tz="UTC")
    low, high = pd.Series([0.0, 2.0], index=index), pd.Series([1.0, 1.0], index=index)
    with pytest.raises(ValueError, match="low <= central <= high"):
        CurtailmentBand(low, high, high)


def test_estimated_is_a_curtailment_source() -> None:
    assert isinstance(contract_sources()[0], EstimatedCurtailment)


@settings(max_examples=50, deadline=None)
@given(st.lists(st.tuples(st.floats(0.0, 25.0), st.floats(0.0, 1.0)), min_size=0, max_size=200))
def test_power_curve_is_non_decreasing_and_bounded(points: list[tuple[float, float]]) -> None:
    anchored = [*points, (1.0, 0.1), (10.0, 0.5)]
    speed = pd.Series([p[0] for p in anchored])
    factor = pd.Series([p[1] for p in anchored])
    curve = fit_power_curve(speed, factor, 0.5, CurtailmentConfig(min_bin_hours=1))
    values = curve(pd.Series(np.linspace(0.0, 30.0, 61)))
    assert (np.diff(values.to_numpy()) >= -1e-12).all()
    assert values.between(0.0, 1.0).all()


def test_alternate_days_split_is_balanced_for_strided_days() -> None:
    days = pd.DatetimeIndex(["2025-01-01", "2025-01-05", "2025-01-09", "2025-01-13"], tz="UTC")
    index = pd.DatetimeIndex([d + pd.Timedelta(hours=h) for d in days for h in (0, 12)])
    assert alternate_days(index).tolist() == [True, True, False, False] * 2


@pytest.mark.parametrize("source_id", SOURCE_IDS)
def test_hourly_conditions_bundle_any_curtailment_source(source_id: str) -> None:
    inputs, _ = synthetic_inputs()
    source = dict(zip(SOURCE_IDS, contract_sources(), strict=True))[source_id]
    conditions = hourly_conditions(inputs.observed, source, SETTINGS.floor_quantile)
    frame = conditions.to_frame()
    assert list(frame.columns) == [
        "curtailment_low",
        "curtailment_central",
        "curtailment_high",
        "demand",
        "thermal",
        "thermal_floor",
    ]
    assert (conditions.thermal_floor <= conditions.thermal.max()).all()
    assert frame.index.equals(inputs.observed.index)


def test_month_floor_tracks_each_month_separately() -> None:
    index = pd.date_range("2025-01-01", "2025-02-28 23:00", freq="1h", tz="UTC")
    thermal = pd.Series(np.where(index.month == 1, 300.0, 200.0), index=index)
    by_month = thermal_floor(thermal, 0.05, "month")
    by_season = thermal_floor(thermal, 0.05, "season")
    assert by_month[index.month == 1].unique().tolist() == [300.0]
    assert by_season.unique().tolist() == [200.0]
