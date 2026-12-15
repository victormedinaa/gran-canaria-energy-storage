"""Per-hour system conditions that any later dispatch or load-shifting policy consumes.

A policy needs, for each hour, how much renewable energy was curtailed (with its range),
how much thermal generation ran, and how low thermal could go. Bundling the three keeps
policies independent of where curtailment came from: the ERA5 estimate and a recorded
official series reach them through the same :class:`CurtailmentSource`.
"""

from dataclasses import dataclass

import pandas as pd

from gcstorage import columns as col
from gcstorage.config import FloorPeriod
from gcstorage.curtailment import CurtailmentBand, CurtailmentSource, thermal_floor


@dataclass(frozen=True)
class HourlyConditions:
    """Hourly inputs on one shared UTC index, all in MW (MWh per hour).

    Attributes
    ----------
    curtailment
        Curtailed wind and PV with low, central and high bounds.
    demand
        System demand seen by REE.
    thermal
        Observed thermal output.
    thermal_floor
        Estimated minimum thermal output for the hour's year and season.

    Raises
    ------
    ValueError
        If the series do not share the curtailment index.
    """

    curtailment: CurtailmentBand
    demand: pd.Series
    thermal: pd.Series
    thermal_floor: pd.Series

    def __post_init__(self) -> None:
        index = self.curtailment.central.index
        for series in (self.demand, self.thermal, self.thermal_floor):
            if not series.index.equals(index):
                raise ValueError("all series must share the curtailment index")

    def to_frame(self) -> pd.DataFrame:
        """Return one column per series, curtailment bounds prefixed ``curtailment_``."""
        frame = self.curtailment.to_frame().add_prefix("curtailment_")
        frame[col.DEMAND] = self.demand
        frame["thermal"] = self.thermal
        frame["thermal_floor"] = self.thermal_floor
        return frame


def hourly_conditions(
    observed: pd.DataFrame,
    source: CurtailmentSource,
    floor_quantile: float,
    floor_period: FloorPeriod = "season",
) -> HourlyConditions:
    """Assemble conditions on ``observed.index`` from observations and a curtailment source.

    Raises
    ------
    CoverageError
        If ``source`` does not cover every observed hour.
    """
    index = pd.DatetimeIndex(observed.index)
    thermal = observed[list(col.THERMAL)].sum(axis=1)
    return HourlyConditions(
        curtailment=source.band(index),
        demand=observed[col.DEMAND],
        thermal=thermal,
        thermal_floor=thermal_floor(thermal, floor_quantile, floor_period),
    )
