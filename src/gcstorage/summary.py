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


def hours_in_year(year: int) -> int:
    """Return the number of hours in a calendar year."""
    return int((pd.Timestamp(year + 1, 1, 1) - pd.Timestamp(year, 1, 1)) / pd.Timedelta(hours=1))


def compare_with_reference(annual: pd.DataFrame, reference: ReferenceConfig) -> pd.DataFrame:
    """Place the estimate for ``reference.year`` next to the published figure.

    When the estimate covers only part of the year (sampled days, or a series that ends
    early) energy is annualised by ``hours_in_year / hours_covered``. This assumes the
    missing hours curtail at the average rate of the covered ones; shares need no scaling.
    The verdict states whether the published energy lies inside the annualised range.
    """
    row = annual.loc[reference.year]
    covered = int(annual["hours"].loc[reference.year])
    scale = hours_in_year(reference.year) / covered
    annualised = {
        b: float(annual[f"curtailment_{b}_gwh"].loc[reference.year]) * scale for b in BOUNDS
    }
    if reference.curtailment_gwh < annualised["low"]:
        verdict = "published figure below estimated range"
    elif reference.curtailment_gwh > annualised["high"]:
        verdict = "published figure above estimated range"
    else:
        verdict = "published figure inside estimated range"
    return pd.DataFrame(
        {
            "year": [reference.year],
            "hours_covered": [covered],
            "annualisation_factor": [scale],
            **{f"annualised_{b}_gwh": [annualised[b]] for b in BOUNDS},
            "published_gwh": [reference.curtailment_gwh],
            **{f"estimate_share_{b}": [row[f"share_{b}"]] for b in BOUNDS},
            "published_share": [reference.share_of_potential],
            "central_over_published": [annualised["central"] / reference.curtailment_gwh],
            "verdict": [verdict],
            "citation": [reference.citation],
        }
    )
