"""Salto de Chira and desalination rescheduling on the same curtailment, in both orders.

``chira_then_desalination`` runs the storage policy first and reschedules desalination on
the curtailment and thermal room Chira leaves; ``desalination_then_chira`` does the
reverse; ``joint`` solves one perfect-foresight linear programme over both assets. Each
order uses one policy family for both assets: greedy with greedy, rolling with rolling,
perfect with perfect.

Each asset's perfect-foresight programme has many optimal schedules, which differ in the
hours they leave to the other asset. So the two perfect-foresight orders are solved
lexicographically (:func:`lexicographic_storage_first`,
:func:`lexicographic_shift_first`): the first asset's optimum is held to
within one part per million (``LEXICOGRAPHIC_TOLERANCE``, plus as many MWh) while the
second asset is maximised. The result no longer depends on how the solver breaks ties.

Counterfactual: Salto de Chira is not operating. The desalination part is a scenario
study with swept fleet parameters.
"""

from dataclasses import dataclass
from typing import Final

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog

from gcstorage.chira_metrics import MWH_PER_GWH, Co2Valuation
from gcstorage.errors import CoverageError
from gcstorage.fleet import FleetSchedule
from gcstorage.load_shift import (
    SHIFT_PENALTY,
    DayBlocks,
    LoadShift,
    PerfectForesightShift,
    ShiftPolicy,
    check_shift,
    execute_shift,
)
from gcstorage.load_shift_metrics import account
from gcstorage.policies import (
    PUMP_PENALTY,
    PerfectForesightPolicy,
    SolverError,
    StoragePolicy,
    execute,
)
from gcstorage.storage import Dispatch, DispatchLimits, StorageSpec, check_dispatch

ORDERS: Final = ("chira_then_desalination", "desalination_then_chira", "joint")
LEXICOGRAPHIC_TOLERANCE: Final = 1e-6


@dataclass(frozen=True)
class JointObjective:
    """Weights and floors of the programme over both assets.

    Attributes
    ----------
    storage_weight, shift_weight
        Weight of the plant's generation and of the load's cut in the objective.
    storage_floor_mwh, shift_floor_mwh
        Least total generation and least total cut the schedule must keep, MWh.
    """

    storage_weight: float = 1.0
    shift_weight: float = 1.0
    storage_floor_mwh: float = 0.0
    shift_floor_mwh: float = 0.0


@dataclass(frozen=True)
class Pair:
    """The two schedules of one order and the limits each was made against.

    ``shift_ran_first`` is true when the load was rescheduled on the original limits and
    the plant on what it left.
    """

    dispatch: Dispatch
    storage_limits: DispatchLimits
    shift: LoadShift
    shift_limits: DispatchLimits
    shift_ran_first: bool


def after_storage(limits: DispatchLimits, dispatch: Dispatch) -> DispatchLimits:
    """Return the curtailment and thermal room left once the plant has run."""
    return DispatchLimits(
        (limits.absorbable_mw - dispatch.pump_mw).clip(lower=0.0),
        (limits.displaceable_mw - dispatch.turbine_mw).clip(lower=0.0),
    )


def after_shift(limits: DispatchLimits, shift: LoadShift) -> DispatchLimits:
    """Return the curtailment and thermal room left once the load has been rescheduled.

    Curtailment induced by a forced cut is offered back; thermal output added by a forced
    rise is room to displace, in hours left without curtailment.
    """
    hourly = account(shift, limits)
    absorbable = (limits.absorbable_mw - hourly.absorbed + hourly.induced_curtailment).clip(
        lower=0.0
    )
    room = limits.displaceable_mw - hourly.reduced + hourly.thermal_added
    return DispatchLimits(absorbable, room.clip(lower=0.0).where(absorbable <= 0, 0.0))


def storage_first(
    limits: DispatchLimits, dispatch: Dispatch, fleet: FleetSchedule, policy: ShiftPolicy
) -> Pair:
    """Reschedule desalination on what a checked plant ``dispatch`` on ``limits`` leaves."""
    residual = after_storage(limits, dispatch)
    shift = policy.dispatch(residual, fleet)
    check_shift(shift, fleet)
    return Pair(dispatch, limits, shift, residual, shift_ran_first=False)


def shift_first(
    limits: DispatchLimits,
    assets: tuple[StorageSpec, FleetSchedule],
    policies: tuple[StoragePolicy, ShiftPolicy],
) -> Pair:
    """Reschedule desalination, then run the plant on what it leaves."""
    plant, fleet = assets
    shift = policies[1].dispatch(limits, fleet)
    check_shift(shift, fleet)
    residual = after_shift(limits, shift)
    dispatch = policies[0].dispatch(residual, plant)
    check_dispatch(dispatch, residual, plant)
    return Pair(dispatch, residual, shift, limits, shift_ran_first=True)


def joint(
    limits: DispatchLimits,
    assets: tuple[StorageSpec, FleetSchedule],
    objective: JointObjective = JointObjective(),
) -> Pair:
    """Solve both assets in one perfect-foresight programme and execute it plant first."""
    plant, fleet = assets
    pump, turbine, delta = joint_schedule(limits, plant, fleet, objective)
    dispatch = execute(pump, turbine, limits, plant)
    check_dispatch(dispatch, limits, plant)
    residual = after_storage(limits, dispatch)

    def intent(hour: int, _: float) -> float:
        return float(delta[hour])

    shift = execute_shift(intent, residual, fleet)
    check_shift(shift, fleet)
    return Pair(dispatch, limits, shift, residual, shift_ran_first=False)


def lexicographic_storage_first(
    limits: DispatchLimits, assets: tuple[StorageSpec, FleetSchedule]
) -> Pair:
    """Run Chira, then desalination, under perfect foresight without solver tie-breaks.

    Stage one solves the plant alone. Stage two maximises the load's displacement over
    both assets' schedules, with the plant's displacement held at least at its stage-one
    optimum times ``1 - LEXICOGRAPHIC_TOLERANCE``, less ``LEXICOGRAPHIC_TOLERANCE`` MWh.
    """
    plant, _ = assets
    best = float(PerfectForesightPolicy().dispatch(limits, plant).turbine_mw.sum())
    return joint(limits, assets, JointObjective(0.0, 1.0, _kept(best), 0.0))


def lexicographic_shift_first(
    limits: DispatchLimits, assets: tuple[StorageSpec, FleetSchedule]
) -> Pair:
    """Run desalination, then Chira, under perfect foresight without solver tie-breaks.

    The mirror of :func:`lexicographic_storage_first`: the load's optimum is held and the
    plant's displacement maximised; the load is executed first on the original limits.
    """
    _, fleet = assets
    alone = PerfectForesightShift().dispatch(limits, fleet)
    best = float(account(alone, limits).reduced.sum())
    objective = JointObjective(1.0, 0.0, 0.0, _kept(best))
    return _shift_then_storage(limits, assets, objective)


def _kept(optimum_mwh: float) -> float:
    return optimum_mwh * (1 - LEXICOGRAPHIC_TOLERANCE) - LEXICOGRAPHIC_TOLERANCE


def _shift_then_storage(
    limits: DispatchLimits, assets: tuple[StorageSpec, FleetSchedule], objective: JointObjective
) -> Pair:
    plant, fleet = assets
    pump, turbine, delta = joint_schedule(limits, plant, fleet, objective)

    def intent(hour: int, _: float) -> float:
        return float(delta[hour])

    shift = execute_shift(intent, limits, fleet)
    check_shift(shift, fleet)
    residual = after_shift(limits, shift)
    dispatch = execute(pump, turbine, residual, plant)
    check_dispatch(dispatch, residual, plant)
    return Pair(dispatch, residual, shift, limits, shift_ran_first=True)


def joint_schedule(
    limits: DispatchLimits,
    plant: StorageSpec,
    fleet: FleetSchedule,
    objective: JointObjective = JointObjective(),
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Maximise weighted thermal energy displaced by the plant and the load, with HiGHS.

    The variables and limits of :func:`gcstorage.policies.solve_schedule` (pump ``p``,
    generation ``g``, inventory ``s``) and of :func:`gcstorage.load_shift.plan_days`
    (raise ``r``, cut ``l``, tank deviation ``x``) share two rows per hour:
    ``p + r <= curtailment`` and ``g + l <= room``. Two more rows keep
    ``sum(g) >= storage_floor_mwh`` and ``sum(l) >= shift_floor_mwh``. The load only
    rises on curtailment and only falls on thermal room, so this is an upper bound only
    over schedules of that kind.

    Returns
    -------
    tuple of numpy.ndarray
        Pump MW, turbine MW and load change MW, each shape ``(hours,)``.

    Raises
    ------
    SolverError
        If HiGHS does not report an optimum.
    """
    hours = len(limits.index)
    curtailment = limits.absorbable_mw.clip(lower=0.0).to_numpy()
    room = limits.displaceable_mw.clip(lower=0.0).to_numpy()
    eye = sparse.identity(hours, format="csr")
    zero = sparse.csr_matrix((hours, hours))
    storage_rows, storage_bounds = _storage_block(curtailment, room, plant)
    shift_rows, shift_bounds = _shift_block(curtailment, room, fleet, DayBlocks.of(limits.index))
    equality = sparse.block_diag([storage_rows, shift_rows], format="csr")
    row = sparse.csr_matrix((1, hours))
    total = sparse.csr_matrix(-np.ones((1, hours)))
    shared = sparse.vstack(
        [
            sparse.hstack([eye, zero, zero, eye, zero, zero]),
            sparse.hstack([zero, eye, zero, zero, eye, zero]),
            sparse.hstack([row, total, row, row, row, row]),
            sparse.hstack([row, row, row, row, total, row]),
        ]
    )
    cost = np.concatenate(
        [
            np.full(hours, PUMP_PENALTY),
            np.full(hours, -objective.storage_weight),
            np.zeros(hours),
            np.full(hours, SHIFT_PENALTY),
            np.full(hours, SHIFT_PENALTY - objective.shift_weight),
            np.zeros(hours),
        ]
    )
    floors = [-objective.storage_floor_mwh, -objective.shift_floor_mwh]
    result = linprog(  # type: ignore[call-overload]
        cost,
        A_ub=shared.tocsr(),
        b_ub=np.concatenate([curtailment, room, floors]),
        A_eq=equality,
        b_eq=np.zeros(2 * hours),
        bounds=np.vstack([storage_bounds, shift_bounds]),
        method="highs",
    )
    if result.status != 0:
        raise SolverError(f"joint LP failed: {result.message}")
    x = result.x
    return x[:hours], x[hours : 2 * hours], x[3 * hours : 4 * hours] - x[4 * hours : 5 * hours]


def _storage_block(
    curtailment: np.ndarray, room: np.ndarray, plant: StorageSpec
) -> tuple[sparse.csr_matrix, np.ndarray]:
    hours = len(curtailment)
    eta = plant.leg_efficiency
    eye = sparse.identity(hours, format="csr")
    rows = sparse.hstack([-eta * eye, eye / eta, eye - sparse.eye(hours, k=-1, format="csr")])
    upper = np.concatenate(
        [
            np.minimum(curtailment, plant.pump_mw),
            np.minimum(room, plant.turbine_mw),
            np.full(hours, plant.energy_mwh),
        ]
    )
    return rows.tocsr(), np.column_stack([np.zeros(3 * hours), upper])


def _shift_block(
    curtailment: np.ndarray, room: np.ndarray, fleet: FleetSchedule, blocks: DayBlocks
) -> tuple[sparse.csr_matrix, np.ndarray]:
    hours = len(curtailment)
    baseline = fleet.baseline_mw.to_numpy()
    eye = sparse.identity(hours, format="csr")
    carry = sparse.eye(hours, k=-1, format="lil")
    for start in blocks.starts[1:]:
        carry[int(start), int(start) - 1] = 0.0
    rows = sparse.hstack([-eye, eye, eye - carry.tocsr()])
    low = np.full(hours, -fleet.tank_start_mwh)
    high = np.full(hours, fleet.tank_mwh - fleet.tank_start_mwh)
    low[blocks.last_hours()] = 0.0
    high[blocks.last_hours()] = 0.0
    upper = np.concatenate(
        [
            np.clip(np.minimum(curtailment, fleet.max_mw.to_numpy() - baseline), 0.0, None),
            np.clip(np.minimum(room, baseline), 0.0, None),
            high,
        ]
    )
    lower = np.concatenate([np.zeros(2 * hours), low])
    return rows.tocsr(), np.column_stack([lower, upper])


def pair_totals(pair: Pair, plant: StorageSpec, co2: Co2Valuation) -> dict[str, float]:
    """Return GWh and tCO2 totals of one pair.

    ``available_gwh`` is the curtailment offered to whichever asset ran first.
    ``net_absorbed_gwh`` is curtailment absorbed by both, less curtailment the load's
    forced cuts created; it never exceeds ``available_gwh``. Chira's spills are measured
    against the limits it ran on. When the load ran after the plant, its absorption is
    split pro rata per hour between curtailment above the pump rating and the rest of
    what the plant left; otherwise those two terms are ``nan``.
    """
    hourly = account(pair.shift, pair.shift_limits)
    offered = pair.storage_limits.absorbable_mw.clip(lower=0.0)
    above_rating = (offered - plant.pump_mw).clip(lower=0.0)
    first = pair.shift_limits if pair.shift_ran_first else pair.storage_limits
    totals = {
        "available_gwh": first.absorbable_mw.clip(lower=0.0).sum(),
        "chira_absorbed_gwh": pair.dispatch.pump_mw.sum(),
        "chira_displaced_gwh": pair.dispatch.turbine_mw.sum(),
        "chira_spilled_pump_limited_gwh": above_rating.sum(),
        "chira_spilled_other_gwh": (offered - above_rating - pair.dispatch.pump_mw).sum(),
        "desalination_absorbed_gwh": hourly.absorbed.sum(),
        "desalination_induced_curtailment_gwh": hourly.induced_curtailment.sum(),
        "desalination_displaced_gwh": hourly.displaced.sum(),
    }
    gwh = {name: float(value) / MWH_PER_GWH for name, value in totals.items()}
    gwh.update(_spill_split(pair, hourly.absorbed, above_rating))
    gwh["combined_displaced_gwh"] = gwh["chira_displaced_gwh"] + gwh["desalination_displaced_gwh"]
    gwh["net_absorbed_gwh"] = (
        gwh["chira_absorbed_gwh"]
        + gwh["desalination_absorbed_gwh"]
        - gwh["desalination_induced_curtailment_gwh"]
    )
    gwh["combined_co2_avoided_pro_rata_t"] = _co2(
        pair.dispatch.turbine_mw + hourly.reduced, co2
    ) - _co2(hourly.thermal_added, co2)
    return gwh


def _spill_split(pair: Pair, absorbed: pd.Series, above_rating: pd.Series) -> dict[str, float]:
    if pair.shift_ran_first:
        return {
            "desalination_from_pump_limited_gwh": float("nan"),
            "desalination_from_other_spill_gwh": float("nan"),
        }
    left = pair.shift_limits.absorbable_mw.clip(lower=0.0)
    share = (above_rating / left).where(left > 0, 0.0).clip(upper=1.0)
    return {
        "desalination_from_pump_limited_gwh": float((absorbed * share).sum()) / MWH_PER_GWH,
        "desalination_from_other_spill_gwh": float((absorbed * (1 - share)).sum()) / MWH_PER_GWH,
    }


def _co2(thermal_mw: pd.Series, co2: Co2Valuation) -> float:
    valued = co2(thermal_mw).reindex(thermal_mw.index)
    if (valued.isna() & (thermal_mw > 0)).any():
        raise CoverageError("CO2 valuation is missing for hours in which thermal output moves")
    return float(valued.fillna(0.0).sum())
