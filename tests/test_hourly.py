from datetime import date

import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from gcstorage import columns as col
from gcstorage.hourly import deduplicate, local_dates, to_hourly
from gcstorage.visiona import parse_visiona_body
from tests.helpers import REPO_ROOT, visiona_body, visiona_record

SAMPLE = REPO_ROOT / "data" / "sample" / "visiona" / "GCANARIA5M"


def five_minute_frame(start: str, periods: int, value: float) -> pd.DataFrame:
    index = pd.date_range(start, periods=periods, freq="5min", tz="UTC", name=col.TIME_INDEX)
    return pd.DataFrame({name: value for name in col.POWER_COLUMNS}, index=index)


def test_overlapping_sample_days_deduplicate_to_unique_timestamps() -> None:
    days = [date(2024, 6, 1), date(2024, 6, 2)]
    frames = {d: parse_visiona_body((SAMPLE / f"{d}.txt").read_text()) for d in days}
    raw_count = sum(len(f) for f in frames.values())
    merged = deduplicate(frames)
    assert not merged.index.has_duplicates
    assert len(merged) < raw_count
    assert merged.index.is_monotonic_increasing


def test_overlap_keeps_record_from_its_own_local_day() -> None:
    own = five_minute_frame("2024-06-01 23:00", 12, 1.0)
    neighbour = five_minute_frame("2024-06-01 23:00", 12, 9.0)
    merged = deduplicate({date(2024, 6, 2): own, date(2024, 6, 1): neighbour})
    assert (merged[col.DEMAND] == 1.0).all()


def autumn_dst_day() -> pd.DataFrame:
    hours = ["00", "1A", "1B", *[f"{h:02d}" for h in range(2, 24)]]
    records = [
        visiona_record(f"2024-10-27 {h}:{m:02d}", dem=float(i))
        for i, h in enumerate(hours)
        for m in range(0, 60, 5)
    ]
    return parse_visiona_body(visiona_body(records))


def test_autumn_dst_day_yields_25_hourly_values() -> None:
    hourly = to_hourly(autumn_dst_day())
    assert len(hourly) == 25
    assert hourly[col.DEMAND].tolist() == [float(i) for i in range(25)]
    assert set(local_dates(hourly.index)) == {date(2024, 10, 27)}


def test_spring_dst_day_yields_23_hourly_values() -> None:
    hours = ["00", *[f"{h:02d}" for h in range(2, 24)]]
    records = [visiona_record(f"2024-03-31 {h}:{m:02d}") for h in hours for m in range(0, 60, 5)]
    hourly = to_hourly(parse_visiona_body(visiona_body(records)))
    assert len(hourly) == 23


def test_hour_with_too_few_samples_is_nan() -> None:
    frame = five_minute_frame("2024-06-01 00:00", 18, 5.0)
    hourly = to_hourly(frame)
    assert hourly[col.DEMAND].iloc[0] == pytest.approx(5.0)
    assert np.isnan(hourly[col.DEMAND].iloc[1])


@given(st.lists(st.floats(0, 500, allow_nan=False), min_size=12, max_size=12))
def test_hourly_mean_equals_energy_in_mwh(values: list[float]) -> None:
    frame = five_minute_frame("2024-06-01 00:00", 12, 0.0)
    frame[col.WIND] = values
    energy_mwh = sum(v * 5 / 60 for v in values)
    assert to_hourly(frame)[col.WIND].iloc[0] == pytest.approx(energy_mwh)
