import httpx
import pytest


@pytest.fixture(autouse=True)
def _no_real_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise RuntimeError("real HTTP is not allowed in tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
