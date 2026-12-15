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
    """Plot official monthly curtailment against the raw estimate and the capped calibrated
    series, how much of the calibration hit the capacity cap, and the share of high-wind
    hours that the estimator used for calibration.
    """
    months = pd.to_datetime(monthly.index)
    figure = Figure(figsize=(10, 8.5))
    energy, capping, criterion = figure.subplots(3, 1, sharex=True)
    _energy_panel(energy, months, monthly)
    _line(
        capping,
        months,
        monthly["hours_capped"] / monthly["hours_covered"],
        SERIES_2,
        "Hours held at the capacity cap",
    )
    _line(
        capping,
        months,
        monthly["calibrated_residual_gwh"] / monthly["official_total_gwh"],
        SERIES_3,
        "Official total that fits under no cap",
    )
    capping.set_ylabel("Fraction")
    capping.set_ylim(bottom=0)
    high_wind = diagnostics.loc[monthly.index, "high_wind_in_calibration_set"]
    constrained = diagnostics.loc[monthly.index, "constrained_fraction"]
    _line(criterion, months, high_wind, SERIES_1, "High-wind hours used for calibration")
    _line(criterion, months, constrained, SERIES_3, "All hours marked possibly curtailed")
    criterion.set_ylabel("Fraction of hours")
    criterion.set_ylim(0, 1)
    for axis in (energy, capping, criterion):
        _style(axis)
    figure.suptitle(
        f"Gran Canaria {monthly.index[0]} to {monthly.index[-1]}: official monthly "
        "curtailment vs the ERA5 estimate",
        color=TEXT_PRIMARY,
        fontsize=11,
    )
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=DPI)
    return path


def _energy_panel(axis: Axes, months: pd.DatetimeIndex, monthly: pd.DataFrame) -> None:
    axis.fill_between(
        months,
        monthly["raw_low_gwh"],
        monthly["raw_high_gwh"],
        color=SERIES_2,
        alpha=0.25,
        linewidth=0,
        label="Raw estimate range",
    )
    _line(axis, months, monthly["raw_central_gwh"], SERIES_2, "Raw estimate, central")
    _line(axis, months, monthly["official_total_gwh"], SERIES_1, "Official e·sios (2202)")
    axis.plot(
        months,
        monthly["calibrated_gwh"],
        color=SERIES_3,
        linewidth=1.5,
        linestyle="--",
        label="Calibrated under capacity caps",
    )
    axis.set_ylabel("GWh per month")


def _line(axis: Axes, months: pd.DatetimeIndex, values: pd.Series, color: str, label: str) -> None:
    axis.plot(months, values, color=color, linewidth=2, marker="o", markersize=5, label=label)


SERIES_4: Final = "#f2a600"
TANK_COLORS: Final = (TEXT_SECONDARY, SERIES_1, SERIES_2, SERIES_3, SERIES_4)


def plot_spare_capacity(sweep: pd.DataFrame, central_spare: float, path: Path) -> Path:
    """Plot thermal energy displaced against spare-capacity fraction, per tank size.

    One panel per fleet, flat baseline. Solid lines are perfect foresight, dashed lines
    the greedy rule; colour is the tank size in hours of mean production. Displacement
    is zero at zero spare capacity and with no tank, which is where the benefit
    disappears.
    """
    flat = sweep[sweep["baseline"] == "flat"]
    fleets = list(dict.fromkeys(flat["fleet"]))
    figure = Figure(figsize=(10, 5))
    axes = figure.subplots(1, len(fleets), squeeze=False)[0]
    for axis, fleet in zip(axes, fleets, strict=True):
        _spare_panel(axis, flat[flat["fleet"] == fleet], central_spare)
        axis.set_title(f"Fleet: {fleet}", color=TEXT_PRIMARY, fontsize=10, loc="left")
    axes[0].set_ylabel("Thermal energy displaced, GWh over 22 months")
    handles, labels = axes[0].get_legend_handles_labels()
    for axis in axes:
        axis.get_legend().remove()
    figure.legend(
        handles,
        labels,
        loc="lower center",
        ncol=4,
        frameon=False,
        fontsize=8,
        labelcolor=TEXT_PRIMARY,
    )
    figure.suptitle(
        "Scenario study: desalination rescheduling, Jan 2025 to Oct 2026, central shape\n"
        "flat baseline, central specific energy; the 12 h lines lie under the 24 h lines",
        color=TEXT_PRIMARY,
        fontsize=11,
    )
    figure.tight_layout(rect=(0, 0.1, 1, 0.97))
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=DPI)
    return path


def _spare_panel(axis: Axes, sweep: pd.DataFrame, central_spare: float) -> None:
    tanks = sorted(set(sweep["tank_hours"]))
    for color, tank in zip(TANK_COLORS, tanks, strict=False):
        for policy, style in (("perfect", "-"), ("greedy", "--")):
            rows = sweep[(sweep["tank_hours"] == tank) & (sweep["policy"] == policy)]
            rows = rows.sort_values("spare_fraction")
            axis.plot(
                rows["spare_fraction"],
                rows["displaced_gwh"],
                color=color,
                linestyle=style,
                linewidth=2 if policy == "perfect" else 1,
                marker="o" if policy == "perfect" else None,
                markersize=4,
                label=f"{tank:g} h tank, {policy}",
            )
    axis.axvline(central_spare, color=TEXT_SECONDARY, linewidth=1, linestyle=":")
    axis.annotate(
        "benefit disappears: zero at zero spare capacity,\n"
        "and at every spare capacity with no tank",
        xy=(0.0, 0.0),
        xytext=(0.3, 0.08),
        textcoords="axes fraction",
        color=TEXT_SECONDARY,
        fontsize=8,
        arrowprops={"arrowstyle": "->", "color": TEXT_SECONDARY, "linewidth": 0.8},
    )
    axis.set_xlabel("Spare-capacity fraction (dotted: central 0.10, assumed)")
    _style(axis)
