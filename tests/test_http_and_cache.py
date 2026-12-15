import httpx
import pytest

from gcstorage.cache import RawCache
from gcstorage.errors import CacheCorruptError, HttpFetchError
from tests.helpers import instant_http


def test_retries_transient_status_then_succeeds() -> None:
    statuses = iter([503, 429, 200])
    sleeps: list[float] = []
    http = instant_http(lambda _: httpx.Response(next(statuses), text="ok"), sleeps)
    assert http.get_text("https://example.test/x", {}) == "ok"
    assert sleeps == [1.0, 2.0]


def test_does_not_retry_client_error() -> None:
    calls: list[int] = []

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(404)

    with pytest.raises(HttpFetchError, match="HTTP 404"):
        instant_http(handler).get_text("https://example.test/x", {})
    assert len(calls) == 1


def test_gives_up_after_max_attempts_on_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(HttpFetchError, match="ConnectError"):
        instant_http(handler, max_attempts=2).get_text("https://example.test/x", {})


def test_rate_limit_waits_between_consecutive_requests() -> None:
    sleeps: list[float] = []
    http = instant_http(lambda _: httpx.Response(200, text="ok"), sleeps)
    http.get_text("https://example.test/a", {})
    http.get_text("https://example.test/b", {})
    assert sleeps == [0.5]


def test_cache_round_trip_and_corruption_detection(tmp_path) -> None:
    cache = RawCache(tmp_path)
    cache.write("a/b.txt", "payload")
    assert cache.contains("a/b.txt")
    assert cache.read("a/b.txt") == "payload"
    cache.path("a/b.txt").write_text("tampered", encoding="utf-8")
    with pytest.raises(CacheCorruptError):
        cache.read("a/b.txt")


def test_cache_without_checksum_counts_as_missing(tmp_path) -> None:
    cache = RawCache(tmp_path)
    cache.path("x.txt").write_text("orphan", encoding="utf-8")
    assert not cache.contains("x.txt")
