from datetime import UTC, date, datetime

import httpx
import pytest

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, NoValidCurveError, SchemaError
from gcstorage.visiona import VisionaSource, parse_local_timestamp, parse_visiona_body
from tests.helpers import instant_http, visiona_body, visiona_record


def test_parses_records_into_canonical_utc_frame() -> None:
    body = visiona_body(
        [visiona_record("2025-06-15 13:00", dem=371.1, eol=109.7, cc=133.5, fot=49.4)]
    )
    frame = parse_visiona_body(body)
    assert list(frame.columns) == list(col.POWER_COLUMNS)
    assert frame.index[0] == datetime(2025, 6, 15, 12, 0, tzinfo=UTC)
    assert frame.loc[frame.index[0], col.WIND] == pytest.approx(109.7)


def test_autumn_repeated_hour_maps_to_two_utc_hours() -> None:
    first = parse_local_timestamp("2024-10-27 1A:30")
    second = parse_local_timestamp("2024-10-27 1B:30")
    assert first == datetime(2024, 10, 27, 0, 30, tzinfo=UTC)
    assert second == datetime(2024, 10, 27, 1, 30, tzinfo=UTC)


def test_spring_skipped_hour_is_rejected() -> None:
    with pytest.raises(SchemaError, match="does not exist"):
        parse_local_timestamp("2024-03-31 01:30")


def test_no_valida_body_raises_specific_error() -> None:
    with pytest.raises(NoValidCurveError):
        parse_visiona_body("curva GCANARIA5M no valida")


@pytest.mark.parametrize(
    "body",
    [
        '{"valoresHorariosGeneracion": []}',
        "null({not json})",
        'null({"other": []})',
        'null({"valoresHorariosGeneracion": []})',
        'null({"valoresHorariosGeneracion": [{"ts": "2025-06-15 13:00"}]})',
        visiona_body([visiona_record("2025-06-15 13:00", eol="12")]),  # type: ignore[arg-type]
        visiona_body([visiona_record("2025-06-15 25:00")]),
        visiona_body([visiona_record("2025-06-15 13:00"), visiona_record("2025-06-15 13:00")]),
    ],
)
def test_schema_violations_are_rejected(body: str) -> None:
    with pytest.raises(SchemaError):
        parse_visiona_body(body)


def test_fetch_caches_valid_body_and_reads_it_back(tmp_path) -> None:
    body = visiona_body([visiona_record("2025-06-15 00:00"), visiona_record("2025-06-15 00:05")])
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params["fecha"])
        return httpx.Response(200, text=body)

    source = VisionaSource(RawCache(tmp_path), instant_http(handler))
    source.fetch(date(2025, 6, 15))
    assert requested == ["2025-06-15"]
    assert source.is_cached(date(2025, 6, 15))
    assert len(source.observations(date(2025, 6, 15))) == 2


def test_fetch_does_not_cache_invalid_day(tmp_path) -> None:
    source = VisionaSource(
        RawCache(tmp_path),
        instant_http(lambda _: httpx.Response(200, text="curva GCANARIA5M no valida")),
    )
    with pytest.raises(NoValidCurveError):
        source.fetch(date(2025, 12, 15))
    assert not source.is_cached(date(2025, 12, 15))


def test_missing_cache_names_download_command(tmp_path) -> None:
    with pytest.raises(MissingCacheError, match="gcstorage download"):
        VisionaSource(RawCache(tmp_path)).observations(date(2024, 6, 1))
