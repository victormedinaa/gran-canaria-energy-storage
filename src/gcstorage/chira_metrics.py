"""Monthly and total metrics of one storage dispatch.

Per period: ``absorbed_gwh`` (curtailed energy pumped), ``displaced_gwh`` (thermal energy
replaced by generation), ``co2_avoided_<name>_t`` (tCO2 avoided under each named CO2
valuation), ``equivalent_cycles`` (energy drawn from the inventory over its size) and
``losses_gwh`` (absorbed minus displaced minus the change in stored energy).
"""

from collections.abc import Callable, Mapping
from typing import Final

import numpy as np
import pandas as pd

from gcstorage.errors import CoverageError
from gcstorage.official import MONTH_LABEL, local_month_labels
from gcstorage.storage import Dispatch, StorageSpec

MWH_PER_GWH: Final = 1000.0
TOTAL_LABEL: Final = "total"


Co2Valuation = Callable[[pd.Series], pd.Series]


def dispatch_metrics(
    dispatch: Dispatch, storage: StorageSpec, co2: Mapping[str, Co2Valuation]
) -> pd.DataFrame:
    """Return one row per Canary-local month plus a ``total`` row.

    Parameters
    ----------
    dispatch
        Hourly schedule.
    storage
        The plant the schedule was made for.
    co2
        Named valuations, each mapping displaced MW per hour to tCO2 avoided per hour; an
        empty mapping adds no CO2 column.
    """
    index = pd.DatetimeIndex(dispatch.pump_mw.index)
    drawn = dispatch.turbine_mw / storage.leg_efficiency
    frame = pd.DataFrame(
        {
            "absorbed_gwh": dispatch.pump_mw / MWH_PER_GWH,
            "displaced_gwh": dispatch.turbine_mw / MWH_PER_GWH,
            "equivalent_cycles": drawn / storage.energy_mwh,
        },
        index=index,
    )
    for name, valuation in co2.items():
        frame[f"co2_avoided_{name}_t"] = _co2(dispatch.turbine_mw, valuation)
    labels = local_month_labels(index).to_numpy()
    monthly = frame.groupby(labels).sum(min_count=1)
    stored_change = _stored_change(dispatch.soc_mwh, labels) / MWH_PER_GWH
    monthly["losses_gwh"] = monthly["absorbed_gwh"] - monthly["displaced_gwh"] - stored_change
    monthly.index.name = MONTH_LABEL
    monthly.loc[TOTAL_LABEL] = monthly.sum(min_count=1)
    return monthly


def _co2(turbine_mw: pd.Series, co2: Co2Valuation) -> pd.Series:
    avoided = co2(turbine_mw).reindex(turbine_mw.index)
    if (avoided.isna() & (turbine_mw > 0)).any():
        raise CoverageError("CO2 valuation is missing for hours in which the plant generates")
    return avoided.fillna(0.0)


def _stored_change(soc: pd.Series, labels: np.ndarray) -> pd.Series:
    end_of_month = soc.groupby(labels).last()
    return end_of_month.diff().fillna(end_of_month)
