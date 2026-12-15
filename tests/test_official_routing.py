import json
from datetime import date

import httpx
import pandas as pd
import pytest

from gcstorage.cache import RawCache
from gcstorage.errors import CoverageError, MissingCacheError
from gcstorage.esios import GRAN_CANARIA_GEO_ID
from gcstorage.official import OFFICIAL_INDICATORS, OfficialCurtailmentArchive
from gcstorage.secrets import SecretToken
from gcstorage.sources import DateRoutedSource, SourceRoute
from tests.helpers import instant_http


def monthly_body(values: list[tuple[str, float]]) -> str:
    items = [
        {"value": v, "datetime_utc": t, "geo_id": geo}
        for t, v in values
        for geo in (GRAN_CANARIA_GEO_ID, 8797)
    ]
    return json.dumps({"indicator": {"values": items}})


def test_official_monthly_labels_months_in_madrid_time(tmp_path) -> None:
    body = monthly_body([("2024-12-31T23:00:00Z", 10.0), ("2025-01-31T23:00:00Z", 20.0)])
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(200, text=body)

    token = SecretToken("token-for-test")
    archive = OfficialCurtailmentArchive(RawCache(tmp_path), instant_http(handler), token)
    archive.fetch(2025)
    archive.fetch(2025)
    frame = archive.monthly(2025)
    assert len(requested) == len(OFFICIAL_INDICATORS)
    assert frame.index.tolist() == ["2025-01", "2025-02"]
    assert frame["total_mwh"].tolist() == [10.0, 20.0]


def test_official_missing_cache_names_download_command(tmp_path) -> None:
    with pytest.raises(MissingCacheError, match="--only official"):
        OfficialCurtailmentArchive(RawCache(tmp_path)).monthly(2025)


class StubSource:
    def __init__(self, label: str) -> None:
        self.label = label
        self.fetched: list[date] = []

    def observations(self, day: date) -> pd.DataFrame:
        return pd.DataFrame({"origin": [self.label]})

    def is_cached(self, day: date) -> bool:
        return False

    def fetch(self, day: date) -> None:
        self.fetched.append(day)


def test_routed_source_sends_each_day_to_its_route() -> None:
    public, esios = StubSource("public"), StubSource("esios")
    routed = DateRoutedSource(
        [SourceRoute(date(2025, 1, 1), esios), SourceRoute(date(2019, 1, 1), public)]
    )
    assert routed.observations(date(2024, 12, 31))["origin"].item() == "public"
    assert routed.observations(date(2025, 1, 1))["origin"].item() == "esios"
    routed.fetch(date(2025, 3, 1))
    assert esios.fetched == [date(2025, 3, 1)]
    with pytest.raises(CoverageError):
        routed.observations(date(2018, 12, 31))
