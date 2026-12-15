"""Installed wind and PV capacity over time, used to normalise output to capacity factors.

Three variants exist because a sourced, island-level table is available only for some
years: :class:`TabulatedCapacity` interpolates dated values from a cited table,
:class:`ObservedPeakCapacity` uses a rolling high quantile of observed output as an
effective capacity, and :class:`ObservedFloorCapacity` raises another source to the
highest output observed so far, for a table carried past its last official year. Within
one fitting period the scale cancels between fit and potential, so the choice only matters
for capacity growth inside that period and for the headroom that caps calibration.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.errors import CoverageError

MIN_CAPACITY_MW = 1.0


class CapacitySource(Protocol):
    """Hourly capacity in MW for wind and PV."""

    def hourly(self, observed: pd.DataFrame) -> pd.DataFrame:
        """Return columns ``wind`` and ``solar_pv`` in MW on ``observed.index``.

        Raises
        ------
        CoverageError
            If the source has no value for part of the index.
        """
        ...


@dataclass(frozen=True)
class CapacityPoint:
    """Installed capacity at a date, with the citation it came from."""

    on: date
    wind_mw: float
    solar_pv_mw: float
    source: str


@dataclass(frozen=True)
class TabulatedCapacity:
    """Linear interpolation in time between sourced capacity points."""

    points: Sequence[CapacityPoint]

    def hourly(self, observed: pd.DataFrame) -> pd.DataFrame:
        """Interpolate the table onto ``observed.index``."""
        index = pd.DatetimeIndex(observed.index)
        known = pd.DatetimeIndex([pd.Timestamp(p.on, tz="UTC") for p in self.points])
        if index.min() < known.min() or index.max() > known.max():
            raise CoverageError(
                f"capacity table covers {known.min():%Y-%m-%d} to {known.max():%Y-%m-%d}, "
                f"data spans {index.min():%Y-%m-%d} to {index.max():%Y-%m-%d}"
            )
        x_known = known.asi8.astype("float64")
        x = index.asi8.astype("float64")
        return pd.DataFrame(
            {
                col.WIND: np.interp(x, x_known, [p.wind_mw for p in self.points]),
                col.SOLAR_PV: np.interp(x, x_known, [p.solar_pv_mw for p in self.points]),
            },
            index=index,
        )


@dataclass(frozen=True)
class ObservedPeakCapacity:
    """Rolling high quantile of observed output, centred, as an effective capacity.

    Attributes
    ----------
    window_days
        Width of the centred rolling window in days.
    quantile
        Quantile of hourly output inside the window, in (0, 1].
    """

    window_days: int = 90
    quantile: float = 0.995

    def hourly(self, observed: pd.DataFrame) -> pd.DataFrame:
        """Return the centred rolling quantile of ``wind`` and ``solar_pv``."""
        window = pd.Timedelta(days=self.window_days)
        result = {
            name: observed[name]
            .rolling(window, center=True, min_periods=1)
            .quantile(self.quantile)
            .clip(lower=MIN_CAPACITY_MW)
            for name in col.VARIABLE_RENEWABLE
        }
        return pd.DataFrame(result, index=observed.index)


@dataclass(frozen=True)
class ObservedFloorCapacity:
    """Capacity from ``base``, never below the highest output observed up to that hour.

    Output above installed capacity is impossible, so an observed maximum above a carried
    forward table value shows that capacity was added after the table's date. The floor
    uses only hours up to the current one.
    """

    base: CapacitySource

    def hourly(self, observed: pd.DataFrame) -> pd.DataFrame:
        """Return ``base`` capacity raised to the running maximum of observed output."""
        capacity = self.base.hourly(observed)
        for name in col.VARIABLE_RENEWABLE:
            running_max = observed[name].cummax().reindex(capacity.index)
            capacity[name] = np.fmax(capacity[name].to_numpy(), running_max.to_numpy())
        return capacity
