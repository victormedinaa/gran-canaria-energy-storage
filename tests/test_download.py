from datetime import date

from gcstorage.download import day_range, download_days, last_good_day
from gcstorage.errors import HttpFetchError, NoValidCurveError


class FakeSource:
    def __init__(self, cached: set[date], invalid: set[date], failing: set[date]) -> None:
        self.cached = set(cached)
        self.invalid = invalid
        self.failing = failing
        self.calls: list[date] = []

    def is_cached(self, day: date) -> bool:
        return day in self.cached

    def fetch(self, day: date) -> None:
        self.calls.append(day)
        if day in self.invalid:
            raise NoValidCurveError(str(day))
        if day in self.failing:
            raise HttpFetchError(str(day))
        self.cached.add(day)


def test_download_is_resumable_and_records_outcomes() -> None:
    days = day_range(date(2025, 1, 1), date(2025, 1, 5))
    source = FakeSource({date(2025, 1, 1)}, {date(2025, 1, 4)}, {date(2025, 1, 5)})
    report = download_days(source, days)
    assert report.skipped == [date(2025, 1, 1)]
    assert report.fetched == [date(2025, 1, 2), date(2025, 1, 3)]
    assert report.invalid == [date(2025, 1, 4)]
    assert report.failed == [date(2025, 1, 5)]
    second = download_days(source, days)
    assert second.fetched == []
    assert len(second.skipped) == 3


def test_day_range_stride() -> None:
    assert day_range(date(2025, 1, 1), date(2025, 1, 10), stride=4) == [
        date(2025, 1, 1),
        date(2025, 1, 5),
        date(2025, 1, 9),
    ]


def test_last_good_day_binary_search() -> None:
    boundary = date(2025, 12, 10)
    calls: list[date] = []

    def is_valid(day: date) -> bool:
        calls.append(day)
        return day <= boundary

    assert last_good_day(is_valid, date(2025, 12, 1), date(2025, 12, 31)) == boundary
    assert len(calls) <= 5
