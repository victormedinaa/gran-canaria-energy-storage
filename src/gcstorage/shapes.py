"""Interchangeable hourly shapes for spreading official monthly curtailment over hours.

Monthly totals pin the energy but not the hours it fell on, so the hourly distribution is
an assumption. Three shapes share the official totals and the capacity cap of
:func:`gcstorage.calibration.calibrate_to_monthly` and differ only in where they put the
energy:

- ``central``: the ERA5 estimate's central series. If it would need a level above
  ``max_shape_factor`` in a month, it is nearly zero there and would pile the month onto a
  few hours, so the high bound replaces it that month. ``MAX_SHAPE_FACTOR`` is assumed;
  :func:`guard_sensitivity` reports how results move with it.
- ``high``: the estimate's high bound in every month.
- ``neutral``: no weather model. Equal weight on every hour whose thermal output is within
  a margin of its floor and whose wind plus PV output is at least the month's median;
  if a month has no such hour, every hour within the margin of the floor.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.calibration import (
    MWH_PER_GWH,
    MonthlyCalibratedCurtailment,
    ShapeWeights,
    calibrate_to_monthly,
    hours_in_month,
)
from gcstorage.config import ShapeName
from gcstorage.curtailment import CalibrationError, CurtailmentBand
from gcstorage.official import MONTH_LABEL, local_month_labels

SHAPE_NAMES: Final[tuple[ShapeName, ...]] = ("central", "high", "neutral")
MAX_SHAPE_FACTOR: Final = 10.0


@dataclass(frozen=True)
class ShapeInputs:
    """Everything a shape may use, on one UTC index.

    Attributes
    ----------
    raw
        Raw curtailment estimate band in MW.
    official_mwh
        Official curtailment per ``YYYY-MM`` month in MWh.
    observed
        Observed power in MW with the columns of :mod:`gcstorage.columns`.
    thermal_floor_mw
        Thermal floor in MW per hour.
    """

    raw: CurtailmentBand
    official_mwh: pd.Series
    observed: pd.DataFrame
    thermal_floor_mw: pd.Series

    @property
    def month_labels(self) -> pd.Index:
        """Canary-local ``YYYY-MM`` label of every hour."""
        return local_month_labels(pd.DatetimeIndex(self.raw.central.index))


class HourlyShape(Protocol):
    """Hourly weights for spreading each month's official total."""

    def weights(self, inputs: ShapeInputs) -> ShapeWeights:
        """Return non-negative weights on ``inputs.raw.central.index``.

        Raises
        ------
        CalibrationError
            If a month with official curtailment gets no positive weight.
        """
        ...


@dataclass(frozen=True)
class CentralShape:
    """The central estimate, replaced by the high bound in months it cannot carry."""

    max_shape_factor: float = MAX_SHAPE_FACTOR

    def weights(self, inputs: ShapeInputs) -> ShapeWeights:
        """Return the central series, or the high series in months over the guard."""
        labels = inputs.month_labels
        weights = inputs.raw.central.copy()
        used: dict[str, str] = {}
        for label in sorted(set(labels)):
            in_month = np.asarray(labels == label)
            scale = hours_in_month(label) / int(in_month.sum())
            official = float(inputs.official_mwh.get(label, 0.0))
            central = float(inputs.raw.central[in_month].sum()) * scale
            if official == 0 or central * self.max_shape_factor >= official:
                used[label] = "central"
                continue
            if inputs.raw.high[in_month].sum() <= 0:
                raise CalibrationError(f"{label}: official curtailment but the estimate is zero")
            weights[in_month] = inputs.raw.high[in_month]
            used[label] = "high"
        return ShapeWeights(weights, used)


@dataclass(frozen=True)
class HighShape:
    """The estimate's high bound in every month."""

    def weights(self, inputs: ShapeInputs) -> ShapeWeights:
        """Return the high series."""
        return ShapeWeights(inputs.raw.high.copy(), dict.fromkeys(inputs.month_labels, "high"))


@dataclass(frozen=True)
class NeutralShape:
    """Equal weight on high-renewable hours with thermal output at its floor.

    Attributes
    ----------
    margin_mw
        Thermal output up to ``floor + margin_mw`` counts as at the floor.
    """

    margin_mw: float

    def weights(self, inputs: ShapeInputs) -> ShapeWeights:
        """Return 1 on eligible hours and 0 elsewhere."""
        labels = inputs.month_labels
        thermal = inputs.observed[list(col.THERMAL)].sum(axis=1)
        renewable = inputs.observed[list(col.VARIABLE_RENEWABLE)].sum(axis=1)
        at_floor = thermal <= inputs.thermal_floor_mw + self.margin_mw
        median = renewable.groupby(labels.to_numpy()).transform("median")
        eligible = at_floor & (renewable >= median)
        weights = pd.Series(0.0, index=renewable.index)
        for label in sorted(set(labels)):
            in_month = np.asarray(labels == label)
            chosen = eligible[in_month] if eligible[in_month].any() else at_floor[in_month]
            weights[in_month] = chosen.astype(float)
        return ShapeWeights(weights, dict.fromkeys(labels, "neutral"))


def build_shape(name: ShapeName, margin_mw: float) -> HourlyShape:
    """Return the shape registered under ``name``; ``margin_mw`` serves the neutral one."""
    builders: Mapping[ShapeName, Callable[[], HourlyShape]] = {
        "central": CentralShape,
        "high": HighShape,
        "neutral": lambda: NeutralShape(margin_mw),
    }
    return builders[name]()


def calibrate_shape(
    shape: HourlyShape, inputs: ShapeInputs, headroom_mw: pd.Series
) -> MonthlyCalibratedCurtailment:
    """Calibrate ``shape`` to the official totals in ``inputs`` under ``headroom_mw``."""
    return calibrate_to_monthly(shape.weights(inputs), inputs.official_mwh, headroom_mw)


def guard_sensitivity(
    inputs: ShapeInputs, headroom_mw: pd.Series, guards: Sequence[float]
) -> pd.DataFrame:
    """Calibrate the central shape once per guard value and summarise each run.

    Columns per guard: ``months_high_shape``, ``calibrated_gwh``, ``residual_gwh``,
    ``hours_capped``, ``hours_with_curtailment`` and ``peak_mw``, over the whole index.
    """
    rows = [
        _summary(calibrate_shape(CentralShape(guard), inputs, headroom_mw), guard)
        for guard in guards
    ]
    return pd.DataFrame(rows).set_index("max_shape_factor")


def shape_summary(results: Mapping[str, MonthlyCalibratedCurtailment]) -> pd.DataFrame:
    """Per shape and month: ``placed_mwh``, ``residual_mwh``, ``hours_capped`` and
    ``hours_with_curtailment``.
    """
    frames = []
    for name, result in results.items():
        series = result.calibrated.central
        active = series.gt(0).groupby(local_month_labels(pd.DatetimeIndex(series.index))).sum()
        frame = result.factors[["placed_mwh", "residual_mwh", "hours_capped"]].copy()
        frame["hours_with_curtailment"] = active.reindex(frame.index)
        frames.append(frame.assign(shape=name).set_index("shape", append=True))
    return pd.concat(frames).reorder_levels(["shape", MONTH_LABEL]).sort_index()


def _summary(result: MonthlyCalibratedCurtailment, guard: float) -> dict[str, float | int]:
    factors, series = result.factors, result.calibrated.central
    return {
        "max_shape_factor": guard,
        "months_high_shape": int((factors["shape"] == "high").sum()),
        "calibrated_gwh": float(factors["placed_mwh"].sum()) / MWH_PER_GWH,
        "residual_gwh": float(factors["residual_mwh"].sum()) / MWH_PER_GWH,
        "hours_capped": int(factors["hours_capped"].sum()),
        "hours_with_curtailment": int((series > 0).sum()),
        "peak_mw": float(series.max()),
    }
