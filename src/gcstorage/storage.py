"""Pumped-storage inventory and the hourly limits it is dispatched against.

The upper and lower reservoirs are one energy inventory in MWh. Pumping ``p`` MW for one
hour adds ``eta_c * p`` MWh; generating ``g`` MW removes ``g / eta_d`` MWh, with
``eta_c = eta_d = sqrt(round_trip_efficiency)``. Pumping only absorbs curtailed
renewable energy and generating only displaces thermal energy above its floor, so in any
hour at most one of the two limits is positive (:func:`dispatch_limits`). Every policy
starts with an empty inventory.
"""

import math
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
import pandas as pd

from gcstorage.errors import GcStorageError

SynchronousRule = Literal["above_floor", "counts_toward_floor"]
BALANCE_TOLERANCE_MWH: Final = 1e-6


class InfeasibleDispatchError(GcStorageError):
    """A dispatch breaks a limit or the energy balance of the inventory."""


@dataclass(frozen=True)
class StorageSpec:
    """Power and energy limits of the plant.

    Attributes
    ----------
    energy_mwh
        Usable storage in MWh.
    pump_mw, turbine_mw
        Power limits in MW.
    round_trip_efficiency
        Energy out over energy in, in (0, 1].
    """

    energy_mwh: float
    pump_mw: float
    turbine_mw: float
    round_trip_efficiency: float

    def __post_init__(self) -> None:
        if min(self.energy_mwh, self.pump_mw, self.turbine_mw) <= 0:
            raise ValueError("storage energy and power limits must be positive")
        if not 0 < self.round_trip_efficiency <= 1:
            raise ValueError("round-trip efficiency must be in (0, 1]")

    @property
    def leg_efficiency(self) -> float:
        """Efficiency of pumping and of generating, each ``sqrt(round_trip_efficiency)``."""
        return math.sqrt(self.round_trip_efficiency)


@dataclass(frozen=True)
class DispatchLimits:
    """Hourly room for the plant, in MW, on one UTC index.

    Attributes
    ----------
    absorbable_mw
        Curtailed renewable power that pumping may take.
    displaceable_mw
        Thermal power that generating may replace.
    """

    absorbable_mw: pd.Series
    displaceable_mw: pd.Series

    @property
    def index(self) -> pd.DatetimeIndex:
        """The hourly UTC index."""
        return pd.DatetimeIndex(self.absorbable_mw.index)

    def before(self, moment: pd.Timestamp) -> "DispatchLimits":
        """Return the hours strictly before ``moment``."""
        keep = self.index < moment
        return DispatchLimits(self.absorbable_mw[keep], self.displaceable_mw[keep])

    def window(self, start: pd.Timestamp, end: pd.Timestamp) -> "DispatchLimits":
        """Return the hours in ``[start, end)``."""
        keep = (self.index >= start) & (self.index < end)
        return DispatchLimits(self.absorbable_mw[keep], self.displaceable_mw[keep])


@dataclass(frozen=True)
class Dispatch:
    """Hourly schedule of the plant.

    Attributes
    ----------
    pump_mw, turbine_mw
        Mean power in each hour, in MW (equal to MWh in the hour).
    soc_mwh
        Inventory at the end of each hour, in MWh.
    """

    pump_mw: pd.Series
    turbine_mw: pd.Series
    soc_mwh: pd.Series


def dispatch_limits(
    conditions: pd.DataFrame,
    curtailment_column: str,
    rule: SynchronousRule,
    floor_relaxation_mw: float = 0.0,
) -> DispatchLimits:
    """Build the plant's hourly limits from calibrated hourly conditions.

    Parameters
    ----------
    conditions
        Columns ``thermal`` and ``thermal_floor`` in MW, plus ``curtailment_column``.
    curtailment_column
        Column holding curtailed renewable power in MW.
    rule
        ``above_floor``: the plant's machines do not count toward the synchronous floor,
        so only thermal output above the floor can be displaced (the headline).
        ``counts_toward_floor``: they do, so all thermal output can be displaced.
    floor_relaxation_mw
        Must-run relaxation scenario: the floor is lowered by this many MW.

    In hours with curtailment the thermal fleet is at its floor, so nothing is
    displaceable there; pumping and generating never share an hour.
    """
    curtailment = conditions[curtailment_column].clip(lower=0.0)
    thermal = conditions["thermal"]
    floor = (conditions["thermal_floor"] - floor_relaxation_mw).clip(lower=0.0)
    room = thermal if rule == "counts_toward_floor" else (thermal - floor)
    displaceable = room.clip(lower=0.0).where(curtailment <= 0, 0.0)
    return DispatchLimits(curtailment, displaceable)


def check_dispatch(dispatch: Dispatch, limits: DispatchLimits, storage: StorageSpec) -> None:
    """Raise if ``dispatch`` breaks a power limit, the inventory bounds or the balance.

    Raises
    ------
    InfeasibleDispatchError
        On the first violated constraint.
    """
    pump, turbine, soc = (
        dispatch.pump_mw.to_numpy(),
        dispatch.turbine_mw.to_numpy(),
        dispatch.soc_mwh.to_numpy(),
    )
    tol = BALANCE_TOLERANCE_MWH
    if (pump < -tol).any() or (pump > limits.absorbable_mw.to_numpy() + tol).any():
        raise InfeasibleDispatchError("pumping outside its hourly limit")
    if (turbine < -tol).any() or (turbine > limits.displaceable_mw.to_numpy() + tol).any():
        raise InfeasibleDispatchError("generating outside its hourly limit")
    if (pump > storage.pump_mw + tol).any() or (turbine > storage.turbine_mw + tol).any():
        raise InfeasibleDispatchError("power above the plant rating")
    if (soc < -tol).any() or (soc > storage.energy_mwh + tol).any():
        raise InfeasibleDispatchError("inventory outside its bounds")
    eta = storage.leg_efficiency
    expected = np.cumsum(eta * pump - turbine / eta)
    if not np.allclose(soc, expected, atol=1e-4):
        raise InfeasibleDispatchError("inventory does not follow the energy balance")
