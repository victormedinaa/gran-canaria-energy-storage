"""Polite HTTP GET with rate limiting, retries with exponential backoff and redaction."""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

from gcstorage.errors import HttpFetchError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class RetryPolicy:
    """Request pacing and retry settings.

    Attributes
    ----------
    max_attempts
        Total attempts per request, including the first.
    backoff_initial_s
        Wait before the second attempt, in seconds; doubled on every further attempt.
    min_interval_s
        Minimum time between the starts of two consecutive requests, in seconds.
    """

    max_attempts: int = 5
    backoff_initial_s: float = 2.0
    min_interval_s: float = 1.0


class PoliteHttp:
    """GET requests paced by ``min_interval_s`` and retried on transient failures.

    The clock and the sleep function are injected so tests run instantly. The ``redact``
    callable is applied to every URL and message that reaches a log line or an exception.
    """

    def __init__(
        self,
        client: httpx.Client,
        policy: RetryPolicy,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        redact: Callable[[str], str] = lambda text: text,
    ) -> None:
        self._client = client
        self._policy = policy
        self._clock = clock
        self._sleep = sleep
        self._redact = redact
        self._last_start: float | None = None

    def get_text(
        self, url: str, params: Mapping[str, str], headers: Mapping[str, str] | None = None
    ) -> str:
        """Return the body of a successful GET.

        Raises
        ------
        HttpFetchError
            On a non-retryable status, or when every attempt failed.
        """
        last_error = "no attempt made"
        for attempt in range(1, self._policy.max_attempts + 1):
            if attempt > 1:
                self._sleep(self._policy.backoff_initial_s * 2 ** (attempt - 2))
            self._wait_for_slot()
            try:
                response = self._client.get(url, params=dict(params), headers=headers)
            except httpx.TransportError as error:
                last_error = f"{type(error).__name__}: {self._redact(str(error))}"
            else:
                if response.status_code == httpx.codes.OK:
                    return response.text
                last_error = f"HTTP {response.status_code}"
                if response.status_code not in RETRYABLE_STATUS:
                    break
            logger.warning(
                "attempt %d/%d failed for %s: %s",
                attempt,
                self._policy.max_attempts,
                self._redact(url),
                last_error,
            )
        raise HttpFetchError(f"GET {self._redact(url)} failed: {last_error}")

    def _wait_for_slot(self) -> None:
        now = self._clock()
        if self._last_start is not None:
            remaining = self._policy.min_interval_s - (now - self._last_start)
            if remaining > 0:
                self._sleep(remaining)
                now += remaining
        self._last_start = now
