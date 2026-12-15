import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.curtailment import CurtailmentBand
from gcstorage.shapes import (
    HighShape,
    HourlyShape,
    NeutralShape,
    ShapeInputs,
    calibrate_shape,
    shape_summary,
)

HOURS = 744


def inputs_with(thermal: list[float], renewable: list[float]) -> ShapeInputs:
    index = pd.date_range("2025-01-01", periods=HOURS, freq="1h", tz="UTC", name=col.TIME_INDEX)
    observed = pd.DataFrame(0.0, index=index, columns=list(col.POWER_COLUMNS))
    observed[col.STEAM_TURBINE] = (thermal * HOURS)[:HOURS]
    observed[col.WIND] = (renewable * HOURS)[:HOURS]
    flat = pd.Series(1.0, index=index)
    raw = CurtailmentBand(flat * 0.0, flat, flat * 2.0)
    return ShapeInputs(raw, pd.Series({"2025-01": 744.0}), observed, pd.Series(100.0, index=index))


def test_neutral_shape_uses_high_renewable_hours_at_the_thermal_floor() -> None:
    inputs = inputs_with([120.0, 120.0, 300.0, 120.0], [50.0, 200.0, 200.0, 210.0])
    weights = NeutralShape(margin_mw=40.0).weights(inputs).weights
    assert weights.iloc[:4].tolist() == [0.0, 1.0, 0.0, 1.0]


def test_neutral_shape_falls_back_to_floor_hours_when_none_is_high_renewable() -> None:
    inputs = inputs_with([120.0, 300.0], [10.0, 10.0])
    inputs.observed.loc[inputs.observed.index[1::2], col.WIND] = 50.0
    weights = NeutralShape(margin_mw=40.0).weights(inputs).weights
    assert weights.iloc[:2].tolist() == [1.0, 0.0]


@pytest.mark.parametrize("shape", [HighShape(), NeutralShape(margin_mw=40.0)])
def test_every_shape_meets_the_official_total_under_the_cap(shape: HourlyShape) -> None:
    inputs = inputs_with([120.0, 300.0], [200.0, 10.0])
    headroom = pd.Series(5.0, index=inputs.raw.central.index)
    result = calibrate_shape(shape, inputs, headroom)
    assert result.calibrated.central.sum() == pytest.approx(744.0)
    assert (result.calibrated.central <= headroom + 1e-9).all()


def test_shape_summary_has_one_row_per_shape_and_month() -> None:
    inputs = inputs_with([120.0, 300.0], [200.0, 10.0])
    headroom = pd.Series(5.0, index=inputs.raw.central.index)
    results = {
        "high": calibrate_shape(HighShape(), inputs, headroom),
        "neutral": calibrate_shape(NeutralShape(40.0), inputs, headroom),
    }
    table = shape_summary(results)
    assert table.index.tolist() == [("high", "2025-01"), ("neutral", "2025-01")]
    assert table.loc[("neutral", "2025-01"), "hours_with_curtailment"] == 372
