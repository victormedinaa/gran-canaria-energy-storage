"""REE e·sios API source for Gran Canaria generation, read with a token from the environment.

Indicator ids and the Gran Canaria ``geo_id`` (8795) were read from the e·sios indicator
catalogue on 2026-12-15. Real-time generation indicators are average power in MW at a
5-minute step (10-minute in early years). Raw monthly responses are cached per indicator.
"""

import json
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

import pandas as pd

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, SchemaError
from gcstorage.hourly import local_dates
from gcstorage.http import PoliteHttp
from gcstorage.secrets import SecretToken

ESIOS_URL: Final = "https://api.esios.ree.es/indicators/{indicator}"
TOKEN_VARIABLE: Final = "ESIOS_TOKEN"
GRAN_CANARIA_GEO_ID: Final = 8795
INDICATORS: Final[Mapping[str, int]] = {
    col.DEMAND: 1740,
    col.DIESEL_ENGINE: 1743,
    col.GAS_TURBINE: 1744,
    col.WIND: 1745,
    col.COMBINED_CYCLE: 1746,
    col.STEAM_TURBINE: 1747,
    col.SOLAR_PV: 1748,
    col.HYDRO: 1749,
}
CO2_INDICATOR: Final = 10356
_CANARY: Final = ZoneInfo(col.LOCAL_TZ)
CANARY_CLOCK_CORRECTION: Final = pd.Timedelta(hours=1)
FETCH_LEAD: Final = timedelta(hours=2)


def esios_headers(token: SecretToken) -> dict[str, str]:
    """Return the request headers for the e·sios API."""
    return {
        "Accept": "application/json; application/vnd.esios-api-v1+json",
        "x-api-key": token.reveal(),
    }


def parse_indicator_body(body: str, geo_id: int) -> pd.Series:
    """Parse one indicator response into a UTC-indexed series for ``geo_id``.

    Raises
    ------
    SchemaError
        If the body is not the expected JSON structure.
    """
    try:
        payload = json.loads(body)
        values = payload["indicator"]["values"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise SchemaError(f"unexpected e·sios body: {type(error).__name__}") from error
    if not isinstance(values, list):
        raise SchemaError("e·sios values is not a list")
    points: dict[pd.Timestamp, float] = {}
    for item in values:
        if not isinstance(item, dict) or item.get("geo_id") != geo_id:
            continue
        value = item.get("value")
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise SchemaError(f"non-numeric e·sios value {value!r}")
        points[pd.Timestamp(str(item["datetime_utc"]))] = float(value)
    series = pd.Series(points, dtype="float64").sort_index()
    series.index.name = col.TIME_INDEX
    return series


def corrected_clock(series: pd.Series) -> pd.Series:
    """Move e·sios Canary 5-minute values to their true UTC time.

    For the Canary real-time indicators, ``datetime_utc`` is one hour early in every
    season: PV output then peaks near 11:55 UTC instead of solar noon near 13:00 UTC, and
    the series matches the public endpoint exactly once moved one hour later
    (``docs/decisions.md``, section 11). The stamps behave as Canary wall time with a
    Peninsular offset, which is always one hour ahead.
    """
    return series.set_axis(pd.DatetimeIndex(series.index) + CANARY_CLOCK_CORRECTION)


def fetch_window(
    http: PoliteHttp, token: SecretToken, indicator: int, first: date, after: date
) -> str:
    """Return the validated response for Canary-local days ``first`` up to ``after``.

    The window opens ``FETCH_LEAD`` early and closes ``FETCH_LEAD`` late so that the first
    and last local hours survive the clock correction.

    Raises
    ------
    SchemaError
        If the body is not an indicator response.
    """
    start = datetime.combine(first, time(), _CANARY) - FETCH_LEAD
    end = datetime.combine(after, time(), _CANARY) + FETCH_LEAD
    body = http.get_text(
        ESIOS_URL.format(indicator=indicator),
        {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "geo_ids[]": str(GRAN_CANARIA_GEO_ID),
        },
        headers=esios_headers(token),
    )
    parse_indicator_body(body, GRAN_CANARIA_GEO_ID)
    return body


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


class IndicatorMonths:
    """One real-time e·sios indicator for Gran Canaria, cached per Canary-local month.

    Each request starts ``FETCH_LEAD`` before the local month so that the first local hour
    survives the clock correction.
    """

    def __init__(
        self,
        indicator: int,
        cache: RawCache,
        http: PoliteHttp | None = None,
        token: SecretToken | None = None,
    ) -> None:
        self.indicator = indicator
        self._cache = cache
        self._http = http
        self._token = token

    def cache_key(self, month: date) -> str:
        """Return the cache key of the response for ``month``."""
        return EsiosSource.cache_key(self.indicator, month)

    def is_cached(self, month: date) -> bool:
        """Return whether ``month`` is cached."""
        return self._cache.contains(self.cache_key(month))

    def fetch(self, month: date) -> None:
        """Download ``month`` unless cached.

        Raises
        ------
        MissingCacheError
            If no HTTP client and token were given.
        """
        if self.is_cached(month):
            return
        if self._http is None or self._token is None:
            raise MissingCacheError("this source was built without an HTTP client and token")
        body = fetch_window(self._http, self._token, self.indicator, month, _next_month(month))
        self._cache.write(self.cache_key(month), body)

    def series(self, month: date) -> pd.Series:
        """Return the cached ``month`` on corrected UTC time stamps."""
        body = self._cache.read(self.cache_key(month))
        return corrected_clock(parse_indicator_body(body, GRAN_CANARIA_GEO_ID))


class IndicatorDays:
    """One real-time e·sios indicator for Gran Canaria, cached per Canary-local day.

    For indicators too heavy to request a month at a time, such as 10356 (CO2 of
    real-time generation), whose monthly requests time out.
    """

    def __init__(
        self,
        indicator: int,
        cache: RawCache,
        http: PoliteHttp | None = None,
        token: SecretToken | None = None,
    ) -> None:
        self.indicator = indicator
        self._cache = cache
        self._http = http
        self._token = token

    def cache_key(self, day: date) -> str:
        """Return the cache key of the response for ``day``."""
        return f"esios/lead2h/{self.indicator}/daily/{day:%Y-%m-%d}.json"

    def is_cached(self, day: date) -> bool:
        """Return whether ``day`` is cached."""
        return self._cache.contains(self.cache_key(day))

    def fetch(self, day: date) -> None:
        """Download ``day`` unless cached.

        Raises
        ------
        MissingCacheError
            If no HTTP client and token were given.
        """
        if self.is_cached(day):
            return
        if self._http is None or self._token is None:
            raise MissingCacheError("this source was built without an HTTP client and token")
        body = fetch_window(self._http, self._token, self.indicator, day, day + timedelta(1))
        self._cache.write(self.cache_key(day), body)

    def series(self, day: date) -> pd.Series:
        """Return the cached values of the local ``day`` on corrected UTC time stamps."""
        series = corrected_clock(
            parse_indicator_body(self._cache.read(self.cache_key(day)), GRAN_CANARIA_GEO_ID)
        )
        selected: pd.Series = series[local_dates(pd.DatetimeIndex(series.index)) == day]
        return selected


class EsiosSource:
    """Gran Canaria generation by technology from e·sios real-time indicators."""

    name: Final = "esios"

    def __init__(
        self, cache: RawCache, http: PoliteHttp | None = None, token: SecretToken | None = None
    ) -> None:
        self._cache = cache
        self._indicators = {
            name: IndicatorMonths(indicator, cache, http, token)
            for name, indicator in INDICATORS.items()
        }
        self._parsed_months: dict[date, pd.DataFrame] = {}

    @staticmethod
    def cache_key(indicator: int, month: date) -> str:
        """Return the cache key of one indicator-month response.

        The ``lead2h`` segment names the request window, which starts ``FETCH_LEAD`` before
        the local month. Responses cached under the earlier window lack each month's first
        local hour once the clock is corrected, so they are not reused.
        """
        return f"esios/lead2h/{indicator}/{month:%Y-%m}.json"

    def is_cached(self, day: date) -> bool:
        """Return whether every indicator-month covering ``day`` is cached."""
        month = _month_start(day)
        return all(series.is_cached(month) for series in self._indicators.values())

    def fetch(self, day: date) -> None:
        """Download every indicator for the month of ``day`` that is not yet cached."""
        for series in self._indicators.values():
            series.fetch(_month_start(day))

    def observations(self, day: date) -> pd.DataFrame:
        """Return native-resolution power for the local ``day`` from the cache.

        Raises
        ------
        MissingCacheError
            If any indicator-month is missing; the message names the download command.
        """
        if not self.is_cached(day):
            raise MissingCacheError(
                f"no cached e·sios data for {day} under {self._cache.root}; run "
                f"`uv run gcstorage download --start {day} --end {day}` with a config whose "
                f"source for that date is esios"
            )
        frame = self._month_frame(_month_start(day))
        selected: pd.DataFrame = frame.loc[local_dates(frame.index) == day]
        return selected

    def _month_frame(self, month: date) -> pd.DataFrame:
        if month not in self._parsed_months:
            series = {name: source.series(month) for name, source in self._indicators.items()}
            frame = pd.DataFrame(series).fillna({col.HYDRO: 0.0, col.GAS_TURBINE: 0.0})
            self._parsed_months[month] = frame[list(col.POWER_COLUMNS)]
        return self._parsed_months[month]
