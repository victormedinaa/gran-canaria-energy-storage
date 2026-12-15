import json
import logging
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import pytest
import yaml

from gcstorage import cli
from gcstorage.cache import RawCache
from gcstorage.download import download_days
from gcstorage.esios import CO2_INDICATOR, GRAN_CANARIA_GEO_ID, IndicatorDays
from gcstorage.secrets import SecretToken
from tests.helpers import instant_http

TOKEN = "s3cr3t-token-value-0123456789"
REPO_ROOT = Path(__file__).resolve().parents[1]


def co2_body(request: httpx.Request) -> httpx.Response:
    stamps = [
        ("2025-07-01T21:55:00Z", 1.0),
        ("2025-07-01T22:00:00Z", 2.0),
        ("2025-07-02T21:55:00Z", 3.0),
        ("2025-07-02T22:00:00Z", 4.0),
    ]
    items = [{"value": v, "datetime_utc": t, "geo_id": GRAN_CANARIA_GEO_ID} for t, v in stamps]
    items.append({"value": 9.0, "datetime_utc": "2025-07-02T00:00:00Z", "geo_id": 8741})
    return httpx.Response(200, text=json.dumps({"indicator": {"values": items}}))


def test_daily_requests_open_two_hours_early_and_resume(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return co2_body(request)

    token = SecretToken(TOKEN)
    source = IndicatorDays(CO2_INDICATOR, RawCache(tmp_path), instant_http(handler), token)
    days = [date(2025, 7, 2), date(2025, 7, 3)]
    first = download_days(source, days)
    again = download_days(source, days)
    assert first.fetched == days
    assert again.skipped == days
    assert len(requests) == 2
    params = requests[0].url.params
    assert requests[0].url.path == f"/indicators/{CO2_INDICATOR}"
    assert params["start_date"] == "2025-07-01T22:00:00+01:00"
    assert params["end_date"] == "2025-07-03T02:00:00+01:00"
    assert params["geo_ids[]"] == str(GRAN_CANARIA_GEO_ID)
    assert requests[0].headers["x-api-key"] == TOKEN


def test_series_moves_the_clock_one_hour_and_keeps_the_local_day(tmp_path: Path) -> None:
    token = SecretToken(TOKEN)
    source = IndicatorDays(CO2_INDICATOR, RawCache(tmp_path), instant_http(co2_body), token)
    source.fetch(date(2025, 7, 2))
    series = source.series(date(2025, 7, 2))
    assert list(series) == [2.0, 3.0]
    assert series.index[0] == pd.Timestamp("2025-07-01T23:00:00Z")


def test_server_errors_are_reported_as_failed_days_without_the_token(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(504, text=f"gateway timeout for key={TOKEN}")

    token = SecretToken(TOKEN)
    http = instant_http(handler, redact=token.redact)
    source = IndicatorDays(CO2_INDICATOR, RawCache(tmp_path), http, token)
    caplog.set_level(logging.DEBUG)
    report = download_days(source, [date(2025, 7, 2)])
    assert report.failed == [date(2025, 7, 2)]
    assert not source.is_cached(date(2025, 7, 2))
    assert TOKEN not in caplog.text


def test_download_only_co2_caches_each_day_of_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = yaml.safe_load((REPO_ROOT / "configs" / "headline.yaml").read_text())
    config["data"]["cache_dir"] = str(tmp_path / "cache")
    path = tmp_path / "headline.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setenv("ESIOS_TOKEN", TOKEN)
    monkeypatch.setattr(cli, "build_http", lambda policy, token=None: instant_http(co2_body))
    argv = ["download", "--config", str(path), "--only", "co2"]
    assert cli.main([*argv, "--start", "2025-07-02", "--end", "2025-07-04"]) == 0
    source = IndicatorDays(CO2_INDICATOR, RawCache(tmp_path / "cache"))
    cached = [day for day in (1, 2, 3, 4, 5) if source.is_cached(date(2025, 7, day))]
    assert cached == [2, 3, 4]
