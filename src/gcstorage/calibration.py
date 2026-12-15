"""Curtailment estimate rescaled to official monthly totals.

The ERA5 estimate gives an hourly shape; e·sios gives monthly totals. Within each month
the calibrated series is the estimate's central hourly series times one factor, chosen so
that the month, annualised to all its hours, equals the official total. If the central
series would need a factor above ``MAX_SHAPE_FACTOR``, it is nearly zero that month and
would pile the whole total onto a few hours, so the high bound supplies the shape
instead. The result
is a zero-width band: its uncertainty is in the hourly distribution, which the monthly
totals cannot constrain.
"""

from dataclasses import dataclass
from typing import Final

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.curtailment import CalibrationError, CurtailmentBand
from gcstorage.errors import CoverageError
from gcstorage.official import MONTH_LABEL, local_month_labels

SHAPE_CENTRAL: Final = "central"
SHAPE_HIGH: Final = "high"
MAX_SHAPE_FACTOR: Final = 10.0


@dataclass(frozen=True)
class MonthlyCalibratedCurtailment:
    """Calibrated hourly curtailment with the factor applied to each month.

    Attributes
    ----------
    calibrated
        Hourly curtailment in MW whose monthly totals match the official ones.
    factors
        Per month: ``hours_covered``, ``hours_in_month``, ``shape`` (``central`` or
        ``high``), ``raw_shape_mwh`` (annualised to the whole month), ``official_mwh``
        and ``factor``.
    """

    calibrated: CurtailmentBand
    factors: pd.DataFrame

    def band(self, index: pd.DatetimeIndex) -> CurtailmentBand:
        """Return the calibrated series on ``index`` as a zero-width band."""
        return self.calibrated.select(index)


def hours_in_month(label: str) -> int:
    """Return the number of hours in a ``YYYY-MM`` month in Atlantic/Canary time."""
    start = pd.Timestamp(f"{label}-01", tz=col.LOCAL_TZ)
    end = start + pd.offsets.MonthBegin(1)
    return int((end - start) / pd.Timedelta(hours=1))


def calibrate_to_monthly(
    raw: CurtailmentBand, official_mwh: pd.Series
) -> MonthlyCalibratedCurtailment:
    """Scale ``raw`` so each month's annualised total equals ``official_mwh``.

    Raises
    ------
    CoverageError
        If a month of ``raw`` has no official value.
    CalibrationError
        If a month has official curtailment but both central and high shapes are zero.
    """
    labels = local_month_labels(pd.DatetimeIndex(raw.central.index))
    pieces, rows = [], []
    for label in sorted(set(labels)):
        if label not in official_mwh.index:
            raise CoverageError(f"no official curtailment for {label}")
        in_month = np.asarray(labels == label)
        scale = hours_in_month(label) / int(in_month.sum())
        shape_name, shape = _shape(raw, in_month, label, float(official_mwh[label]), scale)
        shape_mwh = float(shape.sum()) * scale
        factor = float(official_mwh[label]) / shape_mwh if shape_mwh > 0 else 0.0
        pieces.append(shape * factor)
        rows.append(
            {
                MONTH_LABEL: label,
                "hours_covered": int(in_month.sum()),
                "hours_in_month": hours_in_month(label),
                "shape": shape_name,
                "raw_shape_mwh": shape_mwh,
                "official_mwh": float(official_mwh[label]),
                "factor": factor,
            }
        )
    series = pd.concat(pieces).reindex(raw.central.index)
    calibrated = CurtailmentBand(series, series, series)
    return MonthlyCalibratedCurtailment(calibrated, pd.DataFrame(rows).set_index(MONTH_LABEL))


def _shape(
    raw: CurtailmentBand, in_month: np.ndarray, label: str, official: float, scale: float
) -> tuple[str, pd.Series]:
    central = raw.central[in_month]
    if official == 0 or central.sum() * MAX_SHAPE_FACTOR * scale >= official:
        return SHAPE_CENTRAL, central
    high = raw.high[in_month]
    if high.sum() > 0:
        return SHAPE_HIGH, high
    raise CalibrationError(f"{label}: official curtailment but the estimate is zero all month")
