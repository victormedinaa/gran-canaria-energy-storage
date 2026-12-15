import numpy as np
import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.crosscheck import compare_sources


def wavy_frame(start: str, periods: int) -> pd.DataFrame:
    index = pd.date_range(start, periods=periods, freq="5min", tz="UTC", name=col.TIME_INDEX)
    phase = np.arange(periods) / 288 * 2 * np.pi
    return pd.DataFrame(
        {name: 100.0 + 50.0 * np.sin(phase + k) for k, name in enumerate(col.POWER_COLUMNS)},
        index=index,
    )


def test_identical_sources_agree_with_zero_lag() -> None:
    frame = wavy_frame("2025-01-01", 288 * 2)
    table = compare_sources(frame, frame)
    assert table["energy_ratio"].tolist() == pytest.approx([1.0] * len(col.POWER_COLUMNS))
    assert (table["best_lag_steps"] == 0.0).all()
    assert (table["mean_abs_diff_mw"] == 0.0).all()


def test_one_hour_clock_error_is_detected() -> None:
    frame = wavy_frame("2025-01-01", 288 * 2)
    early = frame.set_axis(frame.index - pd.Timedelta(hours=1))
    table = compare_sources(frame, early)
    assert (table["best_lag_steps"] == 12.0).all()
