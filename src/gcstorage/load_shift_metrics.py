"""Hourly accounting and monthly metrics of a desalination load shift.

Each hour's change of load ``delta`` is split against the realised limits. A rise is
first ``absorbed`` from curtailment; any rest is met by thermal output
(``thermal_added``). A cut first ``reduces`` thermal output above its floor; any rest
forces renewables to be curtailed (``induced_curtailment``). Thermal energy displaced is
``reduced - thermal_added``, so it only counts output above the floor.

Two balances close over whole UTC days:

- ``available = absorbed + spilled_above_spare + spilled_within_spare``, where the first
  spill is curtailment above the fleet's spare power and the second is curtailment within
  it that the tank, the end of the day or the policy left unabsorbed;
- ``absorbed = displaced + induced_curtailment``, because each day's rises and cuts are
  equal.

Months group UTC days, so each day's water stays inside one month and both balances
close per month as well as in total.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np
import pandas as pd

from gcstorage.chira_metrics import MWH_PER_GWH, TOTAL_LABEL, Co2Valuation
from gcstorage.errors import CoverageError
from gcstorage.fleet import FleetSchedule, utc_days
from gcstorage.load_shift import LoadShift
from gcstorage.official import MONTH_LABEL
from gcstorage.storage import DispatchLimits

FLOW_COLUMNS: Final = (
    "available_gwh",
    "spilled_above_spare_gwh",
    "spilled_within_spare_gwh",
    "absorbed_gwh",
    "reduced_above_floor_gwh",
    "thermal_added_gwh",
    "induced_curtailment_gwh",
    "displaced_gwh",
    "displaceable_gwh",
    "shifted_gwh",
)


@dataclass(frozen=True)
class HourlyAccount:
    """Per-hour split of a load shift, all in MW on the shift's index."""

    absorbed: pd.Series
    thermal_added: pd.Series
    reduced: pd.Series
    induced_curtailment: pd.Series

    @property
    def displaced(self) -> pd.Series:
        """Net thermal output displaced, MW; negative where thermal had to rise."""
        return self.reduced - self.thermal_added


def account(shift: LoadShift, limits: DispatchLimits) -> HourlyAccount:
    """Split each hour's load change into absorbed, added, reduced and induced parts."""
    delta = shift.delta_mw
    rise, cut = delta.clip(lower=0.0), (-delta).clip(lower=0.0)
    absorbed = rise.clip(upper=limits.absorbable_mw.clip(lower=0.0))
    reduced = cut.clip(upper=limits.displaceable_mw.clip(lower=0.0))
    return HourlyAccount(absorbed, rise - absorbed, reduced, cut - reduced)


def shift_metrics(
    shift: LoadShift,
    limits: DispatchLimits,
    fleet: FleetSchedule,
    co2: Mapping[str, Co2Valuation],
) -> pd.DataFrame:
    """Return one row per month of UTC days plus a ``total`` row.

    Parameters
    ----------
    shift
        Executed load change.
    limits
        The realised hourly limits, on the same index.
    fleet
        The fleet the shift was made for.
    co2
        Named valuations mapping thermal MW per hour to tCO2 per hour. CO2 avoided is the
        valuation of the reduced output minus that of the added output.
    """
    hourly = account(shift, limits)
    available = limits.absorbable_mw.clip(lower=0.0)
    spare = (fleet.max_mw - fleet.baseline_mw).clip(lower=0.0)
    within = available.clip(upper=spare)
    frame = (
        pd.DataFrame(
            {
                "available_gwh": available,
                "spilled_above_spare_gwh": available - within,
                "spilled_within_spare_gwh": within - hourly.absorbed,
                "absorbed_gwh": hourly.absorbed,
                "reduced_above_floor_gwh": hourly.reduced,
                "thermal_added_gwh": hourly.thermal_added,
                "induced_curtailment_gwh": hourly.induced_curtailment,
                "displaced_gwh": hourly.displaced,
                "displaceable_gwh": limits.displaceable_mw.clip(lower=0.0),
                "shifted_gwh": shift.delta_mw.clip(lower=0.0),
            }
        )
        / MWH_PER_GWH
    )
    for name, valuation in co2.items():
        frame[f"co2_avoided_{name}_t"] = _value(hourly.reduced, valuation) - _value(
            hourly.thermal_added, valuation
        )
    months = pd.DatetimeIndex(utc_days(limits.index)).strftime("%Y-%m")
    monthly = frame.groupby(np.asarray(months)).sum()
    monthly.index.name = MONTH_LABEL
    monthly.loc[TOTAL_LABEL] = monthly.sum()
    return monthly


def _value(thermal_mw: pd.Series, valuation: Co2Valuation) -> pd.Series:
    valued = valuation(thermal_mw).reindex(thermal_mw.index)
    if (valued.isna() & (thermal_mw > 0)).any():
        raise CoverageError("CO2 valuation is missing for hours in which thermal output moves")
    return valued.fillna(0.0)
