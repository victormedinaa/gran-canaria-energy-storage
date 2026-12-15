"""Monthly and total metrics of one storage dispatch.

Flows per period: ``absorbed_gwh`` (curtailed energy pumped), ``displaced_gwh`` (thermal
energy replaced by generation), ``co2_avoided_<name>_t`` (tCO2 avoided under each named CO2
valuation), ``equivalent_cycles`` (energy drawn from the inventory over its size) and
``losses_gwh`` (absorbed minus displaced minus the change in stored energy, which equals
``P (1 - eta) + G (1 / eta - 1)`` for pumped ``P``, generated ``G`` and leg efficiency
``eta``).

Balance terms per period: ``available_gwh`` (curtailment offered to the pump),
``spilled_pump_limited_gwh`` (curtailment above the pump rating),
``spilled_reservoir_full_gwh`` (curtailment within the rating that was not pumped, for lack
of inventory room then or, for a linear programme, later), ``end_stock_gwh`` (inventory at
the end of the period) and ``displaceable_gwh`` (thermal energy the turbine could replace,
before its rating). They close two balances: ``available = absorbed +
spilled_pump_limited + spilled_reservoir_full`` and, over the whole window from an empty
start, ``absorbed = displaced + losses + end_stock``.
"""

from collections.abc import Callable, Mapping
from typing import Final

import numpy as np
import pandas as pd

from gcstorage.errors import CoverageError
from gcstorage.official import MONTH_LABEL, local_month_labels
from gcstorage.storage import Dispatch, DispatchLimits, StorageSpec

MWH_PER_GWH: Final = 1000.0
TOTAL_LABEL: Final = "total"
FLOOR_GAP_BANDS: Final = (
    ("at_or_below_floor", 0.0),
    ("0_to_30_mw", 30.0),
    ("30_to_60_mw", 60.0),
    ("over_60_mw", np.inf),
)


Co2Valuation = Callable[[pd.Series], pd.Series]


def dispatch_metrics(
    dispatch: Dispatch,
    limits: DispatchLimits,
    storage: StorageSpec,
    co2: Mapping[str, Co2Valuation],
) -> pd.DataFrame:
    """Return one row per Canary-local month plus a ``total`` row.

    Parameters
    ----------
    dispatch
        Hourly schedule.
    limits
        The hourly limits the schedule was made against, on the same index.
    storage
        The plant the schedule was made for.
    co2
        Named valuations, each mapping displaced MW per hour to tCO2 avoided per hour; an
        empty mapping adds no CO2 column.
    """
    labels = local_month_labels(pd.DatetimeIndex(dispatch.pump_mw.index)).to_numpy()
    monthly = _flows(dispatch, storage, co2).groupby(labels).sum(min_count=1)
    end_stock = dispatch.soc_mwh.groupby(labels).last() / MWH_PER_GWH
    stored_change = end_stock.diff().fillna(end_stock)
    monthly["losses_gwh"] = monthly["absorbed_gwh"] - monthly["displaced_gwh"] - stored_change
    monthly = monthly.join(_balance_terms(dispatch, limits, storage).groupby(labels).sum())
    monthly["end_stock_gwh"] = end_stock
    monthly.index.name = MONTH_LABEL
    monthly.loc[TOTAL_LABEL] = monthly.sum(min_count=1)
    monthly.loc[TOTAL_LABEL, "end_stock_gwh"] = end_stock.iloc[-1]
    return monthly


def spill_by_floor_gap(
    dispatch: Dispatch,
    limits: DispatchLimits,
    storage: StorageSpec,
    gap_mw: pd.Series,
) -> pd.DataFrame:
    """Return the curtailment the plant leaves, by thermal output's distance above its floor.

    ``gap_mw`` is thermal output minus the must-run floor in each hour, MW. Rows are the
    bands of :data:`FLOOR_GAP_BANDS` plus a ``total`` row; columns are curtailed hours,
    available curtailment, both spills and their sum in GWh, and each band's share of
    that sum.
    """
    terms = _balance_terms(dispatch, limits, storage)
    frame = terms[["available_gwh", "spilled_pump_limited_gwh", "spilled_reservoir_full_gwh"]]
    frame = frame.assign(
        curtailed_hours=(terms["available_gwh"] > 0).astype(int),
        residual_spill_gwh=terms["spilled_pump_limited_gwh"] + terms["spilled_reservoir_full_gwh"],
    )
    edges = [-np.inf, *(edge for _, edge in FLOOR_GAP_BANDS[:-1]), np.inf]
    labels = [label for label, _ in FLOOR_GAP_BANDS]
    bands = pd.cut(gap_mw.reindex(frame.index), edges, labels=labels)
    table = frame.groupby(bands, observed=False).sum()
    table.index = table.index.astype(str)
    table.loc[TOTAL_LABEL] = table.sum()
    total = float(table["residual_spill_gwh"].iloc[:-1].sum())
    table["share_of_residual_spill"] = table["residual_spill_gwh"] / total
    return table.rename_axis("thermal_above_floor")


def _flows(
    dispatch: Dispatch, storage: StorageSpec, co2: Mapping[str, Co2Valuation]
) -> pd.DataFrame:
    drawn = dispatch.turbine_mw / storage.leg_efficiency
    frame = pd.DataFrame(
        {
            "absorbed_gwh": dispatch.pump_mw / MWH_PER_GWH,
            "displaced_gwh": dispatch.turbine_mw / MWH_PER_GWH,
            "equivalent_cycles": drawn / storage.energy_mwh,
        }
    )
    for name, valuation in co2.items():
        frame[f"co2_avoided_{name}_t"] = _co2(dispatch.turbine_mw, valuation)
    return frame


def _balance_terms(
    dispatch: Dispatch, limits: DispatchLimits, storage: StorageSpec
) -> pd.DataFrame:
    available = limits.absorbable_mw.clip(lower=0.0)
    within_rating = available.clip(upper=storage.pump_mw)
    terms = pd.DataFrame(
        {
            "available_gwh": available,
            "spilled_pump_limited_gwh": available - within_rating,
            "spilled_reservoir_full_gwh": within_rating - dispatch.pump_mw,
            "displaceable_gwh": limits.displaceable_mw.clip(lower=0.0),
        }
    )
    return terms / MWH_PER_GWH


def _co2(turbine_mw: pd.Series, co2: Co2Valuation) -> pd.Series:
    avoided = co2(turbine_mw).reindex(turbine_mw.index)
    if (avoided.isna() & (turbine_mw > 0)).any():
        raise CoverageError("CO2 valuation is missing for hours in which the plant generates")
    return avoided.fillna(0.0)
