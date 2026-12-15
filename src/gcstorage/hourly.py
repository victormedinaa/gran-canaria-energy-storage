"""Aggregation of sub-hourly observations from daily files to a clean hourly series."""

import logging
from collections.abc import Mapping
from datetime import date
from typing import Final

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.errors import SchemaError

logger = logging.getLogger(__name__)

MIN_COVERAGE: Final = 0.8
CONFLICT_TOLERANCE_MW: Final = 0.5
_OWN_DAY: Final = "_own_day"


def deduplicate(frames: Mapping[date, pd.DataFrame]) -> pd.DataFrame:
    """Merge per-day frames whose windows overlap into one series without repeated times.

    When two files contain the same UTC instant, the record from the file whose local
    Atlantic/Canary day contains that instant is kept. Disagreements larger than
    ``CONFLICT_TOLERANCE_MW`` are logged.

    Raises
    ------
    SchemaError
        If no frame is given.
    """
    if not frames:
        raise SchemaError("no frames to aggregate")
    tagged = [_tag_own_day(frame, day) for day, frame in frames.items()]
    merged = pd.concat(tagged).sort_values(by=_OWN_DAY, ascending=False, kind="stable")
    duplicated = merged.index.duplicated(keep=False)
    _log_conflicts(merged.loc[duplicated])
    unique = merged.loc[~merged.index.duplicated(keep="first")].sort_index()
    return unique.drop(columns=_OWN_DAY)


def to_hourly(observations: pd.DataFrame) -> pd.DataFrame:
    """Average sub-hourly power into UTC hours labelled by their start.

    Hours with fewer than ``MIN_COVERAGE`` of the expected samples are set to NaN.

    Returns
    -------
    pandas.DataFrame
        Hourly mean power in MW, which equals energy in MWh per hour.
    """
    step = _native_step(observations.index)
    expected = pd.Timedelta(hours=1) / step
    grouped = observations.resample("1h", label="left", closed="left")
    means = grouped.mean()
    counts = grouped.size()
    means.loc[counts < MIN_COVERAGE * expected] = np.nan
    means.index.name = col.TIME_INDEX
    return means


def local_dates(index: pd.Index) -> np.ndarray:
    """Return the Atlantic/Canary calendar date of every timestamp in a UTC index.

    Raises
    ------
    SchemaError
        If ``index`` is not a tz-aware DatetimeIndex.
    """
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        raise SchemaError("expected a tz-aware DatetimeIndex")
    dates: np.ndarray = np.asarray(index.tz_convert(col.LOCAL_TZ).date)
    return dates


def _tag_own_day(frame: pd.DataFrame, day: date) -> pd.DataFrame:
    return frame.assign(**{_OWN_DAY: local_dates(frame.index) == day})


def _native_step(index: pd.Index) -> pd.Timedelta:
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 2:  # noqa: PLR2004
        raise SchemaError("need a DatetimeIndex with at least two samples")
    return pd.Timedelta(pd.Series(index).diff().dropna().median())


def _log_conflicts(duplicates: pd.DataFrame) -> None:
    if duplicates.empty:
        return
    values = duplicates.drop(columns=_OWN_DAY)
    grouped = values.groupby(level=0)
    spread = (grouped.max() - grouped.min()).max(axis=1)
    conflicts = int((spread > CONFLICT_TOLERANCE_MW).sum())
    if conflicts:
        logger.warning(
            "%d overlapping timestamps disagree by more than %.1f MW",
            conflicts,
            CONFLICT_TOLERANCE_MW,
        )
