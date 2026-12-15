"""Resumable, day-by-day download into a raw cache."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from gcstorage.errors import HttpFetchError, NoValidCurveError, SchemaError
from gcstorage.sources import DownloadableSource

logger = logging.getLogger(__name__)


def day_range(start: date, end: date, stride: int = 1) -> list[date]:
    """Return every ``stride``-th day from ``start`` to ``end`` inclusive."""
    if stride < 1:
        raise ValueError("stride must be at least 1")
    count = (end - start).days + 1
    return [start + timedelta(days=offset) for offset in range(0, count, stride)]


@dataclass
class DownloadReport:
    """Outcome of a download pass."""

    fetched: list[date] = field(default_factory=list)
    skipped: list[date] = field(default_factory=list)
    invalid: list[date] = field(default_factory=list)
    failed: list[date] = field(default_factory=list)


def download_days(source: DownloadableSource, days: Sequence[date]) -> DownloadReport:
    """Fetch every day not yet cached; record invalid and failed days and carry on.

    Re-running with the same days resumes where a previous pass stopped.
    """
    report = DownloadReport()
    for position, day in enumerate(days, start=1):
        if source.is_cached(day):
            report.skipped.append(day)
            continue
        try:
            source.fetch(day)
        except NoValidCurveError:
            report.invalid.append(day)
        except (HttpFetchError, SchemaError) as error:
            logger.error("%s: %s", day, error)
            report.failed.append(day)
        else:
            report.fetched.append(day)
        if position % 50 == 0:
            logger.info("%d/%d days processed", position, len(days))
    return report


def last_good_day(is_valid: Callable[[date], bool], good: date, bad: date) -> date:
    """Binary-search the last valid day, given a known valid and a known invalid day.

    Assumes validity is monotone: every day up to some date is valid, every later day
    is not. Uses about ``log2((bad - good).days)`` calls to ``is_valid``.

    Raises
    ------
    ValueError
        If ``good`` is not before ``bad``.
    """
    if good >= bad:
        raise ValueError("good must be before bad")
    while (bad - good).days > 1:
        middle = good + timedelta(days=(bad - good).days // 2)
        if is_valid(middle):
            good = middle
        else:
            bad = middle
    return good
