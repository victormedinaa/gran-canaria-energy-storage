"""Period totals of curtailment and the comparison with a published figure."""

from typing import Literal

import pandas as pd

from gcstorage import columns as col
from gcstorage.config import ReferenceConfig
from gcstorage.curtailment import CurtailmentBand

MWH_PER_GWH = 1000.0
BOUNDS = ("low", "central", "high")


def period_totals(
    band: CurtailmentBand, observed: pd.DataFrame, period: Literal["year", "month"]
) -> pd.DataFrame:
    """Sum hourly MW into GWh per UTC calendar year or month.

    Returns
    -------
    pandas.DataFrame
        ``hours``, ``observed_renewable_gwh``, ``curtailment_{low,central,high}_gwh`` and
        ``share_{low,central,high}``: curtailment over potential (observed plus curtailed)
        wind and PV energy.
    """
    frame = band.to_frame().add_prefix("curtailment_")
    frame["observed_renewable"] = observed.loc[frame.index, list(col.VARIABLE_RENEWABLE)].sum(
        axis=1
    )
    index = pd.DatetimeIndex(frame.index)
    keys = index.year if period == "year" else index.strftime("%Y-%m")
    grouped = frame.groupby(keys)
    totals = grouped.sum() / MWH_PER_GWH
    totals.columns = [f"{name}_gwh" for name in totals.columns]
    totals.insert(0, "hours", grouped.size())
    for bound in BOUNDS:
        curtailed = totals[f"curtailment_{bound}_gwh"]
        totals[f"share_{bound}"] = curtailed / (totals["observed_renewable_gwh"] + curtailed)
    totals.index.name = period
    return totals


def compare_with_reference(annual: pd.DataFrame, reference: ReferenceConfig) -> pd.DataFrame:
    """Place the estimate for ``reference.year`` next to the published figure.

    The verdict is ``inside range`` when the published energy lies within the estimated
    range, otherwise ``below range`` or ``above range``. ``hours`` states the coverage:
    a partial year is compared as is, without extrapolation.
    """
    row = annual.loc[reference.year]
    low, high = row["curtailment_low_gwh"], row["curtailment_high_gwh"]
    if reference.curtailment_gwh < low:
        verdict = "published figure below estimated range"
    elif reference.curtailment_gwh > high:
        verdict = "published figure above estimated range"
    else:
        verdict = "published figure inside estimated range"
    return pd.DataFrame(
        {
            "year": [reference.year],
            "hours_covered": [int(annual["hours"].loc[reference.year])],
            **{f"estimate_{b}_gwh": [row[f"curtailment_{b}_gwh"]] for b in BOUNDS},
            "published_gwh": [reference.curtailment_gwh],
            **{f"estimate_share_{b}": [row[f"share_{b}"]] for b in BOUNDS},
            "published_share": [reference.share_of_potential],
            "central_over_published": [row["curtailment_central_gwh"] / reference.curtailment_gwh],
            "verdict": [verdict],
            "citation": [reference.citation],
        }
    )
