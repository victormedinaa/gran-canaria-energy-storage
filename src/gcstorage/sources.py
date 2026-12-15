"""Source-agnostic access to observed Gran Canaria generation.

Analyses depend on :class:`GenerationSource` only; downloads depend on
:class:`DownloadableSource`. :func:`build_generation_source` is the one place where a
source name from a config is turned into a concrete client.
"""

from datetime import date
from pathlib import Path
from typing import Literal, Protocol

import httpx
import pandas as pd

from gcstorage.cache import RawCache
from gcstorage.esios import TOKEN_VARIABLE, EsiosSource
from gcstorage.http import PoliteHttp, RetryPolicy
from gcstorage.secrets import SecretToken
from gcstorage.visiona import VisionaSource

SourceName = Literal["visiona", "esios"]
USER_AGENT = "gcstorage/0.1 (research; contact via repository issues)"


class GenerationSource(Protocol):
    """Observed demand and generation by technology for one local day."""

    def observations(self, day: date) -> pd.DataFrame:
        """Return average power in MW at the source's native step.

        The frame has a tz-aware UTC index named ``time_utc`` and the columns
        :data:`gcstorage.columns.POWER_COLUMNS`. It covers at least the local
        Atlantic/Canary ``day`` and may include neighbouring hours.
        """
        ...


class DownloadableSource(Protocol):
    """A source that fills a local cache one day at a time."""

    def is_cached(self, day: date) -> bool:
        """Return whether ``day`` is already in the cache."""
        ...

    def fetch(self, day: date) -> None:
        """Download ``day`` into the cache."""
        ...


class CachedSource(GenerationSource, DownloadableSource, Protocol):
    """A generation source backed by a downloadable cache."""


def build_http(policy: RetryPolicy, token: SecretToken | None = None) -> PoliteHttp:
    """Return a paced HTTP client that redacts ``token`` from every message."""
    client = httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT})
    redact = token.redact if token is not None else (lambda text: text)
    return PoliteHttp(client, policy, redact=redact)


def build_generation_source(
    name: SourceName, cache_dir: Path, policy: RetryPolicy | None = None
) -> CachedSource:
    """Return the source called ``name`` reading from ``cache_dir``.

    With ``policy`` set the source can download; without it the source is cache-only and
    needs no credentials.
    """
    cache = RawCache(cache_dir)
    if name == "visiona":
        return VisionaSource(cache, build_http(policy) if policy else None)
    if policy is None:
        return EsiosSource(cache)
    token = SecretToken.from_env(TOKEN_VARIABLE)
    return EsiosSource(cache, build_http(policy, token), token)
