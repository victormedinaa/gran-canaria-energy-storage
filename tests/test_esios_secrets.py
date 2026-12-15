import json
import logging
from datetime import date

import httpx
import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import HttpFetchError, MissingCredentialError
from gcstorage.esios import GRAN_CANARIA_GEO_ID, INDICATORS, EsiosSource, parse_indicator_body
from gcstorage.http import RetryPolicy
from gcstorage.secrets import SecretToken
from gcstorage.sources import build_generation_source
from gcstorage.visiona import VisionaSource
from tests.helpers import instant_http

TOKEN = "s3cr3t-token-value-0123456789"


def indicator_body(values: list[tuple[str, float]], geo_id: int = GRAN_CANARIA_GEO_ID) -> str:
    items = [{"value": v, "datetime_utc": t, "geo_id": geo_id} for t, v in values]
    return json.dumps({"indicator": {"values": items}})


def test_token_is_redacted_in_str_and_repr(tmp_path) -> None:
    token = SecretToken(TOKEN)
    assert TOKEN not in str(token)
    assert TOKEN not in repr(token)
    assert TOKEN not in repr(EsiosSource(RawCache(tmp_path), None, token))


def test_missing_token_raises_with_instructions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ESIOS_TOKEN", raising=False)
    with pytest.raises(MissingCredentialError, match=r"\.env\.example"):
        SecretToken.from_env("ESIOS_TOKEN")


def test_token_never_reaches_logs_or_exceptions(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    token = SecretToken(TOKEN)
    seen_headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers["x-api-key"])
        raise httpx.ConnectError(f"failed {request.url} key={TOKEN}", request=request)

    source = EsiosSource(RawCache(tmp_path), instant_http(handler, redact=token.redact), token)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(HttpFetchError) as raised:
        source.fetch(date(2025, 6, 15))
    assert seen_headers[0] == TOKEN
    assert TOKEN not in str(raised.value)
    assert TOKEN not in caplog.text
    assert "***" in caplog.text


def test_build_esios_source_reads_token_from_environment(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESIOS_TOKEN", TOKEN)
    source = build_generation_source(
        [("visiona", date(2019, 1, 1)), ("esios", date(2025, 1, 1))], tmp_path, RetryPolicy()
    )
    assert isinstance(source.route_for(date(2025, 6, 1)), EsiosSource)
    assert isinstance(source.route_for(date(2024, 12, 31)), VisionaSource)


def test_parse_keeps_only_requested_geo_and_rejects_text_values() -> None:
    body = json.dumps(
        {
            "indicator": {
                "values": [
                    {"value": 10.0, "datetime_utc": "2025-06-15T00:00:00Z", "geo_id": 8795},
                    {"value": 99.0, "datetime_utc": "2025-06-15T00:00:00Z", "geo_id": 8797},
                ]
            }
        }
    )
    series = parse_indicator_body(body, GRAN_CANARIA_GEO_ID)
    assert series.tolist() == [10.0]


def test_observations_correct_the_clock_and_select_local_day(tmp_path) -> None:
    cache = RawCache(tmp_path)
    stamps = [
        ("2025-06-14T21:55:00Z", 1.0),
        ("2025-06-14T22:00:00Z", 2.0),
        ("2025-06-15T21:55:00Z", 3.0),
    ]
    for indicator in INDICATORS.values():
        cache.write(EsiosSource.cache_key(indicator, date(2025, 6, 1)), indicator_body(stamps))
    frame = EsiosSource(cache).observations(date(2025, 6, 15))
    assert frame[col.WIND].tolist() == [2.0, 3.0]
    assert frame.index[0] == pd.Timestamp("2025-06-14T23:00:00Z")
    assert list(frame.columns) == list(col.POWER_COLUMNS)
