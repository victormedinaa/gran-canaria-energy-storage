"""Source-agnostic access to observed Gran Canaria generation.

Analyses depend on :class:`GenerationSource` only; downloads depend on
:class:`DownloadableSource`. :func:`build_generation_source` is the one place where source
names from a config are turned into concrete clients, routed by date.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, Protocol

import httpx
import pandas as pd

from gcstorage.cache import RawCache
from gcstorage.errors import CoverageError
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


@dataclass(frozen=True)
class SourceRoute:
    """``source`` serves every day from ``start`` until the next route's start."""

    start: date
    source: CachedSource


class DateRoutedSource:
    """Sends each day to the route that covers it; is itself a :class:`CachedSource`."""

    def __init__(self, routes: Sequence[SourceRoute]) -> None:
        if not routes:
            raise ValueError("at least one route is required")
        self._routes = sorted(routes, key=lambda route: route.start)

    def route_for(self, day: date) -> CachedSource:
        """Return the source that serves ``day``.

        Raises
        ------
        CoverageError
            If ``day`` is before the first route.
        """
        covering = [route.source for route in self._routes if route.start <= day]
        if not covering:
            raise CoverageError(f"no source route covers {day}")
        return covering[-1]

    def observations(self, day: date) -> pd.DataFrame:
        """Return the observations of ``day`` from its route."""
        return self.route_for(day).observations(day)

    def is_cached(self, day: date) -> bool:
        """Return whether ``day`` is cached by its route."""
        return self.route_for(day).is_cached(day)

    def fetch(self, day: date) -> None:
        """Download ``day`` through its route."""
        self.route_for(day).fetch(day)


def build_source(name: SourceName, cache: RawCache, policy: RetryPolicy | None) -> CachedSource:
    """Return the source called ``name``; download-capable only when ``policy`` is set.

    The e·sios token is read from the environment only for a download-capable source.
    """
    if name == "visiona":
        return VisionaSource(cache, build_http(policy) if policy else None)
    if policy is None:
        return EsiosSource(cache)
    token = SecretToken.from_env(TOKEN_VARIABLE)
    return EsiosSource(cache, build_http(policy, token), token)


def build_generation_source(
    routes: Sequence[tuple[SourceName, date]], cache_dir: Path, policy: RetryPolicy | None = None
) -> DateRoutedSource:
    """Return a date-routed source over ``(name, start)`` pairs reading from ``cache_dir``."""
    cache = RawCache(cache_dir)
    return DateRoutedSource(
        [SourceRoute(start, build_source(name, cache, policy)) for name, start in routes]
    )
