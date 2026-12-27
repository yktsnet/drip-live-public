import io
import json
import urllib.error

import pytest

from core import fetch_bars


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    token = tmp_path / "token.json"
    token.write_text(json.dumps({"access_token": "dummy"}), encoding="utf-8")
    monkeypatch.setenv("BROKER_TOKEN_FILE", str(token))
    monkeypatch.setenv("BROKER_API_BASE", "http://stub.invalid")
    monkeypatch.setenv("INSTRUMENT_ID", "999")
    monkeypatch.setenv("MARKET_DATA", str(tmp_path))


def _respond(monkeypatch, *responses):
    """The last response repeats."""
    queue = list(responses)

    def urlopen(req, timeout=None):
        r = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(r, int):
            raise urllib.error.HTTPError(req.full_url, r, "stub", {}, None)
        if isinstance(r, Exception):
            raise r
        return io.BytesIO(json.dumps(r).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)


@pytest.mark.parametrize("response", [ConnectionError("unreachable"), 500, 429, 401])
def test_api_failure_returns_nonzero(monkeypatch, response):
    _respond(monkeypatch, response)
    assert fetch_bars.run("2026-01") == 1


def test_expired_token_is_reloaded_and_retried(monkeypatch):
    _respond(monkeypatch, 401, {"Data": []})
    assert fetch_bars.run("2026-01") == 0


def test_no_bars_is_success(monkeypatch):
    _respond(monkeypatch, {"Data": []})
    assert fetch_bars.run("2026-01") == 0


def test_missing_instrument_returns_nonzero(monkeypatch):
    monkeypatch.delenv("INSTRUMENT_ID")
    assert fetch_bars.run("today") == 1
