"""Metadata of e·sios indicators: name, time step and the geographies that carry values.

Used to find which indicators cover Gran Canaria before writing a source for them. Raw
responses are cached like every other download, so a summary can be rebuilt offline.
"""

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date

from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, SchemaError
from gcstorage.esios import ESIOS_URL, esios_headers
from gcstorage.http import PoliteHttp
from gcstorage.secrets import SecretToken


@dataclass(frozen=True)
class IndicatorSummary:
    """What one indicator returned for a date range.

    Attributes
    ----------
    indicator
        e·sios indicator id.
    name
        Indicator name as published.
    granularity
        Names in the ``tiempo`` field, such as ``Cinco minutos`` or ``Mes``.
    geos
        ``geo_id: geo_name`` to number of values in the range.
    first, last
        First and last ``datetime_utc`` in the range, or empty when there are no values.
    """

    indicator: int
    name: str
    granularity: tuple[str, ...]
    geos: dict[str, int]
    first: str
    last: str

    def describe(self) -> str:
        """Return a one-line summary for the command line."""
        geos = ", ".join(f"{geo} ({count})" for geo, count in self.geos.items()) or "no values"
        step = "/".join(self.granularity) or "unknown step"
        return f"{self.indicator} | {self.name} | {step} | {self.first} to {self.last} | {geos}"


def summarise_indicator(body: str) -> IndicatorSummary:
    """Summarise one ``/indicators/{id}`` response.

    Raises
    ------
    SchemaError
        If the body is not the expected JSON structure.
    """
    try:
        indicator = json.loads(body)["indicator"]
        values = indicator["values"]
        geos = Counter(f"{item['geo_id']}: {item['geo_name']}" for item in values)
        times = sorted(str(item["datetime_utc"]) for item in values)
        granularity = tuple(str(step["name"]) for step in indicator.get("tiempo", []))
        return IndicatorSummary(
            int(indicator["id"]),
            str(indicator["name"]),
            granularity,
            dict(geos.most_common()),
            times[0] if times else "",
            times[-1] if times else "",
        )
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise SchemaError(f"unexpected e·sios body: {type(error).__name__}") from error


class IndicatorInfo:
    """Fetch and cache one response per indicator and date range."""

    def __init__(
        self, cache: RawCache, http: PoliteHttp | None = None, token: SecretToken | None = None
    ) -> None:
        self._cache = cache
        self._http = http
        self._token = token

    @staticmethod
    def cache_key(indicator: int, start: date, end: date) -> str:
        """Return the cache key of one indicator response for ``start`` to ``end``."""
        return f"esios_info/{indicator}/{start}_{end}.json"

    def summary(self, indicator: int, start: date, end: date) -> IndicatorSummary:
        """Return the summary of ``indicator`` from ``start`` to ``end`` (UTC days).

        Raises
        ------
        MissingCacheError
            If the response is not cached and no HTTP client and token were given.
        """
        key = self.cache_key(indicator, start, end)
        if not self._cache.contains(key):
            if self._http is None or self._token is None:
                raise MissingCacheError(f"no cached metadata for indicator {indicator}")
            body = self._http.get_text(
                ESIOS_URL.format(indicator=indicator),
                {"start_date": f"{start}T00:00:00Z", "end_date": f"{end}T23:59:59Z"},
                headers=esios_headers(self._token),
            )
            self._cache.write(key, body)
        return summarise_indicator(self._cache.read(key))
