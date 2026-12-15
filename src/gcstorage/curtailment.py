"""Hourly renewable curtailment for Gran Canaria, as an estimate with a range.

No public hourly curtailment series exists for the island, so the estimate compares
observed wind and PV output with a weather-driven potential:

1. The thermal floor is a low quantile of hourly thermal output per year and season.
2. An hour is *unconstrained* when thermal output exceeds the floor by a margin: the
   operator could have absorbed more renewable output by backing thermal down, so the
   observed renewable output is taken as uncurtailed.
3. On unconstrained hours of each year, an empirical aggregate wind power curve
   (capacity factor per ERA5 100 m wind-speed bin) and a PV performance ratio
   (capacity factor per kW/m2 of ERA5 shortwave radiation) are fitted.
4. On every other hour, curtailment is potential minus observed output, floored at zero,
   per technology. On unconstrained hours it is zero by construction.

The range is the element-wise envelope over every margin in the criterion and the low and
high fitting quantiles; the central estimate uses the central margin and the median.
Any series that satisfies :class:`CurtailmentSource`, such as an official REE record
loaded with :class:`RecordedCurtailment`, can replace the estimate downstream.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.config import CurtailmentConfig, FloorPeriod
from gcstorage.errors import CoverageError, GcStorageError
from gcstorage.weather import SHORTWAVE, WIND_SPEED

BAND_TOLERANCE_MW: Final = 1e-9
STANDARD_IRRADIANCE_WM2: Final = 1000.0
MONTH_SEASONS: Final = np.array(
    ["DJF", "DJF", "MAM", "MAM", "MAM", "JJA", "JJA", "JJA", "SON", "SON", "SON", "DJF"]
)
MIN_CURVE_BINS: Final = 2


class CalibrationError(GcStorageError):
    """Too few unconstrained hours to fit the potential-output model."""


@dataclass(frozen=True)
class CurtailmentBand:
    """Hourly curtailment in MW (equal to MWh per hour) with its range.

    Raises
    ------
    ValueError
        If the three series do not share an index, are negative, or are not ordered
        ``low <= central <= high``.
    """

    low: pd.Series
    central: pd.Series
    high: pd.Series

    def __post_init__(self) -> None:
        if not (
            self.low.index.equals(self.central.index) and self.low.index.equals(self.high.index)
        ):
            raise ValueError("low, central and high must share one index")
        if (self.low < -BAND_TOLERANCE_MW).any():
            raise ValueError("curtailment cannot be negative")
        if (self.low > self.central + BAND_TOLERANCE_MW).any() or (
            self.central > self.high + BAND_TOLERANCE_MW
        ).any():
            raise ValueError("band must satisfy low <= central <= high")

    def to_frame(self) -> pd.DataFrame:
        """Return the band as a frame with columns ``low``, ``central``, ``high``."""
        return pd.DataFrame({"low": self.low, "central": self.central, "high": self.high})

    def select(self, index: pd.DatetimeIndex) -> "CurtailmentBand":
        """Return the band on ``index``.

        Raises
        ------
        CoverageError
            If any hour of ``index`` is not covered.
        """
        frame = self.to_frame().reindex(index)
        if frame.isna().to_numpy().any():
            raise CoverageError("curtailment series does not cover the requested hours")
        return CurtailmentBand(frame["low"], frame["central"], frame["high"])


class CurtailmentSource(Protocol):
    """Hourly curtailment with bounds, whatever its origin."""

    def band(self, index: pd.DatetimeIndex) -> CurtailmentBand:
        """Return curtailment in MW on ``index``.

        Raises
        ------
        CoverageError
            If the source does not cover ``index``.
        """
        ...


@dataclass(frozen=True)
class RecordedCurtailment:
    """A recorded hourly series, such as an official REE record; its range is a point."""

    series: pd.Series

    @classmethod
    def from_csv(cls, path: Path, column: str = "curtailment_mw") -> "RecordedCurtailment":
        """Read a CSV with a ``time_utc`` column and a curtailment column in MW."""
        frame = pd.read_csv(path, parse_dates=[col.TIME_INDEX]).set_index(col.TIME_INDEX)
        return cls(frame[column].astype("float64"))

    def band(self, index: pd.DatetimeIndex) -> CurtailmentBand:
        """Return the recorded values as a zero-width band on ``index``."""
        values = self.series.clip(lower=0.0)
        return CurtailmentBand(values, values, values).select(index)


@dataclass(frozen=True)
class EstimatedCurtailment:
    """The weather-driven estimate together with its per-year fit diagnostics."""

    estimate: CurtailmentBand
    diagnostics: pd.DataFrame

    def band(self, index: pd.DatetimeIndex) -> CurtailmentBand:
        """Return the estimate on ``index``."""
        return self.estimate.select(index)


@dataclass(frozen=True)
class EstimationInputs:
    """Hourly inputs on one shared UTC index.

    Attributes
    ----------
    observed
        Observed power in MW with the columns of :mod:`gcstorage.columns`.
    weather
        ``wind_speed_100m`` in m/s and ``shortwave_radiation`` in W/m2.
    capacity
        ``wind`` and ``solar_pv`` capacity in MW.
    """

    observed: pd.DataFrame
    weather: pd.DataFrame
    capacity: pd.DataFrame

    @classmethod
    def aligned(
        cls, observed: pd.DataFrame, weather: pd.DataFrame, capacity: pd.DataFrame
    ) -> "EstimationInputs":
        """Keep only hours where every input is present."""
        joined = observed.join(weather, how="inner").join(
            capacity.add_prefix("capacity_"), how="inner"
        )
        joined = joined.dropna()
        return cls(
            joined[list(col.POWER_COLUMNS)],
            joined[[WIND_SPEED, SHORTWAVE]],
            joined[[f"capacity_{name}" for name in col.VARIABLE_RENEWABLE]].rename(
                columns=lambda name: name.removeprefix("capacity_")
            ),
        )

    @property
    def thermal(self) -> pd.Series:
        """Total thermal output in MW."""
        return self.observed[list(col.THERMAL)].sum(axis=1)


@dataclass(frozen=True)
class PowerCurve:
    """Piecewise-linear capacity factor against wind speed, non-decreasing."""

    speeds: tuple[float, ...]
    factors: tuple[float, ...]

    def __call__(self, speed: pd.Series) -> pd.Series:
        """Return the capacity factor at ``speed`` (m/s), flat beyond the fitted range."""
        return pd.Series(np.interp(speed, self.speeds, self.factors), index=speed.index)


def seasons(index: pd.DatetimeIndex) -> np.ndarray:
    """Return the meteorological season (DJF, MAM, JJA, SON) of each timestamp.

    Seasons are grouped within a calendar year, so January, February and December of one
    year form that year's DJF group.
    """
    labels: np.ndarray = MONTH_SEASONS[index.month.to_numpy() - 1]
    return labels


def thermal_floor(thermal: pd.Series, quantile: float, period: FloorPeriod = "season") -> pd.Series:
    """Return, for each hour, the ``quantile`` of thermal output in its year and ``period``.

    ``period`` is ``season`` (meteorological season within the year) or ``month``
    (Atlantic/Canary calendar month).
    """
    index = pd.DatetimeIndex(thermal.index)
    if period == "month":
        keys = [index.tz_convert(col.LOCAL_TZ).strftime("%Y-%m").to_numpy()]
    else:
        keys = [index.year.to_numpy(), seasons(index)]
    return thermal.groupby(keys).transform(lambda group: group.quantile(quantile))


def unconstrained_hours(thermal: pd.Series, floor: pd.Series, margin_mw: float) -> pd.Series:
    """Return True where thermal output exceeds the floor by at least ``margin_mw``."""
    return thermal >= floor + margin_mw


def fit_power_curve(
    speed: pd.Series, factor: pd.Series, quantile: float, settings: CurtailmentConfig
) -> PowerCurve:
    """Fit the ``quantile`` of capacity factor per wind-speed bin, made non-decreasing.

    Raises
    ------
    CalibrationError
        If fewer than two bins hold ``min_bin_hours`` samples.
    """
    width = settings.wind_bin_width_ms
    bins = np.floor(speed.to_numpy() / width)
    grouped = factor.groupby(bins)
    counts = grouped.size()
    kept = counts[counts >= settings.min_bin_hours].index
    if len(kept) < MIN_CURVE_BINS:
        raise CalibrationError(f"only {len(kept)} populated wind-speed bins")
    values = grouped.quantile(quantile).loc[kept].clip(lower=0.0)
    monotone = np.maximum.accumulate(values.to_numpy())
    centres = (kept.to_numpy(dtype="float64") + 0.5) * width
    return PowerCurve(tuple(centres.tolist()), tuple(monotone.tolist()))


def fit_pv_ratio(
    irradiance: pd.Series, factor: pd.Series, quantile: float, settings: CurtailmentConfig
) -> float:
    """Fit the ``quantile`` of PV capacity factor per kW/m2 on sunlit hours.

    Raises
    ------
    CalibrationError
        If no hour has irradiance of at least ``min_ghi_wm2``.
    """
    sunlit = irradiance >= settings.min_ghi_wm2
    if not sunlit.any():
        raise CalibrationError("no sunlit unconstrained hours")
    ratio = factor[sunlit] / (irradiance[sunlit] / STANDARD_IRRADIANCE_WM2)
    return float(ratio.quantile(quantile))


@dataclass(frozen=True)
class Potential:
    """Potential wind and PV output in MW."""

    wind: pd.Series
    solar_pv: pd.Series


def potential_output(
    inputs: EstimationInputs, fit_mask: pd.Series, quantile: float, settings: CurtailmentConfig
) -> Potential:
    """Fit on ``fit_mask`` hours of each year and return potential output on every hour."""
    winds, pvs = [], []
    for year_inputs, year_mask in _by_year(inputs, fit_mask):
        wind_factor = year_inputs.observed[col.WIND] / year_inputs.capacity[col.WIND]
        pv_factor = year_inputs.observed[col.SOLAR_PV] / year_inputs.capacity[col.SOLAR_PV]
        weather = year_inputs.weather
        curve = fit_power_curve(
            weather[WIND_SPEED][year_mask], wind_factor[year_mask], quantile, settings
        )
        ratio = fit_pv_ratio(
            weather[SHORTWAVE][year_mask], pv_factor[year_mask], quantile, settings
        )
        winds.append(year_inputs.capacity[col.WIND] * curve(weather[WIND_SPEED]))
        pvs.append(
            year_inputs.capacity[col.SOLAR_PV]
            * ratio
            * weather[SHORTWAVE].clip(lower=0.0)
            / STANDARD_IRRADIANCE_WM2
        )
    return Potential(pd.concat(winds).sort_index(), pd.concat(pvs).sort_index())


def curtailment_from_potential(
    inputs: EstimationInputs, potential: Potential, unconstrained: pd.Series
) -> pd.Series:
    """Return per-technology ``max(0, potential - observed)`` summed, zero when unconstrained."""
    wind_gap = (potential.wind - inputs.observed[col.WIND]).clip(lower=0.0)
    pv_gap = (potential.solar_pv - inputs.observed[col.SOLAR_PV]).clip(lower=0.0)
    return (wind_gap + pv_gap).where(~unconstrained, 0.0)


def estimate_curtailment(
    inputs: EstimationInputs, settings: CurtailmentConfig
) -> EstimatedCurtailment:
    """Estimate hourly curtailment with its range and per-year diagnostics.

    Raises
    ------
    CalibrationError
        If any year lacks enough unconstrained hours for some variant.
    """
    floor = thermal_floor(inputs.thermal, settings.floor_quantile, settings.floor_period)
    low_q, central_q, high_q = settings.curve_quantiles
    variants: list[pd.Series] = []
    central: pd.Series | None = None
    for margin in settings.margins_mw:
        mask = unconstrained_hours(inputs.thermal, floor, margin)
        for quantile in (low_q, central_q, high_q):
            series = curtailment_from_potential(
                inputs, potential_output(inputs, mask, quantile, settings), mask
            )
            variants.append(series)
            if margin == settings.central_margin_mw and quantile == central_q:
                central = series
    if central is None:
        raise CalibrationError("central variant missing")
    stacked = pd.concat(variants, axis=1)
    band = CurtailmentBand(stacked.min(axis=1), central, stacked.max(axis=1))
    central_mask = unconstrained_hours(inputs.thermal, floor, settings.central_margin_mw)
    return EstimatedCurtailment(band, holdout_diagnostics(inputs, central_mask, settings))


def holdout_diagnostics(
    inputs: EstimationInputs, unconstrained: pd.Series, settings: CurtailmentConfig
) -> pd.DataFrame:
    """Fit on unconstrained hours of alternate days, score on the days in between.

    Days are numbered in order of appearance, so the split stays balanced when only
    every n-th day is present.

    Returns
    -------
    pandas.DataFrame
        One row per year: ``hours``, ``unconstrained_hours``, ``wind_nrmse`` and
        ``pv_nrmse`` (RMSE over mean capacity), ``wind_bias_mw`` and ``pv_bias_mw``
        (mean potential minus observed), and ``false_positive_mw``: the mean estimated
        curtailment on held-out hours that are, by the criterion, not curtailed.
    """
    index = pd.DatetimeIndex(inputs.observed.index)
    even_day = alternate_days(index)
    central_q = settings.curve_quantiles[1]
    potential = potential_output(inputs, unconstrained & even_day, central_q, settings)
    held_out = unconstrained & ~even_day
    rows = []
    for year in sorted(set(index.year)):
        in_year = pd.Series(index.year == year, index=index)
        rows.append(_score(inputs, potential, held_out & in_year, in_year) | {"year": year})
    return pd.DataFrame(rows).set_index("year")


def alternate_days(index: pd.DatetimeIndex) -> pd.Series:
    """Return True for hours on the 1st, 3rd, 5th, ... distinct UTC date in ``index``."""
    dates = pd.Series(index.normalize(), index=index)
    rank = dates.rank(method="dense").astype(int)
    return rank % 2 == 1


def _score(
    inputs: EstimationInputs, potential: Potential, held_out: pd.Series, in_year: pd.Series
) -> dict[str, float]:
    observed = inputs.observed[held_out]
    capacity = inputs.capacity[held_out]
    wind_error = potential.wind[held_out] - observed[col.WIND]
    pv_error = potential.solar_pv[held_out] - observed[col.SOLAR_PV]
    false_positive = wind_error.clip(lower=0.0) + pv_error.clip(lower=0.0)
    return {
        "hours": float(in_year.sum()),
        "unconstrained_hours": float(held_out.sum() * 2),
        "wind_nrmse": _nrmse(wind_error, capacity[col.WIND]),
        "pv_nrmse": _nrmse(pv_error, capacity[col.SOLAR_PV]),
        "wind_bias_mw": float(wind_error.mean()),
        "pv_bias_mw": float(pv_error.mean()),
        "false_positive_mw": float(false_positive.mean()),
    }


def _nrmse(error: pd.Series, capacity: pd.Series) -> float:
    return float(np.sqrt((error**2).mean()) / capacity.mean())


def _by_year(
    inputs: EstimationInputs, mask: pd.Series
) -> Iterator[tuple[EstimationInputs, pd.Series]]:
    years = pd.DatetimeIndex(inputs.observed.index).year
    for year in sorted(set(years)):
        selected = years == year
        yield (
            EstimationInputs(
                inputs.observed[selected], inputs.weather[selected], inputs.capacity[selected]
            ),
            mask[selected],
        )
