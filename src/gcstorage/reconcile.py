"""Unit check: annual totals from sampled days against published annual figures.

The visiona service does not state units. If its values are average power in MW over
each 5-minute step, the mean over a year times the hours in that year, divided by 1000,
gives GWh comparable with the published annual energy by technology.
"""

from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from pydantic import Field

from gcstorage import columns as col
from gcstorage.config import Frozen
from gcstorage.hourly import local_dates

TOTAL_GENERATION = "total_generation"
GENERATION_COLUMNS = (*col.THERMAL, *col.VARIABLE_RENEWABLE, col.HYDRO)
MWH_PER_GWH = 1000.0


class ReferenceYear(Frozen):
    """Published annual energy (GWh) and generation shares for Gran Canaria."""

    year: int
    source: str
    url: str
    gwh: Mapping[str, float] = Field(default_factory=dict)
    shares: Mapping[str, float] = Field(default_factory=dict)


def load_references(path: Path) -> dict[int, ReferenceYear]:
    """Read the reference table, keyed by year."""
    with path.open(encoding="utf-8") as handle:
        entries = [ReferenceYear.model_validate(item) for item in yaml.safe_load(handle)]
    return {entry.year: entry for entry in entries}


def with_total_generation(hourly: pd.DataFrame) -> pd.DataFrame:
    """Add a ``total_generation`` column, the sum of every generation column."""
    return hourly.assign(**{TOTAL_GENERATION: hourly[list(GENERATION_COLUMNS)].sum(axis=1)})


def reconcile_year(hourly: pd.DataFrame, reference: ReferenceYear) -> pd.DataFrame:
    """Compare annualised sampled energy and shares with ``reference``.

    Annual energy is the mean hourly power over the sampled hours times the hours in the
    calendar year. Its standard error comes from the spread of daily means across sampled
    days, treating the days as a simple random sample.

    Returns
    -------
    pandas.DataFrame
        One row per quantity: ``kind`` (``gwh`` or ``share``), ``sampled``, ``reference``,
        ``ratio`` and ``standard_error`` (for ``gwh`` rows), plus ``days_sampled``.
    """
    frame = with_total_generation(hourly.dropna())
    hours_in_year = pd.Timestamp(year=reference.year + 1, month=1, day=1) - pd.Timestamp(
        year=reference.year, month=1, day=1
    )
    scale = hours_in_year / pd.Timedelta(hours=1) / MWH_PER_GWH
    daily = frame.groupby(local_dates(frame.index)).mean()
    rows = [
        _row(
            name,
            "gwh",
            frame[name].mean() * scale,
            value,
            daily[name].std(ddof=1) / np.sqrt(len(daily)) * scale,
        )
        for name, value in reference.gwh.items()
    ]
    generation = frame[TOTAL_GENERATION].sum()
    rows += [
        _row(name, "share", frame[name].sum() / generation, value, float("nan"))
        for name, value in reference.shares.items()
    ]
    table = pd.DataFrame(rows)
    table["days_sampled"] = len(daily)
    return table


def _row(name: str, kind: str, sampled: float, reference: float, error: float) -> dict[str, object]:
    return {
        "quantity": name,
        "kind": kind,
        "sampled": float(sampled),
        "reference": reference,
        "ratio": float(sampled) / reference,
        "standard_error": float(error),
    }
