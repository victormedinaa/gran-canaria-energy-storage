from datetime import date

import numpy as np
import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.capacity import (
    CapacityPoint,
    CapacitySource,
    ObservedFloorCapacity,
    ObservedPeakCapacity,
    TabulatedCapacity,
)

TABLE = TabulatedCapacity(
    (
        CapacityPoint(date(2024, 12, 31), 295.2, 119.7, "table"),
        CapacityPoint(date(2026, 12, 31), 295.2, 119.7, "carried forward"),
    )
)


def observed_output() -> pd.DataFrame:
    index = pd.date_range("2025-01-01", periods=24 * 40, freq="1h", tz="UTC")
    pv = np.where(np.arange(len(index)) > 24 * 20, 150.0, 100.0)
    return pd.DataFrame({col.WIND: 200.0, col.SOLAR_PV: pv}, index=index)


@pytest.mark.parametrize(
    "source", [TABLE, ObservedPeakCapacity(7, 0.99), ObservedFloorCapacity(TABLE)]
)
def test_capacity_contract(source: CapacitySource) -> None:
    observed = observed_output()
    capacity = source.hourly(observed)
    assert capacity.index.equals(observed.index)
    assert list(capacity.columns) == list(col.VARIABLE_RENEWABLE)
    assert (capacity > 0).all().all()


def test_observed_floor_rises_only_when_output_exceeds_the_table() -> None:
    observed = observed_output()
    capacity = ObservedFloorCapacity(TABLE).hourly(observed)
    assert (capacity[col.WIND] == 295.2).all()
    assert (capacity[col.SOLAR_PV].iloc[: 24 * 20] == 119.7).all()
    assert (capacity[col.SOLAR_PV].iloc[24 * 21 :] == 150.0).all()
    assert (capacity[col.SOLAR_PV] >= observed[col.SOLAR_PV]).all()


def test_observed_floor_uses_no_future_hours() -> None:
    observed = observed_output()
    early = ObservedFloorCapacity(TABLE).hourly(observed.iloc[: 24 * 10])
    full = ObservedFloorCapacity(TABLE).hourly(observed)
    assert early.equals(full.iloc[: 24 * 10])
