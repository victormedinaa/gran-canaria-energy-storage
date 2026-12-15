"""Desalination fleets as shiftable loads: baseline load, power limit and product-water tank.

Every quantity is electrical: a fleet producing ``V`` m3 a day at ``e`` kWh/m3 draws a
mean ``V e / 24 000`` MW, and a tank holding ``h`` hours of mean production holds ``h``
times that many MWh of shiftable energy. Specific energy is taken as constant across load
levels, so conserving electrical energy over a day conserves the day's water volume.

Two sources satisfy :class:`DesalinationFleet`. :class:`SweptFleet` builds the schedule
from a daily volume and swept assumptions (spare capacity, tank hours, specific energy,
baseline profile); :class:`RecordedFleet` carries hourly metered load and limits, which
is the form in which the Consejo Insular de Aguas could supply its plants' data. Policies
and reports read only :class:`FleetSchedule`.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

import numpy as np
import pandas as pd

from gcstorage import columns as col

KWH_PER_MWH: Final = 1000.0
HOURS_PER_DAY: Final = 24
LOCAL_ZONE: Final = "Atlantic/Canary"
WEEKDAY_PEAK_HOURS: Final = frozenset({10, 11, 12, 13, 14, 18, 19, 20, 21})
LAST_WEEKDAY: Final = 4
SCHEDULE_TOLERANCE_MW: Final = 1e-9


class BaselineProfile(StrEnum):
    """Hourly shape of the load before rescheduling."""

    FLAT = "flat"
    TARIFF = "tariff"


@dataclass(frozen=True)
class FleetSchedule:
    """Hourly limits of a shiftable desalination load on one UTC index.

    Attributes
    ----------
    baseline_mw
        Load before rescheduling, MW.
    max_mw
        Highest load the running fleet can draw, MW.
    tank_mwh
        Product-water storage, in MWh of production.
    tank_start_mwh
        Tank level at 00:00 UTC every day, MWh; each day returns to it because the day's
        water volume is fixed.

    Raises
    ------
    ValueError
        If the series do not share an index, the baseline leaves ``[0, max_mw]`` or the
        start level leaves ``[0, tank_mwh]``.
    """

    baseline_mw: pd.Series
    max_mw: pd.Series
    tank_mwh: float
    tank_start_mwh: float

    def __post_init__(self) -> None:
        if not self.baseline_mw.index.equals(self.max_mw.index):
            raise ValueError("baseline and maximum load must share an index")
        tol = SCHEDULE_TOLERANCE_MW
        if (self.baseline_mw < -tol).any() or (self.baseline_mw > self.max_mw + tol).any():
            raise ValueError("baseline load must lie in [0, max_mw]")
        if not 0 <= self.tank_start_mwh <= self.tank_mwh:
            raise ValueError("tank start level must lie in [0, tank_mwh]")

    @property
    def index(self) -> pd.DatetimeIndex:
        """The hourly UTC index."""
        return pd.DatetimeIndex(self.baseline_mw.index)

    def reindex(self, index: pd.DatetimeIndex) -> "FleetSchedule":
        """Return the schedule on ``index``, which must be a subset of the current one."""
        return FleetSchedule(
            self.baseline_mw.reindex(index),
            self.max_mw.reindex(index),
            self.tank_mwh,
            self.tank_start_mwh,
        )


class DesalinationFleet(Protocol):
    """Anything that can state a fleet's hourly limits on a given index."""

    def schedule(self, index: pd.DatetimeIndex) -> FleetSchedule:
        """Return the fleet's limits on ``index``."""
        ...


@dataclass(frozen=True)
class FleetSpec:
    """Swept description of a fleet.

    Attributes
    ----------
    daily_volume_m3
        Water produced per day, m3.
    specific_energy_kwh_m3
        Electricity per m3 produced.
    spare_fraction
        Share of the fleet's power limit not used on average, in [0, 1): the limit is the
        mean load over ``1 - spare_fraction``.
    tank_hours
        Product-water storage in hours of mean production.
    baseline
        Load profile before rescheduling.
    tariff_peak_ratio
        For the tariff baseline, load in weekday peak hours over load in the other hours.
    tank_start_fraction
        Tank level at 00:00 UTC as a fraction of the tank.
    """

    daily_volume_m3: float
    specific_energy_kwh_m3: float
    spare_fraction: float
    tank_hours: float
    baseline: BaselineProfile = BaselineProfile.FLAT
    tariff_peak_ratio: float = 0.5
    tank_start_fraction: float = 0.5

    def __post_init__(self) -> None:
        if self.daily_volume_m3 <= 0 or self.specific_energy_kwh_m3 <= 0:
            raise ValueError("daily volume and specific energy must be positive")
        if not 0 <= self.spare_fraction < 1:
            raise ValueError("spare_fraction must lie in [0, 1)")
        if self.tank_hours < 0:
            raise ValueError("tank_hours must be non-negative")
        if not 0 < self.tariff_peak_ratio <= 1:
            raise ValueError("tariff_peak_ratio must lie in (0, 1]")
        if not 0 <= self.tank_start_fraction <= 1:
            raise ValueError("tank_start_fraction must lie in [0, 1]")

    @property
    def mean_mw(self) -> float:
        """Mean electrical load, MW."""
        return self.daily_volume_m3 * self.specific_energy_kwh_m3 / HOURS_PER_DAY / KWH_PER_MWH

    @property
    def max_mw(self) -> float:
        """Power limit of the fleet, MW."""
        return self.mean_mw / (1 - self.spare_fraction)


@dataclass(frozen=True)
class SweptFleet:
    """A fleet built from a :class:`FleetSpec`."""

    spec: FleetSpec

    def schedule(self, index: pd.DatetimeIndex) -> FleetSchedule:
        """Return the baseline, limit and tank of the fleet on ``index``."""
        spec = self.spec
        limit = pd.Series(spec.max_mw, index=index)
        tank = spec.tank_hours * spec.mean_mw
        return FleetSchedule(
            baseline_load(index, spec), limit, tank, spec.tank_start_fraction * tank
        )


def tariff_peak_hours(index: pd.DatetimeIndex) -> np.ndarray:
    """Return whether each UTC hour falls in the Canary weekday peak periods.

    BOE-A-2020-1066 art. 7 (consolidated 05-02-2025) gives the Canary six-period calendar:
    on weekdays the dearest period of every season runs 10:00 to 15:00 and 18:00 to 22:00
    local time, and Saturdays and Sundays are period 6 all day. National holidays are not
    modelled.
    """
    local = index.tz_convert(LOCAL_ZONE)
    weekday = np.asarray(local.day_of_week) <= LAST_WEEKDAY
    peak = np.isin(np.asarray(local.hour), list(WEEKDAY_PEAK_HOURS))
    return np.asarray(weekday & peak)


def baseline_load(index: pd.DatetimeIndex, spec: FleetSpec) -> pd.Series:
    """Return the baseline load in MW: each UTC day draws ``mean_mw`` per hour present.

    The flat baseline is ``mean_mw`` every hour. The tariff baseline runs weekday peak
    hours at ``tariff_peak_ratio`` times the other hours and raises the other hours to
    keep the day's volume; where that would exceed ``max_mw`` the other hours sit at the
    limit and the peak hours carry the rest.
    """
    if spec.baseline == BaselineProfile.FLAT:
        return pd.Series(spec.mean_mw, index=index)
    peak = tariff_peak_hours(index)
    weights = np.where(peak, spec.tariff_peak_ratio, 1.0)
    days = utc_days(index)
    frame = pd.DataFrame({"weight": weights, "peak": peak.astype(float), "day": days})
    grouped = frame.groupby("day")
    hours = grouped["weight"].transform("size").to_numpy()
    peak_hours = grouped["peak"].transform("sum").to_numpy()
    volume = hours * spec.mean_mw
    level = volume / grouped["weight"].transform("sum").to_numpy()
    off_peak = np.minimum(level, spec.max_mw)
    peak_load = np.divide(
        volume - (hours - peak_hours) * off_peak,
        peak_hours,
        out=np.full(len(index), spec.mean_mw),
        where=peak_hours > 0,
    )
    return pd.Series(np.where(peak, peak_load, off_peak), index=index)


def utc_days(index: pd.DatetimeIndex) -> np.ndarray:
    """Return the UTC day of each hour as ``datetime64[D]``: the unit of volume balance."""
    return np.asarray(index.tz_convert("UTC").tz_localize(None).values.astype("datetime64[D]"))


@dataclass(frozen=True)
class RecordedFleet:
    """Metered hourly baseline and limit, for example from the Consejo Insular de Aguas.

    Attributes
    ----------
    baseline_mw, max_mw
        Hourly series on a UTC index that covers every hour asked for.
    tank_mwh, tank_start_mwh
        Product-water storage and its level at 00:00 UTC, MWh of production.
    """

    baseline_mw: pd.Series
    max_mw: pd.Series
    tank_mwh: float
    tank_start_mwh: float

    def schedule(self, index: pd.DatetimeIndex) -> FleetSchedule:
        """Return the recorded values on ``index``.

        Raises
        ------
        ValueError
            If any hour of ``index`` is missing from the record.
        """
        missing = index.difference(pd.DatetimeIndex(self.baseline_mw.index))
        if len(missing):
            raise ValueError(f"recorded fleet lacks {len(missing)} hours, first {missing[0]}")
        return FleetSchedule(
            self.baseline_mw.reindex(index),
            self.max_mw.reindex(index),
            self.tank_mwh,
            self.tank_start_mwh,
        )


def read_recorded_fleet(path: Path, tank_mwh: float, tank_start_mwh: float) -> RecordedFleet:
    """Read a CSV with columns ``time_utc``, ``baseline_mw`` and ``max_mw``.

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist.
    KeyError
        If a column is missing.
    """
    frame = pd.read_csv(path, index_col=col.TIME_INDEX, parse_dates=True)
    frame.index = pd.DatetimeIndex(frame.index, name=col.TIME_INDEX)
    return RecordedFleet(frame["baseline_mw"], frame["max_mw"], tank_mwh, tank_start_mwh)
