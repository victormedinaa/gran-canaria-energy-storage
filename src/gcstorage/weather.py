"""ERA5 reanalysis at a few Gran Canaria sites through the Open-Meteo historical archive.

Weather data by Open-Meteo.com (CC BY 4.0), from Copernicus Climate Change Service ERA5
(Hersbach et al. 2020, doi:10.1002/qj.3803). Open-Meteo reports instantaneous wind speed
at the hour and shortwave radiation as the mean over the preceding hour; radiation is
shifted back one hour here so that every value describes the hour that starts at its label,
the same convention as :func:`gcstorage.hourly.to_hourly`.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

import pandas as pd

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, SchemaError
from gcstorage.http import PoliteHttp

ARCHIVE_URL: Final = "https://archive-api.open-meteo.com/v1/archive"
WIND_SPEED: Final = "wind_speed_100m"
SHORTWAVE: Final = "shortwave_radiation"
VARIABLES: Final = (WIND_SPEED, SHORTWAVE)


@dataclass(frozen=True)
class Site:
    """A named point; ERA5 values come from the grid cell that contains it."""

    name: str
    latitude: float
    longitude: float


def parse_archive_body(body: str) -> pd.DataFrame:
    """Parse an Open-Meteo archive response into hourly ``wind_speed_100m`` (m/s) and
    ``shortwave_radiation`` (W/m2, mean over the hour starting at the label).

    Raises
    ------
    SchemaError
        If the units or the structure are not as requested.
    """
    try:
        payload = json.loads(body)
        hourly = payload["hourly"]
        units = payload["hourly_units"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise SchemaError(f"unexpected Open-Meteo body: {type(error).__name__}") from error
    if units.get(WIND_SPEED) != "m/s" or units.get(SHORTWAVE) != "W/m²":
        raise SchemaError(f"unexpected units {units}")
    index = pd.DatetimeIndex(pd.to_datetime(hourly["time"]), name=col.TIME_INDEX)
    frame = pd.DataFrame(
        {name: pd.to_numeric(pd.Series(hourly[name], dtype="object")) for name in VARIABLES}
    ).set_index(index.tz_localize("UTC"))
    frame[SHORTWAVE] = frame[SHORTWAVE].shift(-1)
    return frame.astype("float64")


def year_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """Split the inclusive range ``start`` to ``end`` into calendar-year pieces."""
    return [
        (max(start, date(year, 1, 1)), min(end, date(year, 12, 31)))
        for year in range(start.year, end.year + 1)
    ]


class Era5Archive:
    """ERA5 hourly weather per site, cached in calendar-year pieces."""

    def __init__(self, cache: RawCache, http: PoliteHttp | None = None) -> None:
        self._cache = cache
        self._http = http

    @staticmethod
    def cache_key(site: Site, first: date, last: date) -> str:
        """Return the cache key for one site and one inclusive date range."""
        return f"era5/{site.name}/{first.isoformat()}_{last.isoformat()}.json"

    def fetch(self, site: Site, start: date, end: date) -> None:
        """Download every missing calendar-year piece of ``start`` to ``end`` for ``site``."""
        if self._http is None:
            raise MissingCacheError("this archive was built without an HTTP client")
        for first, last in year_chunks(start, end):
            key = self.cache_key(site, first, last)
            if self._cache.contains(key):
                continue
            body = self._http.get_text(
                ARCHIVE_URL,
                {
                    "latitude": f"{site.latitude:.4f}",
                    "longitude": f"{site.longitude:.4f}",
                    "start_date": first.isoformat(),
                    "end_date": last.isoformat(),
                    "hourly": ",".join(VARIABLES),
                    "models": "era5",
                    "timezone": "GMT",
                    "wind_speed_unit": "ms",
                },
            )
            parse_archive_body(body)
            self._cache.write(key, body)

    def hourly(self, sites: Sequence[Site], start: date, end: date) -> pd.DataFrame:
        """Return the mean over ``sites`` of hourly wind speed and radiation.

        Raises
        ------
        MissingCacheError
            If any piece is missing; the message names the download command.
        """
        per_site = [self._site_range(site, start, end) for site in sites]
        stacked = pd.concat(per_site, keys=range(len(per_site)))
        return stacked.groupby(level=col.TIME_INDEX).mean()

    def _site_range(self, site: Site, start: date, end: date) -> pd.DataFrame:
        frames = []
        for first, last in year_chunks(start, end):
            key = self.cache_key(site, first, last)
            if not self._cache.contains(key):
                raise MissingCacheError(
                    f"no cached ERA5 data for {site.name} {first} to {last} under "
                    f"{self._cache.root}; run `uv run gcstorage download --start {start} "
                    f"--end {end}`"
                )
            frames.append(parse_archive_body(self._cache.read(key)))
        return pd.concat(frames).sort_index()
