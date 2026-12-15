"""Forecasts of the plant's hourly limits built only from hours before the decision time.

REE publishes no day-ahead wind, PV or curtailment forecast for Gran Canaria (its D+1 wind
and PV indicators cover the peninsula), and the issue time of the island demand forecast
(e·sios 1742) is not documented, so the rolling policy uses a naive forecaster on the
limits themselves: a blend of persistence (the same UTC hour over the last 24 hours) and
climatology (the mean of the same UTC hour over the last ``climatology_days`` days).
"""

from dataclasses import dataclass
from typing import Protocol

import pandas as pd

from gcstorage.storage import DispatchLimits


class Forecaster(Protocol):
    """Expected limits for future hours from past limits."""

    def forecast(self, history: DispatchLimits, target: pd.DatetimeIndex) -> DispatchLimits:
        """Return limits on ``target`` using only ``history``."""
        ...


@dataclass(frozen=True)
class PersistenceClimatology:
    """Weighted mean of yesterday's value and the recent mean for each UTC hour of day.

    Attributes
    ----------
    persistence_weight
        Weight of the last 24 hours, in [0, 1]; the rest goes to climatology.
    climatology_days
        Days of history averaged for climatology.
    """

    persistence_weight: float = 0.5
    climatology_days: int = 28

    def __post_init__(self) -> None:
        if not 0 <= self.persistence_weight <= 1:
            raise ValueError("persistence_weight must be in [0, 1]")
        if self.climatology_days < 1:
            raise ValueError("climatology_days must be at least 1")

    def forecast(self, history: DispatchLimits, target: pd.DatetimeIndex) -> DispatchLimits:
        """Return the blended forecast on ``target``; zero where there is no history."""
        return DispatchLimits(
            self._series(history.absorbable_mw, target),
            self._series(history.displaceable_mw, target),
        )

    def _series(self, history: pd.Series, target: pd.DatetimeIndex) -> pd.Series:
        if history.empty:
            return pd.Series(0.0, index=target)
        last = pd.DatetimeIndex(history.index).max()
        climate = self._by_hour(history, last - pd.Timedelta(days=self.climatology_days))
        recent = self._by_hour(history, last - pd.Timedelta(hours=24))
        hours = target.hour
        climatology = climate.reindex(hours).fillna(0.0).to_numpy()
        persistence = recent.reindex(hours).to_numpy()
        persistence = pd.Series(persistence).fillna(pd.Series(climatology)).to_numpy()
        blended = (
            self.persistence_weight * persistence + (1 - self.persistence_weight) * climatology
        )
        return pd.Series(blended, index=target)

    @staticmethod
    def _by_hour(history: pd.Series, after: pd.Timestamp) -> pd.Series:
        window = history[pd.DatetimeIndex(history.index) > after]
        return window.groupby(pd.DatetimeIndex(window.index).hour).mean()


@dataclass(frozen=True)
class OracleForecaster:
    """The realised limits on the target hours: a perfect forecast, for diagnostics only.

    It reads hours after the decision time by design, so it measures how much of the
    rolling plan's shortfall a better forecast would recover; it is never a headline
    policy.

    Attributes
    ----------
    realised
        The limits the plan is executed against.
    """

    realised: DispatchLimits

    def forecast(self, history: DispatchLimits, target: pd.DatetimeIndex) -> DispatchLimits:
        """Return the realised limits on ``target``."""
        return DispatchLimits(
            self.realised.absorbable_mw.reindex(target),
            self.realised.displaceable_mw.reindex(target),
        )


@dataclass(frozen=True)
class SplitForecaster:
    """Absorbable limit from one forecaster, displaceable limit from another.

    Attributes
    ----------
    absorbable, displaceable
        The forecasters each limit is taken from.
    """

    absorbable: Forecaster
    displaceable: Forecaster

    def forecast(self, history: DispatchLimits, target: pd.DatetimeIndex) -> DispatchLimits:
        """Return the combined forecast on ``target``."""
        return DispatchLimits(
            self.absorbable.forecast(history, target).absorbable_mw,
            self.displaceable.forecast(history, target).displaceable_mw,
        )
