import json
from collections.abc import Callable, Iterable
from pathlib import Path

import httpx

from gcstorage.http import PoliteHttp, RetryPolicy

REPO_ROOT = Path(__file__).resolve().parents[1]
FIELDS = (
    "dem",
    "die",
    "gas",
    "eol",
    "cc",
    "vap",
    "fot",
    "hid",
    "conb",
    "turb",
    "gnhd",
    "efl",
    "etlg",
)


def visiona_record(ts: str, **values: float) -> dict[str, object]:
    record: dict[str, object] = {"ts": ts, **dict.fromkeys(FIELDS, 0.0)}
    record.update(values)
    return record


def visiona_body(records: Iterable[dict[str, object]]) -> str:
    return "null(" + json.dumps({"valoresHorariosGeneracion": list(records)}) + ")"


class FakeTime:
    """A clock that advances only when something sleeps; records every sleep."""

    def __init__(self, sleeps: list[float]) -> None:
        self.now = 0.0
        self.sleeps = sleeps

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def instant_http(
    handler: Callable[[httpx.Request], httpx.Response],
    sleeps: list[float] | None = None,
    redact: Callable[[str], str] = lambda text: text,
    max_attempts: int = 3,
) -> PoliteHttp:
    time = FakeTime(sleeps if sleeps is not None else [])
    return PoliteHttp(
        httpx.Client(transport=httpx.MockTransport(handler)),
        RetryPolicy(max_attempts=max_attempts, backoff_initial_s=1.0, min_interval_s=0.5),
        clock=time.clock,
        sleep=time.sleep,
        redact=redact,
    )
