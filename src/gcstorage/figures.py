"""Static figures written by the pipelines into ``docs/figures``."""

from pathlib import Path
from typing import Final

import pandas as pd
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from gcstorage import columns as col
from gcstorage.curtailment import CurtailmentBand, EstimationInputs

SERIES_1: Final = "#257de0"
SERIES_2: Final = "#f47230"
SERIES_3: Final = "#00b894"
TEXT_PRIMARY: Final = "#191919"
TEXT_SECONDARY: Final = "#666666"
GRID: Final = "#e6e6e6"
DPI: Final = 150


def plot_curtailment_window(
    inputs: EstimationInputs,
    band: CurtailmentBand,
    threshold: pd.Series,
    path: Path,
    title: str,
) -> Path:
    """Plot thermal output against the unconstrained threshold, and observed wind plus PV
    against observed plus estimated curtailment with its range.

    Hours where thermal output sits above the threshold are unconstrained, so the
    estimate is zero there by construction.
    """
    renewable = inputs.observed[list(col.VARIABLE_RENEWABLE)].sum(axis=1)
    figure = Figure(figsize=(10, 6))
    top, bottom = figure.subplots(2, 1, sharex=True)
    top.plot(inputs.thermal.index, inputs.thermal, color=SERIES_1, linewidth=2, label="Thermal")
    top.plot(
        threshold.index,
        threshold,
        color=TEXT_SECONDARY,
        linewidth=1,
        linestyle="--",
        label="Floor + central margin",
    )
    top.set_ylabel("MW")
    bottom.plot(renewable.index, renewable, color=SERIES_3, linewidth=2, label="Observed wind + PV")
    bottom.fill_between(
        band.central.index,
        renewable + band.low,
        renewable + band.high,
        color=SERIES_2,
        alpha=0.25,
        linewidth=0,
        label="Curtailment range",
    )
    bottom.plot(
        band.central.index,
        renewable + band.central,
        color=SERIES_2,
        linewidth=2,
        label="Observed + central curtailment",
    )
    bottom.set_ylabel("MW")
    for axis in (top, bottom):
        _style(axis)
    figure.suptitle(title, color=TEXT_PRIMARY, fontsize=11)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=DPI)
    return path


def _style(axis: Axes) -> None:
    axis.grid(color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axis.spines[side].set_color(TEXT_SECONDARY)
    axis.tick_params(colors=TEXT_SECONDARY)
    axis.yaxis.label.set_color(TEXT_SECONDARY)
    axis.legend(frameon=False, loc="upper left", labelcolor=TEXT_PRIMARY, fontsize=8)


def plot_official_comparison(monthly: pd.DataFrame, diagnostics: pd.DataFrame, path: Path) -> Path:
    """Plot official monthly curtailment against the raw estimate and its range, and the
    share of high-wind hours that the estimator used for calibration.
    """
    months = pd.to_datetime(monthly.index)
    figure = Figure(figsize=(10, 6.5))
    top, bottom = figure.subplots(2, 1, sharex=True)
    top.fill_between(
        months,
        monthly["raw_low_gwh"],
        monthly["raw_high_gwh"],
        color=SERIES_2,
        alpha=0.25,
        linewidth=0,
        label="Raw estimate range",
    )
    top.plot(
        months,
        monthly["raw_central_gwh"],
        color=SERIES_2,
        linewidth=2,
        marker="o",
        markersize=5,
        label="Raw estimate, central",
    )
    top.plot(
        months,
        monthly["official_total_gwh"],
        color=SERIES_1,
        linewidth=2,
        marker="o",
        markersize=5,
        label="Official e·sios (2202); calibrated series equals it",
    )
    top.set_ylabel("GWh per month")
    bottom.plot(
        months,
        diagnostics.loc[monthly.index, "high_wind_in_calibration_set"],
        color=SERIES_1,
        linewidth=2,
        marker="o",
        markersize=5,
        label="High-wind hours used for calibration",
    )
    bottom.plot(
        months,
        diagnostics.loc[monthly.index, "constrained_fraction"],
        color=SERIES_3,
        linewidth=2,
        marker="o",
        markersize=5,
        label="All hours marked possibly curtailed",
    )
    bottom.set_ylabel("Fraction of hours")
    bottom.set_ylim(0, 1)
    for axis in (top, bottom):
        _style(axis)
    figure.suptitle(
        "Gran Canaria 2025: official monthly curtailment vs the ERA5 estimate",
        color=TEXT_PRIMARY,
        fontsize=11,
    )
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=DPI)
    return path
