"""Dispatch policies for the pumped-storage counterfactual, all behind one protocol.

- :class:`GreedyPolicy` pumps whenever there is curtailment and generates whenever there is
  displaceable thermal output, hour by hour, without looking ahead.
- :class:`RollingPolicy` plans each UTC day at 00:00 with a linear programme over the next
  ``horizon_hours`` using only a forecast built from earlier hours, then executes the first
  24 hours against the realised limits. Generation follows the plan. Pumping takes all
  realised curtailment the plant has room for, because curtailed energy is free and a
  forecast that misplaces it by a few hours would otherwise waste it.
- :class:`PerfectForesightPolicy` solves one linear programme over the whole window with
  realised data: the upper bound.

The linear programme maximises thermal energy displaced, with a negligible penalty on
pumped energy so that the plant does not pump what it will never use.
"""

from dataclasses import dataclass
from typing import Final, Literal, Protocol

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog

from gcstorage.errors import GcStorageError
from gcstorage.forecast import Forecaster
from gcstorage.storage import Dispatch, DispatchLimits, StorageSpec

PolicyName = Literal["greedy", "rolling", "perfect"]
PUMP_PENALTY: Final = 1e-6
DAY: Final = pd.Timedelta(hours=24)


class SolverError(GcStorageError):
    """The linear programme did not reach an optimum."""


class Policy[PlantT, ScheduleT](Protocol):
    """Hourly schedule of a flexible asset for a window of limits.

    ``PlantT`` describes the asset (a pumped-storage plant, a desalination fleet) and
    ``ScheduleT`` is the hourly schedule returned for it. Every policy reads curtailment
    and displaceable thermal room through the same :class:`DispatchLimits`.
    """

    def dispatch(self, limits: DispatchLimits, plant: PlantT, /) -> ScheduleT:
        """Return a schedule that respects ``limits`` and the limits of ``plant``."""
        ...


StoragePolicy = Policy[StorageSpec, Dispatch]


@dataclass(frozen=True)
class GreedyPolicy:
    """Pump on every curtailed hour, generate on every displaceable hour."""

    def dispatch(self, limits: DispatchLimits, storage: StorageSpec) -> Dispatch:
        """Return the greedy schedule, starting empty."""
        return execute(
            limits.absorbable_mw.to_numpy(),
            limits.displaceable_mw.to_numpy(),
            limits,
            storage,
        )


@dataclass(frozen=True)
class PerfectForesightPolicy:
    """One linear programme over the whole window with realised limits."""

    def dispatch(self, limits: DispatchLimits, storage: StorageSpec) -> Dispatch:
        """Return the optimal schedule, starting empty."""
        pump, turbine = solve_schedule(
            limits.absorbable_mw.to_numpy(), limits.displaceable_mw.to_numpy(), storage, 0.0
        )
        return execute(pump, turbine, limits, storage)


@dataclass(frozen=True)
class RollingPolicy:
    """Daily linear programme on forecasts, executed on realised limits.

    Attributes
    ----------
    forecaster
        Builds the limits expected over the horizon from hours before the decision time.
    horizon_hours
        Length of each plan; only its first 24 hours are executed.
    """

    forecaster: Forecaster
    horizon_hours: int = 48

    def dispatch(self, limits: DispatchLimits, storage: StorageSpec) -> Dispatch:
        """Return the executed schedule, starting empty."""
        index = limits.index
        horizon = pd.Timedelta(hours=self.horizon_hours)
        absorbable = limits.absorbable_mw.to_numpy()
        displaceable = limits.displaceable_mw.to_numpy()
        pump, turbine, soc = (np.zeros(len(index)) for _ in range(3))
        level = 0.0
        for day in index.normalize().unique():
            plan_index = index[(index >= day) & (index < day + horizon)]
            forecast = self.forecaster.forecast(limits.before(day), plan_index)
            plan = solve_schedule(
                forecast.absorbable_mw.to_numpy(),
                forecast.displaceable_mw.to_numpy(),
                storage,
                level,
            )
            today = np.flatnonzero((index >= day) & (index < day + DAY))
            done = run_hours(
                (np.full(len(today), np.inf), plan[1][: len(today)]),
                (absorbable[today], displaceable[today]),
                storage,
                level,
            )
            pump[today], turbine[today], soc[today] = done
            level = float(soc[today[-1]])
        return Dispatch(pd.Series(pump, index), pd.Series(turbine, index), pd.Series(soc, index))


def execute(
    pump_plan: np.ndarray, turbine_plan: np.ndarray, limits: DispatchLimits, storage: StorageSpec
) -> Dispatch:
    """Run a planned schedule against realised limits over the whole window, starting empty."""
    pump, turbine, soc = run_hours(
        (pump_plan, turbine_plan),
        (limits.absorbable_mw.to_numpy(), limits.displaceable_mw.to_numpy()),
        storage,
        0.0,
    )
    index = limits.index
    return Dispatch(pd.Series(pump, index), pd.Series(turbine, index), pd.Series(soc, index))


def run_hours(
    plan: tuple[np.ndarray, np.ndarray],
    realised: tuple[np.ndarray, np.ndarray],
    storage: StorageSpec,
    level: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Execute ``plan`` (pump, turbine) hour by hour from inventory ``level``.

    Each hour's power is the plan clipped to the ``realised`` (absorbable, displaceable)
    limit, the plant rating and what the inventory can take or give.

    Returns
    -------
    tuple of numpy.ndarray
        Pump MW, turbine MW and end-of-hour inventory MWh, each shape ``(hours,)``.
    """
    eta = storage.leg_efficiency
    hours = len(plan[0])
    pump, turbine, soc = np.zeros(hours), np.zeros(hours), np.zeros(hours)
    for hour in range(hours):
        room = (storage.energy_mwh - level) / eta
        pump[hour] = max(0.0, min(plan[0][hour], realised[0][hour], storage.pump_mw, room))
        stock = (level + eta * pump[hour]) * eta
        turbine[hour] = max(0.0, min(plan[1][hour], realised[1][hour], storage.turbine_mw, stock))
        level = min(max(level + eta * pump[hour] - turbine[hour] / eta, 0.0), storage.energy_mwh)
        soc[hour] = level
    return pump, turbine, soc


def solve_schedule(
    absorbable: np.ndarray, displaceable: np.ndarray, storage: StorageSpec, initial_soc: float
) -> tuple[np.ndarray, np.ndarray]:
    """Maximise displaced thermal energy over the hours given, with HiGHS.

    Variables per hour: pump ``p``, generation ``g`` and end-of-hour inventory ``s``, with
    ``s_t = s_{t-1} + eta p_t - g_t / eta``, ``0 <= s_t <= E``, ``0 <= p_t <=
    min(P_pump, absorbable_t)`` and ``0 <= g_t <= min(P_turbine, displaceable_t)``.

    Raises
    ------
    SolverError
        If HiGHS does not report an optimum.
    """
    hours = len(absorbable)
    if hours == 0:
        return np.zeros(0), np.zeros(0)
    eta = storage.leg_efficiency
    identity = sparse.identity(hours, format="csr")
    balance = sparse.hstack(
        [-eta * identity, identity / eta, identity - sparse.eye(hours, k=-1, format="csr")]
    )
    rhs = np.zeros(hours)
    rhs[0] = initial_soc
    bounds = np.column_stack(
        [
            np.zeros(3 * hours),
            np.concatenate(
                [
                    np.minimum(np.clip(absorbable, 0.0, None), storage.pump_mw),
                    np.minimum(np.clip(displaceable, 0.0, None), storage.turbine_mw),
                    np.full(hours, storage.energy_mwh),
                ]
            ),
        ]
    )
    cost = np.concatenate([np.full(hours, PUMP_PENALTY), -np.ones(hours), np.zeros(hours)])
    result = linprog(cost, A_eq=balance, b_eq=rhs, bounds=bounds, method="highs")  # type: ignore[call-overload]
    if result.status != 0:
        raise SolverError(f"storage LP failed: {result.message}")
    return result.x[:hours], result.x[hours : 2 * hours]
