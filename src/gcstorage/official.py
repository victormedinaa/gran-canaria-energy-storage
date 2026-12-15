"""Official monthly curtailment for Gran Canaria from e·sios.

e·sios publishes "Energía Renovable No Integrable por restricciones técnicas en tiempo
real" (ERNI) for the non-peninsular systems in three indicators: 2200 for technical
restrictions (RTT), 2201 for balance and 2202 for their total. Values are monthly energy;
the indicator metadata names the magnitude "Energía" without a unit, and the values are
read as MWh (see ``docs/decisions.md``). Months are labelled by the indicator's own
local time, Europe/Madrid.
"""

from collections.abc import Mapping
from datetime import datetime, time
from typing import Final
from zoneinfo import ZoneInfo

import pandas as pd

from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError
from gcstorage.esios import ESIOS_URL, GRAN_CANARIA_GEO_ID, esios_headers, parse_indicator_body
from gcstorage.http import PoliteHttp
from gcstorage.secrets import SecretToken

OFFICIAL_INDICATORS: Final[Mapping[str, int]] = {
    "rtt_mwh": 2200,
    "balance_mwh": 2201,
    "total_mwh": 2202,
}
ESIOS_LOCAL_TZ: Final = ZoneInfo("Europe/Madrid")
MONTH_LABEL: Final = "month"


class OfficialCurtailmentArchive:
    """Monthly ERNI indicators for Gran Canaria, cached per indicator and year."""

    def __init__(
        self, cache: RawCache, http: PoliteHttp | None = None, token: SecretToken | None = None
    ) -> None:
        self._cache = cache
        self._http = http
        self._token = token

    @staticmethod
    def cache_key(indicator: int, year: int) -> str:
        """Return the cache key for one indicator-year response."""
        return f"esios_erni/{indicator}/{year}.json"

    def fetch(self, year: int) -> None:
        """Download the three indicators for ``year`` unless cached."""
        if self._http is None or self._token is None:
            raise MissingCacheError("this archive was built without an HTTP client and token")
        start = datetime.combine(pd.Timestamp(year, 1, 1).date(), time(), ESIOS_LOCAL_TZ)
        end = datetime.combine(pd.Timestamp(year, 12, 31).date(), time(23, 59), ESIOS_LOCAL_TZ)
        for indicator in OFFICIAL_INDICATORS.values():
            key = self.cache_key(indicator, year)
            if self._cache.contains(key):
                continue
            body = self._http.get_text(
                ESIOS_URL.format(indicator=indicator),
                {
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "geo_ids[]": str(GRAN_CANARIA_GEO_ID),
                },
                headers=esios_headers(self._token),
            )
            parse_indicator_body(body, GRAN_CANARIA_GEO_ID)
            self._cache.write(key, body)

    def monthly(self, year: int) -> pd.DataFrame:
        """Return ``rtt_mwh``, ``balance_mwh`` and ``total_mwh`` indexed by ``YYYY-MM``.

        Raises
        ------
        MissingCacheError
            If an indicator-year is missing; the message names the download command.
        """
        columns = {}
        for name, indicator in OFFICIAL_INDICATORS.items():
            key = self.cache_key(indicator, year)
            if not self._cache.contains(key):
                raise MissingCacheError(
                    f"no cached official curtailment for {year} under {self._cache.root}; "
                    f"run `uv run gcstorage download --only official --start {year}-01-01 "
                    f"--end {year}-12-31`"
                )
            series = parse_indicator_body(self._cache.read(key), GRAN_CANARIA_GEO_ID)
            series.index = month_labels(pd.DatetimeIndex(series.index))
            columns[name] = series
        frame = pd.DataFrame(columns)
        frame.index.name = MONTH_LABEL
        return frame


def month_labels(index: pd.DatetimeIndex) -> pd.Index:
    """Return the Europe/Madrid ``YYYY-MM`` label of every UTC timestamp."""
    labels: list[str] = list(index.tz_convert(ESIOS_LOCAL_TZ).strftime("%Y-%m"))
    return pd.Index(labels, name=MONTH_LABEL)
