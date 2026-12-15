"""REE visiona Canary service: request, raw cache and parsing of the GCANARIA5M curve.

The service (``demandaGeneracionCanarias``) is undocumented. Each daily response is a
JSONP-like body ``null({...})`` holding 5-minute records from 20:00 on the previous local
day to about 02:00 on the next one, so consecutive days overlap. Timestamps are local
Atlantic/Canary wall time; the repeated hour on the autumn DST change is written ``1A``
(first pass, WEST) and ``1B`` (second pass, WET), and the skipped hour in spring is absent.
"""

import json
import logging
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Final
from zoneinfo import ZoneInfo

import pandas as pd

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, NoValidCurveError, SchemaError
from gcstorage.http import PoliteHttp

logger = logging.getLogger(__name__)

VISIONA_URL: Final = (
    "https://demanda.ree.es/WSvisionaMovilesCanariasRest/resources/demandaGeneracionCanarias"
)
CURVE: Final = "GCANARIA5M"
RECORDS_KEY: Final = "valoresHorariosGeneracion"
FIELD_MAP: Final[Mapping[str, str]] = {
    "dem": col.DEMAND,
    "die": col.DIESEL_ENGINE,
    "gas": col.GAS_TURBINE,
    "cc": col.COMBINED_CYCLE,
    "vap": col.STEAM_TURBINE,
    "eol": col.WIND,
    "fot": col.SOLAR_PV,
    "hid": col.HYDRO,
}
UNDEFINED_FIELDS: Final = ("conb", "turb", "gnhd", "efl", "etlg")
_TS_PATTERN: Final = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}|\d[AB]):(\d{2})$")
_NO_VALID_PATTERN: Final = re.compile(r"curva\s+\S+\s+no\s+valida", re.IGNORECASE)
_CANARY: Final = ZoneInfo(col.LOCAL_TZ)


def parse_visiona_body(body: str) -> pd.DataFrame:
    """Parse one daily response into a frame of 5-minute average power.

    Returns
    -------
    pandas.DataFrame
        Index ``time_utc`` (tz-aware UTC, start of each 5-minute interval, as published),
        columns :data:`gcstorage.columns.POWER_COLUMNS` in MW.

    Raises
    ------
    NoValidCurveError
        If the body is the service's ``curva ... no valida`` message.
    SchemaError
        If the wrapper, keys, timestamps or value types are not as expected.
    """
    records = _records(body)
    rows = [_parse_record(record) for record in records]
    frame = pd.DataFrame(rows).set_index(col.TIME_INDEX).sort_index()
    if frame.index.has_duplicates:
        raise SchemaError("duplicate timestamps inside one response")
    return frame[list(col.POWER_COLUMNS)]


def parse_local_timestamp(text: str) -> datetime:
    """Convert a visiona local timestamp, including ``1A``/``1B`` DST hours, to UTC.

    Raises
    ------
    SchemaError
        If the text is malformed or names a wall time skipped by the spring DST change.
    """
    match = _TS_PATTERN.match(text)
    if match is None:
        raise SchemaError(f"unexpected timestamp {text!r}")
    day_text, hour_text, minute_text = match.groups()
    fold = 1 if hour_text.endswith("B") else 0
    hour = int(hour_text.rstrip("AB"))
    try:
        naive = datetime.fromisoformat(f"{day_text}T{hour:02d}:{minute_text}")
    except ValueError as error:
        raise SchemaError(f"unexpected timestamp {text!r}") from error
    local = naive.replace(tzinfo=_CANARY, fold=fold)
    as_utc = local.astimezone(UTC)
    if as_utc.astimezone(_CANARY).replace(tzinfo=None) != naive:
        raise SchemaError(f"timestamp {text!r} does not exist in {col.LOCAL_TZ}")
    return as_utc


def _records(body: str) -> list[dict[str, object]]:
    text = body.strip()
    if _NO_VALID_PATTERN.search(text):
        raise NoValidCurveError(text[:80])
    if not (text.startswith("null(") and text.endswith(")")):
        raise SchemaError("body is not wrapped in null(...)")
    try:
        payload = json.loads(text[len("null(") : -1])
    except json.JSONDecodeError as error:
        raise SchemaError(f"invalid JSON: {error}") from error
    if not isinstance(payload, dict) or not isinstance(payload.get(RECORDS_KEY), list):
        raise SchemaError(f"missing list {RECORDS_KEY!r}")
    records: list[dict[str, object]] = payload[RECORDS_KEY]
    if not records:
        raise SchemaError("empty record list")
    return records


def _parse_record(record: object) -> dict[str, object]:
    if not isinstance(record, dict):
        raise SchemaError("record is not an object")
    missing = {"ts", *FIELD_MAP} - record.keys()
    if missing:
        raise SchemaError(f"record lacks fields {sorted(missing)}")
    timestamp = record["ts"]
    if not isinstance(timestamp, str):
        raise SchemaError("ts is not a string")
    row: dict[str, object] = {col.TIME_INDEX: parse_local_timestamp(timestamp)}
    for field, name in FIELD_MAP.items():
        row[name] = _power_value(record[field], field)
    return row


def _power_value(value: object, field: str) -> float:
    if value is None:
        return float("nan")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SchemaError(f"field {field!r} is not numeric: {value!r}")
    return float(value)


class VisionaSource:
    """Gran Canaria 5-minute generation from the REE visiona service, through a raw cache."""

    name: Final = "visiona"

    def __init__(self, cache: RawCache, http: PoliteHttp | None = None) -> None:
        self._cache = cache
        self._http = http

    @staticmethod
    def cache_key(day: date) -> str:
        """Return the cache key of the raw body for ``day``."""
        return f"visiona/{CURVE}/{day.isoformat()}.txt"

    def is_cached(self, day: date) -> bool:
        """Return whether the raw body for ``day`` is cached."""
        return self._cache.contains(self.cache_key(day))

    def fetch(self, day: date) -> None:
        """Download the raw body for ``day`` into the cache, after checking it parses.

        Raises
        ------
        NoValidCurveError
            If the service has no valid curve for ``day``; nothing is cached.
        SchemaError
            If the body does not parse; nothing is cached.
        """
        if self._http is None:
            raise MissingCacheError("this source was built without an HTTP client")
        body = self._http.get_text(VISIONA_URL, {"curva": CURVE, "fecha": day.isoformat()})
        parse_visiona_body(body)
        self._cache.write(self.cache_key(day), body)

    def observations(self, day: date) -> pd.DataFrame:
        """Return the parsed 5-minute frame for ``day`` from the cache.

        Raises
        ------
        MissingCacheError
            If ``day`` is not cached; the message names the download command.
        """
        key = self.cache_key(day)
        if not self._cache.contains(key):
            raise MissingCacheError(
                f"no cached visiona data for {day} under {self._cache.root}; run "
                f"`uv run gcstorage download --start {day} --end {day}`"
            )
        return parse_visiona_body(self._cache.read(key))
