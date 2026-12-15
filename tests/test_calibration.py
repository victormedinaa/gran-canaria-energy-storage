import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from gcstorage import columns as col
from gcstorage.calibration import MonthlyCalibratedCurtailment, fill_under_caps, hours_in_month
from gcstorage.config import ReferenceConfig
from gcstorage.curtailment import CalibrationError, CurtailmentBand
from gcstorage.errors import CoverageError
from gcstorage.official_comparison import annual_comparison, monthly_comparison
from gcstorage.shapes import CentralShape, ShapeInputs, calibrate_shape, guard_sensitivity

TOLERANCE = 1e-6
UNBOUNDED = 1e9

values = st.one_of(st.just(0.0), st.floats(min_value=1e-3, max_value=100.0))


@st.composite
def shape_caps_total(draw: st.DrawFn) -> tuple[np.ndarray, np.ndarray, float]:
    size = draw(st.integers(min_value=1, max_value=40))
    shape = np.array(draw(st.lists(values, min_size=size, max_size=size)))
    caps = np.array(draw(st.lists(values, min_size=size, max_size=size)))
    total = draw(st.floats(min_value=0.0, max_value=5000.0, allow_nan=False))
    return shape, caps, total


def band_over(start: str, hours: int, low: float, central: float, high: float) -> CurtailmentBand:
    index = pd.date_range(start, periods=hours, freq="1h", tz="UTC", name=col.TIME_INDEX)
    return CurtailmentBand(
        pd.Series(low, index=index), pd.Series(central, index=index), pd.Series(high, index=index)
    )


def unbounded(band: CurtailmentBand) -> pd.Series:
    return pd.Series(UNBOUNDED, index=band.central.index)


def shape_inputs(raw: CurtailmentBand, official_mwh: pd.Series) -> ShapeInputs:
    index = raw.central.index
    observed = pd.DataFrame(0.0, index=index, columns=list(col.POWER_COLUMNS))
    return ShapeInputs(raw, official_mwh, observed, pd.Series(0.0, index=index))


def calibrate_central(
    raw: CurtailmentBand, official_mwh: pd.Series, headroom: pd.Series
) -> MonthlyCalibratedCurtailment:
    return calibrate_shape(CentralShape(), shape_inputs(raw, official_mwh), headroom)


@given(shape_caps_total())
def test_no_hour_exceeds_its_cap(case: tuple[np.ndarray, np.ndarray, float]) -> None:
    shape, caps, total = case
    fill = fill_under_caps(shape, caps, total)
    assert (fill.values <= caps + TOLERANCE).all()
    assert (fill.values >= 0).all()
    assert (fill.values[shape == 0] == 0).all()


@given(shape_caps_total())
def test_total_is_preserved_whenever_it_fits(case: tuple[np.ndarray, np.ndarray, float]) -> None:
    shape, caps, total = case
    room = float(caps[shape > 0].sum())
    fill = fill_under_caps(shape, caps, total)
    if total <= room:
        assert fill.values.sum() == pytest.approx(total, abs=TOLERANCE)
        assert fill.residual == pytest.approx(0.0, abs=TOLERANCE)


@given(shape_caps_total())
def test_residual_equals_excess_when_caps_bind(case: tuple[np.ndarray, np.ndarray, float]) -> None:
    shape, caps, total = case
    room = float(caps[shape > 0].sum())
    fill = fill_under_caps(shape, caps, total)
    if total > room:
        assert fill.residual == pytest.approx(total - room, abs=TOLERANCE)
        assert np.allclose(fill.values[shape > 0], caps[shape > 0])


@given(shape_caps_total())
def test_series_is_unchanged_when_no_cap_binds(case: tuple[np.ndarray, np.ndarray, float]) -> None:
    shape, caps, total = case
    if shape.sum() == 0:
        return
    proportional = shape * total / shape.sum()
    fill = fill_under_caps(shape, np.maximum(caps, proportional), total)
    assert np.allclose(fill.values, proportional)
    assert fill.hours_capped == 0


def test_fill_rejects_negative_or_mismatched_input() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        fill_under_caps(np.array([1.0, -1.0]), np.array([1.0, 1.0]), 1.0)
    with pytest.raises(ValueError, match="same length"):
        fill_under_caps(np.array([1.0]), np.array([1.0, 1.0]), 1.0)


def test_hours_in_month_follow_canary_time() -> None:
    assert hours_in_month("2025-01") == 744
    assert hours_in_month("2025-03") == 743
    assert hours_in_month("2025-10") == 745


def test_calibration_matches_official_monthly_totals_and_keeps_shape() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1.0, 2.0)
    raw.central.iloc[:10] = 5.0
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 3000.0}), unbounded(raw))
    series = calibrated.calibrated.central
    assert series.sum() == pytest.approx(3000.0)
    assert series.iloc[0] / series.iloc[-1] == pytest.approx(5.0)
    assert calibrated.factors.loc["2025-01", "shape"] == "central"
    assert calibrated.factors.loc["2025-01", "hours_capped"] == 0


def test_binding_caps_move_excess_to_other_hours_of_the_month() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1.0, 2.0)
    raw.central.iloc[:10] = 5.0
    headroom = pd.Series(4.0, index=raw.central.index)
    headroom.iloc[:10] = 5.0
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 2500.0}), headroom)
    series = calibrated.calibrated.central
    factors = calibrated.factors.loc["2025-01"]
    assert (series <= headroom + TOLERANCE).all()
    assert series.sum() == pytest.approx(2500.0)
    assert factors["hours_capped"] == 10
    assert factors["residual_mwh"] == pytest.approx(0.0)
    assert series.iloc[-1] == pytest.approx((2500.0 - 50.0) / 734)


def test_month_that_cannot_fit_reports_annualised_residual() -> None:
    raw = band_over("2025-01-01", 372, 0.0, 1.0, 2.0)
    headroom = pd.Series(1.0, index=raw.central.index)
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 1000.0}), headroom)
    factors = calibrated.factors.loc["2025-01"]
    assert factors["placed_mwh"] == pytest.approx(744.0)
    assert factors["residual_mwh"] == pytest.approx(256.0)
    assert factors["hours_capped"] == 372


def test_partial_month_is_annualised_before_scaling() -> None:
    raw = band_over("2025-01-01", 372, 0.0, 1.0, 2.0)
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 744.0}), unbounded(raw))
    assert calibrated.factors.loc["2025-01", "factor"] == pytest.approx(1.0)
    assert calibrated.calibrated.central.sum() == pytest.approx(372.0)


def test_missing_headroom_raises() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1.0, 2.0)
    with pytest.raises(CoverageError, match="headroom"):
        calibrate_central(raw, pd.Series({"2025-01": 10.0}), unbounded(raw).iloc[:-1])


def test_zero_central_month_falls_back_to_high_shape() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 2.0)
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 744.0}), unbounded(raw))
    assert calibrated.factors.loc["2025-01", "shape"] == "high"
    assert calibrated.calibrated.central.sum() == pytest.approx(744.0)


def test_month_without_any_shape_raises() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 0.0)
    with pytest.raises(CalibrationError):
        calibrate_central(raw, pd.Series({"2025-01": 10.0}), unbounded(raw))


def test_nearly_zero_central_shape_falls_back_to_high() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 2.0)
    raw.central.iloc[:3] = 1.0
    calibrated = calibrate_central(raw, pd.Series({"2025-01": 744.0}), unbounded(raw))
    assert calibrated.factors.loc["2025-01", "shape"] == "high"
    assert calibrated.calibrated.central.max() == pytest.approx(1.0)


def test_guard_sensitivity_switches_shape_only_below_needed_factor() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 2.0)
    raw.central.iloc[:3] = 1.0
    inputs = shape_inputs(raw, pd.Series({"2025-01": 744.0}))
    table = guard_sensitivity(inputs, unbounded(raw), (10.0, float("inf")))
    assert table.loc[10.0, "months_high_shape"] == 1
    assert table.loc[float("inf"), "months_high_shape"] == 0
    assert table.loc[float("inf"), "hours_with_curtailment"] == 3
    assert table["calibrated_gwh"].tolist() == pytest.approx([0.744, 0.744])


def test_monthly_and_annual_comparison_hand_computed() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1000.0, 3000.0)
    calibration = calibrate_central(raw, pd.Series({"2025-01": 1_488_000.0}), unbounded(raw))
    observed = pd.DataFrame(0.0, index=raw.central.index, columns=list(col.POWER_COLUMNS))
    observed[col.WIND] = 2000.0
    official = pd.DataFrame(
        {"rtt_mwh": [0.0], "balance_mwh": [1_488_000.0], "total_mwh": [1_488_000.0]},
        index=pd.Index(["2025-01"], name="month"),
    )
    monthly = monthly_comparison(raw, calibration, observed, official)
    row = monthly.loc["2025-01"]
    assert row["raw_central_gwh"] == pytest.approx(744.0)
    assert row["official_total_gwh"] == pytest.approx(1488.0)
    assert row["calibrated_gwh"] == pytest.approx(1488.0)
    assert row["calibrated_residual_gwh"] == pytest.approx(0.0)
    assert row["official_share"] == pytest.approx(0.5)
    assert bool(row["official_in_raw_band"])
    press = ReferenceConfig(year=2025, curtailment_gwh=1500.0, share_of_potential=0.5, citation="x")
    annual = annual_comparison(monthly, press).set_index("series")
    assert annual.loc["raw estimate central", "ratio_to_official"] == pytest.approx(0.5)
    assert annual.loc["press figure", "gwh"] == 1500.0
    assert (annual["year"] == 2025).all()


def test_press_row_only_in_its_year() -> None:
    raw = band_over("2025-12-01", 31 * 24 + 31 * 24, 0.0, 1.0, 2.0)
    official_mwh = pd.Series({"2025-12": 744.0, "2026-01": 744.0})
    calibration = calibrate_central(raw, official_mwh, unbounded(raw))
    observed = pd.DataFrame(1.0, index=raw.central.index, columns=list(col.POWER_COLUMNS))
    official = pd.DataFrame(
        {"rtt_mwh": 0.0, "balance_mwh": official_mwh, "total_mwh": official_mwh}
    )
    press = ReferenceConfig(year=2025, curtailment_gwh=1.0, share_of_potential=0.5, citation="x")
    annual = annual_comparison(monthly_comparison(raw, calibration, observed, official), press)
    assert sorted(set(annual["year"])) == [2025, 2026]
    assert annual.loc[annual["series"] == "press figure", "year"].tolist() == [2025]


def test_level_is_undefined_when_every_hour_is_capped() -> None:
    fill = fill_under_caps(np.array([1.0, 2.0, 0.0]), np.array([1.0, 1.0, 5.0]), 10.0)
    assert np.isnan(fill.level)
    assert fill.residual == pytest.approx(8.0)
    assert fill.hours_capped == 2
