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
