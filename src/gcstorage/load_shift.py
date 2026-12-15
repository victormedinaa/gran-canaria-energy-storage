"""Rescheduling a desalination fleet within each UTC day, behind the shared ``Policy``.

A schedule is the hourly change ``delta`` of the fleet's load from its baseline, in MW.
Within each UTC day ``sum(delta) = 0`` (the day's water volume is fixed),
``0 <= baseline + delta <= max_mw`` (power limits) and the product-water tank, which
starts each day at ``tank_start_mwh``, stays within ``[0, tank_mwh]``. Shifting load is
lossless: unlike pumped storage, a MWh moved into a curtailed hour is a MWh not drawn
later.

The policies differ only in what they know.

- :class:`GreedyShift` raises load on realised curtailment and lowers it again in later
  hours with thermal output above its floor, never before it has raised it.
- :class:`RollingShift` plans each day at 00:00 UTC with a linear programme on a forecast
  of the day's limits built only from earlier hours, then executes: it raises load on all
  realised curtailment like greedy and lowers load where the plan does, including ahead
  of forecast curtailment, clipped to realised room.
- :class:`PerfectForesightShift` solves the same programme on realised limits.

Execution (:func:`execute_shift`) clips every hour to the power, tank and end-of-day
limits; when the day cannot close otherwise it forces load back, which may add thermal
output or curtail renewables (see :mod:`gcstorage.load_shift_metrics`).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog

from gcstorage.fleet import FleetSchedule, utc_days
from gcstorage.forecast import Forecaster
from gcstorage.policies import Policy, SolverError
from gcstorage.storage import DispatchLimits

SHIFT_PENALTY: Final = 1e-6
SHIFT_TOLERANCE_MW: Final = 1e-6
DAILY_VOLUME_TOLERANCE_MWH: Final = 1e-5

Intent = Callable[[int, float], float]


class InfeasibleShiftError(ValueError):
    """A load shift breaks a power, tank or daily-volume limit."""


@dataclass(frozen=True)
class LoadShift:
    """Executed change of load and the tank level it leaves.

    Attributes
    ----------
    delta_mw
        Load minus baseline load in each hour, MW.
    tank_level_mwh
        Tank level at the end of each hour, MWh of production.
    """

    delta_mw: pd.Series
    tank_level_mwh: pd.Series


ShiftPolicy = Policy[FleetSchedule, LoadShift]


@dataclass(frozen=True)
class DayBlocks:
    """Positions of the hours of each UTC day in an hourly index."""

    starts: np.ndarray
    ends: np.ndarray

    @classmethod
    def of(cls, index: pd.DatetimeIndex) -> "DayBlocks":
        """Return the day blocks of ``index``, which must be sorted."""
        days = utc_days(index)
        change = np.flatnonzero(days[1:] != days[:-1]) + 1
        starts = np.concatenate([[0], change]).astype(int)
        ends = np.concatenate([change, [len(days)]]).astype(int)
        return cls(starts, ends)

    def last_hours(self) -> np.ndarray:
        """Return the position of each day's last hour."""
        return self.ends - 1


@dataclass(frozen=True)
class GreedyShift:
    """Raise load on curtailment; lower it on thermal room once there is water to repay."""

    def dispatch(self, limits: DispatchLimits, fleet: FleetSchedule) -> LoadShift:
        """Return the greedy schedule."""
        absorbable = limits.absorbable_mw.to_numpy()
        room = limits.displaceable_mw.to_numpy()

        def intent(hour: int, stock: float) -> float:
            if absorbable[hour] > 0:
                return float(absorbable[hour])
            return -min(float(room[hour]), max(stock, 0.0))

        return execute_shift(intent, limits, fleet)


@dataclass(frozen=True)
class PerfectForesightShift:
    """The daily linear programme on realised limits."""

    def dispatch(self, limits: DispatchLimits, fleet: FleetSchedule) -> LoadShift:
        """Return the optimal schedule."""
        plan = plan_days(limits, fleet, DayBlocks.of(limits.index))

        def intent(hour: int, _: float) -> float:
            return float(plan[hour])

        return execute_shift(intent, limits, fleet)


@dataclass(frozen=True)
class RollingShift:
    """Daily plan on a forecast made at 00:00 UTC, executed on realised limits.

    Attributes
    ----------
    forecaster
        Builds each day's expected limits from hours before that day.
    """

    forecaster: Forecaster
    _forecasts: dict[int, tuple[DispatchLimits, DispatchLimits]] = field(
        default_factory=dict, compare=False, repr=False
    )

    def dispatch(self, limits: DispatchLimits, fleet: FleetSchedule) -> LoadShift:
        """Return the executed schedule."""
        expected = self.daily_forecast(limits)
        blocks = DayBlocks.of(limits.index)
        plan = np.concatenate(
            [
                plan_days(expected, fleet, DayBlocks(np.array([0]), np.array([end - start])), start)
                for start, end in zip(blocks.starts, blocks.ends, strict=True)
            ]
        )
        absorbable = limits.absorbable_mw.to_numpy()
        room = limits.displaceable_mw.to_numpy()

        def intent(hour: int, stock: float) -> float:
            if absorbable[hour] > 0:
                return float(absorbable[hour])
            return -min(float(room[hour]), max(-float(plan[hour]), stock, 0.0))

        return execute_shift(intent, limits, fleet)

    def daily_forecast(self, limits: DispatchLimits) -> DispatchLimits:
        """Return each day's forecast made at its 00:00 UTC, stacked on ``limits.index``.

        The result is kept per ``limits`` object, so fleets swept over the same limits
        share one forecast.
        """
        cached = self._forecasts.get(id(limits))
        if cached is not None and cached[0] is limits:
            return cached[1]
        index = limits.index
        pieces = [
            self.forecaster.forecast(limits.before(day), index[(index >= day) & (index < end)])
            for day, end in _day_bounds(index)
        ]
        expected = DispatchLimits(
            pd.concat([piece.absorbable_mw for piece in pieces]).reindex(index).fillna(0.0),
            pd.concat([piece.displaceable_mw for piece in pieces]).reindex(index).fillna(0.0),
        )
        self._forecasts[id(limits)] = (limits, expected)
        return expected


def _day_bounds(index: pd.DatetimeIndex) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    days = index.normalize().unique()
    return [(day, day + pd.Timedelta(days=1)) for day in days]


def plan_days(
    limits: DispatchLimits, fleet: FleetSchedule, blocks: DayBlocks, offset: int = 0
) -> np.ndarray:
    """Maximise curtailed energy absorbed over whole days, with HiGHS.

    Variables per hour: load raised ``r_t``, load lowered ``l_t`` and tank deviation
    ``x_t`` from the start level, with ``x_t = x_{t-1} + r_t - l_t`` inside each day,
    ``x = 0`` at each day's last hour, ``-start <= x_t <= tank - start``,
    ``0 <= r_t <= min(curtailment_t, max_t - baseline_t)`` and
    ``0 <= l_t <= min(room_t, baseline_t)``. Load is raised only on curtailment and
    lowered only where thermal output is above its floor, so absorbed energy equals
    displaced thermal energy. A negligible penalty on ``r + l`` avoids idle churn.

    Parameters
    ----------
    limits, fleet
        Hourly limits; ``fleet`` is indexed from position ``offset`` of ``limits``.
    blocks
        Day blocks, as positions relative to ``offset``.

    Returns
    -------
    numpy.ndarray
        Planned ``r - l`` per hour, shape ``(blocks.ends[-1],)``.

    Raises
    ------
    SolverError
        If HiGHS does not report an optimum.
    """
    hours = int(blocks.ends[-1])
    span = slice(offset, offset + hours)
    baseline = fleet.baseline_mw.to_numpy()[span]
    raise_cap = np.minimum(
        np.clip(limits.absorbable_mw.to_numpy()[span], 0.0, None),
        fleet.max_mw.to_numpy()[span] - baseline,
    )
    lower_cap = np.minimum(np.clip(limits.displaceable_mw.to_numpy()[span], 0.0, None), baseline)
    if fleet.tank_mwh <= 0 or not raise_cap.any() or not lower_cap.any():
        return np.zeros(hours)
    identity = sparse.identity(hours, format="csr")
    carry = sparse.eye(hours, k=-1, format="lil")
    for start in blocks.starts[1:]:
        carry[int(start), int(start) - 1] = 0.0
    balance = sparse.hstack([-identity, identity, identity - carry.tocsr()])
    low = np.full(hours, -fleet.tank_start_mwh)
    high = np.full(hours, fleet.tank_mwh - fleet.tank_start_mwh)
    low[blocks.last_hours()] = 0.0
    high[blocks.last_hours()] = 0.0
    bounds = np.column_stack(
        [
            np.concatenate([np.zeros(2 * hours), low]),
            np.concatenate([np.clip(raise_cap, 0.0, None), np.clip(lower_cap, 0.0, None), high]),
        ]
    )
    cost = np.concatenate(
        [np.full(hours, SHIFT_PENALTY - 1.0), np.full(hours, SHIFT_PENALTY), np.zeros(hours)]
    )
    result = linprog(  # type: ignore[call-overload]
        cost, A_eq=balance, b_eq=np.zeros(hours), bounds=bounds, method="highs"
    )
    if result.status != 0:
        raise SolverError(f"load-shift LP failed: {result.message}")
    return np.asarray(result.x[:hours] - result.x[hours : 2 * hours])


def execute_shift(intent: Intent, limits: DispatchLimits, fleet: FleetSchedule) -> LoadShift:
    """Run ``intent(hour, stock)`` hour by hour within every limit of ``fleet``.

    ``stock`` is the tank deviation from its start level before the hour. Each hour's
    change is ``intent`` clipped to the power limits, the tank bounds and the band from
    which the remaining hours of the day can still bring the tank back to its start
    level; in a day's last hour that band forces it back.
    """
    baseline_array = fleet.baseline_mw.to_numpy()
    raise_array = fleet.max_mw.to_numpy() - baseline_array
    blocks = DayBlocks.of(limits.index)
    can_lower = _remaining(baseline_array, blocks).tolist()
    can_raise = _remaining(raise_array, blocks).tolist()
    baseline, raise_cap = baseline_array.tolist(), raise_array.tolist()
    low, high = -fleet.tank_start_mwh, fleet.tank_mwh - fleet.tank_start_mwh
    delta = np.zeros(len(baseline))
    level = np.zeros(len(baseline))
    starts = set(blocks.starts.tolist())
    stock = 0.0
    for hour in range(len(baseline)):
        stock = 0.0 if hour in starts else stock
        floor = max(-baseline[hour], low - stock, -can_raise[hour] - stock)
        ceiling = min(raise_cap[hour], high - stock, can_lower[hour] - stock)
        change = min(max(intent(hour, stock), floor), ceiling)
        delta[hour] = change
        stock += change
        level[hour] = fleet.tank_start_mwh + stock
    index = limits.index
    return LoadShift(pd.Series(delta, index=index), pd.Series(level, index=index))


def _remaining(capacity: np.ndarray, blocks: DayBlocks) -> np.ndarray:
    """Return, per hour, the sum of ``capacity`` over the later hours of its day."""
    after = np.zeros(len(capacity))
    for start, end in zip(blocks.starts, blocks.ends, strict=True):
        suffix = np.cumsum(capacity[start:end][::-1])[::-1]
        after[start:end] = np.concatenate([suffix[1:], [0.0]])
    return after


def check_shift(shift: LoadShift, fleet: FleetSchedule) -> None:
    """Raise if ``shift`` breaks a power limit, a tank bound or a day's volume.

    Raises
    ------
    InfeasibleShiftError
        On the first violated constraint.
    """
    load = fleet.baseline_mw.to_numpy() + shift.delta_mw.to_numpy()
    level = shift.tank_level_mwh.to_numpy()
    tol = SHIFT_TOLERANCE_MW
    if (load < -tol).any() or (load > fleet.max_mw.to_numpy() + tol).any():
        raise InfeasibleShiftError("load outside [0, max_mw]")
    if (level < -tol).any() or (level > fleet.tank_mwh + tol).any():
        raise InfeasibleShiftError("tank level outside [0, tank_mwh]")
    blocks = DayBlocks.of(pd.DatetimeIndex(shift.delta_mw.index))
    daily = np.add.reduceat(shift.delta_mw.to_numpy(), blocks.starts)
    if np.abs(daily).max(initial=0.0) > DAILY_VOLUME_TOLERANCE_MWH:
        raise InfeasibleShiftError("a day's water volume changed")
    expected = np.concatenate(
        [
            fleet.tank_start_mwh + np.cumsum(shift.delta_mw.to_numpy()[start:end])
            for start, end in zip(blocks.starts, blocks.ends, strict=True)
        ]
    )
    if not np.allclose(level, expected, atol=1e-6):
        raise InfeasibleShiftError("tank level does not follow the load change")
