import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.calibration import calibrate_to_monthly, hours_in_month
from gcstorage.config import ReferenceConfig
from gcstorage.curtailment import CalibrationError, CurtailmentBand
from gcstorage.official_comparison import annual_comparison, monthly_comparison


def band_over(start: str, hours: int, low: float, central: float, high: float) -> CurtailmentBand:
    index = pd.date_range(start, periods=hours, freq="1h", tz="UTC", name=col.TIME_INDEX)
    return CurtailmentBand(
        pd.Series(low, index=index), pd.Series(central, index=index), pd.Series(high, index=index)
    )


def test_hours_in_month_follow_canary_time() -> None:
    assert hours_in_month("2025-01") == 744
    assert hours_in_month("2025-03") == 743
    assert hours_in_month("2025-10") == 745


def test_calibration_matches_official_monthly_totals_and_keeps_shape() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1.0, 2.0)
    raw.central.iloc[:10] = 5.0
    official = pd.Series({"2025-01": 3000.0})
    calibrated = calibrate_to_monthly(raw, official)
    series = calibrated.calibrated.central
    assert series.sum() == pytest.approx(3000.0)
    assert series.iloc[0] / series.iloc[-1] == pytest.approx(5.0)
    assert calibrated.factors.loc["2025-01", "shape"] == "central"


def test_partial_month_is_annualised_before_scaling() -> None:
    raw = band_over("2025-01-01", 372, 0.0, 1.0, 2.0)
    calibrated = calibrate_to_monthly(raw, pd.Series({"2025-01": 744.0}))
    assert calibrated.factors.loc["2025-01", "factor"] == pytest.approx(1.0)
    assert calibrated.calibrated.central.sum() == pytest.approx(372.0)


def test_zero_central_month_falls_back_to_high_shape() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 2.0)
    calibrated = calibrate_to_monthly(raw, pd.Series({"2025-01": 744.0}))
    assert calibrated.factors.loc["2025-01", "shape"] == "high"
    assert calibrated.calibrated.central.sum() == pytest.approx(744.0)


def test_month_without_any_shape_raises() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 0.0)
    with pytest.raises(CalibrationError):
        calibrate_to_monthly(raw, pd.Series({"2025-01": 10.0}))


def test_monthly_and_annual_comparison_hand_computed() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 1000.0, 3000.0)
    calibrated = calibrate_to_monthly(raw, pd.Series({"2025-01": 1_488_000.0})).calibrated
    observed = pd.DataFrame(0.0, index=raw.central.index, columns=list(col.POWER_COLUMNS))
    observed[col.WIND] = 2000.0
    official = pd.DataFrame(
        {"rtt_mwh": [0.0], "balance_mwh": [1_488_000.0], "total_mwh": [1_488_000.0]},
        index=pd.Index(["2025-01"], name="month"),
    )
    monthly = monthly_comparison(raw, calibrated, observed, official)
    row = monthly.loc["2025-01"]
    assert row["raw_central_gwh"] == pytest.approx(744.0)
    assert row["official_total_gwh"] == pytest.approx(1488.0)
    assert row["calibrated_gwh"] == pytest.approx(1488.0)
    assert row["official_share"] == pytest.approx(0.5)
    assert bool(row["official_in_raw_band"])
    press = ReferenceConfig(year=2025, curtailment_gwh=1500.0, share_of_potential=0.5, citation="x")
    annual = annual_comparison(monthly, press).set_index("series")
    assert annual.loc["raw estimate central", "ratio_to_official"] == pytest.approx(0.5)
    assert annual.loc["press figure", "gwh"] == 1500.0


def test_nearly_zero_central_shape_falls_back_to_high() -> None:
    raw = band_over("2025-01-01", 744, 0.0, 0.0, 2.0)
    raw.central.iloc[:3] = 1.0
    calibrated = calibrate_to_monthly(raw, pd.Series({"2025-01": 744.0}))
    assert calibrated.factors.loc["2025-01", "shape"] == "high"
    assert calibrated.calibrated.central.max() == pytest.approx(1.0)
