"""Curtailment estimate rescaled to official monthly totals under a capacity cap.

The ERA5 estimate gives an hourly shape; e·sios gives monthly totals. Within each month the
calibrated series is the estimate's hourly shape times one level, chosen so that the month,
annualised to all its hours, equals the official total. No hour may exceed its headroom,
the estimated wind plus PV capacity minus the observed wind plus PV output: an hour that
would exceed it is held at the cap and its excess goes to the month's other hours in
proportion to the shape (:func:`fill_under_caps`). Energy that fits under no cap is reported
as a residual instead of being placed.

If the central shape would need a level above ``max_shape_factor``, it is nearly zero that
month and would pile the whole total onto a few hours, so the high bound supplies the shape
instead. ``MAX_SHAPE_FACTOR`` is an assumed value; :func:`guard_sensitivity` reports how the
result moves with it. The result is a zero-width band: its uncertainty is in the hourly
distribution, which the monthly totals cannot constrain.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.curtailment import CalibrationError, CurtailmentBand, EstimationInputs
from gcstorage.errors import CoverageError
from gcstorage.official import MONTH_LABEL, local_month_labels

SHAPE_CENTRAL: Final = "central"
SHAPE_HIGH: Final = "high"
MAX_SHAPE_FACTOR: Final = 10.0
MWH_PER_GWH: Final = 1000.0
ROUNDING_MWH: Final = 1e-9


@dataclass(frozen=True)
class MonthlyCalibratedCurtailment:
    """Calibrated hourly curtailment with the level applied to each month.

    Attributes
    ----------
    calibrated
        Hourly curtailment in MW, never above the hour's headroom. Each month's annualised
        total equals the official one minus ``residual_mwh``.
    factors
        Per month: ``hours_covered``, ``hours_in_month``, ``shape`` (``central`` or
        ``high``), ``raw_shape_mwh``, ``official_mwh``, ``factor`` (the level applied to
        uncapped hours), ``placed_mwh``, ``residual_mwh`` and ``hours_capped``. Energies are
        annualised to the whole month.
    """

    calibrated: CurtailmentBand
    factors: pd.DataFrame

    def band(self, index: pd.DatetimeIndex) -> CurtailmentBand:
        """Return the calibrated series on ``index`` as a zero-width band."""
        return self.calibrated.select(index)


@dataclass(frozen=True)
class CappedFill:
    """Result of :func:`fill_under_caps`.

    Attributes
    ----------
    values
        Energy per hour, shape ``(hours,)``.
    level
        Multiplier applied to the shape on hours below their cap; NaN when every
        positive-shape hour is at its cap.
    residual
        Part of the total that no hour could take.
    hours_capped
        Hours held at their cap.
    """

    values: np.ndarray
    level: float
    residual: float
    hours_capped: int


def fill_under_caps(shape: np.ndarray, caps: np.ndarray, total: float) -> CappedFill:
    """Distribute ``total`` over hours in proportion to ``shape`` without exceeding ``caps``.

    Water filling: hours whose proportional share exceeds their cap are fixed at the cap and
    the rest of the total is spread again over the remaining hours, until no hour exceeds
    its cap; overshoots below ``ROUNDING_MWH`` count as rounding and are clipped. Hours with
    zero shape receive nothing. The values sum to ``total`` whenever the
    caps of the positive-shape hours allow it; otherwise every such hour is at its cap and
    the difference is the residual.

    Raises
    ------
    ValueError
        If the arrays differ in length or any of ``shape``, ``caps`` or ``total`` is
        negative.
    """
    if shape.shape != caps.shape:
        raise ValueError("shape and caps must have the same length")
    if (shape < 0).any() or (caps < 0).any() or total < 0:
        raise ValueError("shape, caps and total must be non-negative")
    capped = np.zeros(shape.shape, dtype=bool)
    while True:
        active = (shape > 0) & ~capped
        weight = float(shape[active].sum())
        level = (total - float(caps[capped].sum())) / weight if weight > 0 else np.nan
        values = np.where(capped, caps, np.where(active, shape * level, 0.0))
        over = active & (values > caps + ROUNDING_MWH)
        if not over.any():
            placed = np.minimum(values, caps)
            residual = max(total - float(placed.sum()), 0.0)
            return CappedFill(placed, level, residual, int(capped.sum()))
        capped |= over


def renewable_headroom(inputs: EstimationInputs) -> pd.Series:
    """Return wind plus PV capacity minus observed wind plus PV output, floored at 0 MW."""
    capacity = inputs.capacity[list(col.VARIABLE_RENEWABLE)].sum(axis=1)
    renewable = inputs.observed[list(col.VARIABLE_RENEWABLE)].sum(axis=1)
    return (capacity - renewable).clip(lower=0.0)


def hours_in_month(label: str) -> int:
    """Return the number of hours in a ``YYYY-MM`` month in Atlantic/Canary time."""
    start = pd.Timestamp(f"{label}-01", tz=col.LOCAL_TZ)
    end = start + pd.offsets.MonthBegin(1)
    return int((end - start) / pd.Timedelta(hours=1))


def calibrate_to_monthly(
    raw: CurtailmentBand,
    official_mwh: pd.Series,
    headroom_mw: pd.Series,
    max_shape_factor: float = MAX_SHAPE_FACTOR,
) -> MonthlyCalibratedCurtailment:
    """Scale ``raw`` so each month's annualised total equals ``official_mwh`` under caps.

    Parameters
    ----------
    raw
        Hourly curtailment estimate in MW.
    official_mwh
        Official curtailment per ``YYYY-MM`` month in MWh.
    headroom_mw
        Most curtailment each hour can hold, in MW, on at least the index of ``raw``.
    max_shape_factor
        Largest level the central shape may take before the high shape replaces it.

    Raises
    ------
    CoverageError
        If a month of ``raw`` has no official value or an hour has no headroom.
    CalibrationError
        If a month has official curtailment but both central and high shapes are zero.
    """
    index = pd.DatetimeIndex(raw.central.index)
    caps = headroom_mw.reindex(index)
    if caps.isna().any():
        raise CoverageError("headroom is missing for some hours of the estimate")
    labels = local_month_labels(index)
    pieces, rows = [], []
    for label in sorted(set(labels)):
        if label not in official_mwh.index:
            raise CoverageError(f"no official curtailment for {label}")
        in_month = np.asarray(labels == label)
        piece, row = _calibrate_month(
            raw, in_month, caps[in_month], (label, float(official_mwh[label])), max_shape_factor
        )
        pieces.append(piece)
        rows.append(row)
    series = pd.concat(pieces).reindex(index)
    calibrated = CurtailmentBand(series, series, series)
    return MonthlyCalibratedCurtailment(calibrated, pd.DataFrame(rows).set_index(MONTH_LABEL))


def _calibrate_month(
    raw: CurtailmentBand,
    in_month: np.ndarray,
    caps: pd.Series,
    official: tuple[str, float],
    max_shape_factor: float,
) -> tuple[pd.Series, dict[str, object]]:
    label, official_mwh = official
    covered = int(in_month.sum())
    scale = hours_in_month(label) / covered
    shape_name, shape = _shape(raw, in_month, official, scale, max_shape_factor)
    fill = fill_under_caps(shape.to_numpy(float), caps.to_numpy(float), official_mwh / scale)
    row: dict[str, object] = {
        MONTH_LABEL: label,
        "hours_covered": covered,
        "hours_in_month": hours_in_month(label),
        "shape": shape_name,
        "raw_shape_mwh": float(shape.sum()) * scale,
        "official_mwh": official_mwh,
        "factor": fill.level,
        "placed_mwh": float(fill.values.sum()) * scale,
        "residual_mwh": fill.residual * scale,
        "hours_capped": fill.hours_capped,
    }
    return pd.Series(fill.values, index=shape.index), row


def _shape(
    raw: CurtailmentBand,
    in_month: np.ndarray,
    official: tuple[str, float],
    scale: float,
    max_shape_factor: float,
) -> tuple[str, pd.Series]:
    label, official_mwh = official
    central = raw.central[in_month]
    if official_mwh == 0 or central.sum() * max_shape_factor * scale >= official_mwh:
        return SHAPE_CENTRAL, central
    high = raw.high[in_month]
    if high.sum() > 0:
        return SHAPE_HIGH, high
    raise CalibrationError(f"{label}: official curtailment but the estimate is zero all month")


def guard_sensitivity(
    raw: CurtailmentBand,
    official_mwh: pd.Series,
    headroom_mw: pd.Series,
    guards: Sequence[float],
) -> pd.DataFrame:
    """Calibrate once per ``max_shape_factor`` in ``guards`` and summarise each run.

    Columns per guard: ``months_high_shape``, ``calibrated_gwh``, ``residual_gwh``,
    ``hours_capped``, ``hours_with_curtailment`` and ``peak_mw``, over the whole index.
    """
    rows = []
    for guard in guards:
        result = calibrate_to_monthly(raw, official_mwh, headroom_mw, guard)
        factors, series = result.factors, result.calibrated.central
        rows.append(
            {
                "max_shape_factor": guard,
                "months_high_shape": int((factors["shape"] == SHAPE_HIGH).sum()),
                "calibrated_gwh": float(factors["placed_mwh"].sum()) / MWH_PER_GWH,
                "residual_gwh": float(factors["residual_mwh"].sum()) / MWH_PER_GWH,
                "hours_capped": int(factors["hours_capped"].sum()),
                "hours_with_curtailment": int((series > 0).sum()),
                "peak_mw": float(series.max()),
            }
        )
    return pd.DataFrame(rows).set_index("max_shape_factor")
