import datetime
import json

import pytest

from core import eod_close, halt_check

UTC = datetime.timezone.utc
STOP = {"OrderId": "SL1", "Uic": 999, "OpenOrderType": "Stop", "Amount": 1000, "ExternalReference": "OCO-AVG-999-STP"}


def _job(name, tmp_path, monkeypatch, at="2026-01-05T17:00:00"):
    job = {"eod_close": eod_close, "halt_check": halt_check}[name]
    now = datetime.datetime.fromisoformat(at).replace(tzinfo=UTC)
    monkeypatch.setattr(job, "_now_utc", lambda: now)
    if name == "halt_check":
        flag = {"ts": "2026-01-05T00:00:00Z"}
        (tmp_path / "state" / "halt_flags.jsonl").write_text(json.dumps(flag) + "\n", encoding="utf-8")
    return job


both_jobs = pytest.mark.parametrize("name", ["eod_close", "halt_check"])


@both_jobs
@pytest.mark.parametrize("status", [0, 401, 503])
def test_unknown_positions_is_failure(broker, tmp_path, monkeypatch, capsys, name, status):
    broker.fail["positions"] = status
    assert _job(name, tmp_path, monkeypatch).main() == 1
    assert str(status) in capsys.readouterr().err


@both_jobs
def test_failed_close_is_attempted_again(broker, tmp_path, monkeypatch, name):
    broker.amount = 1000
    broker.fail["Market"] = 503
    job = _job(name, tmp_path, monkeypatch)
    assert job.main() == 1
    assert broker.amount == 1000

    del broker.fail["Market"]
    assert job.main() == 0
    assert broker.amount == 0


def test_nothing_is_sent_after_a_successful_close(broker, tmp_path, monkeypatch):
    broker.amount = 1000
    job = _job("eod_close", tmp_path, monkeypatch)
    assert job.main() == 0
    broker.amount = 500
    assert job.main() == 0
    assert broker.amount == 500


def test_close_before_the_close_time_does_not_skip_the_real_one(broker, tmp_path, monkeypatch):
    assert _job("eod_close", tmp_path, monkeypatch, at="2026-01-05T10:59:51").main() == 0
    broker.amount = 1000
    assert _job("eod_close", tmp_path, monkeypatch, at="2026-01-05T17:00:00").main() == 0
    assert broker.amount == 0


def test_position_is_closed_even_if_orders_cannot_be_listed(broker, tmp_path, monkeypatch):
    broker.amount = 1000
    broker.orders = [STOP]
    broker.fail["orders"] = 503
    job = _job("eod_close", tmp_path, monkeypatch)
    assert job.main() == 1
    assert broker.amount == 0

    # The retry finds no position but still has to remove the leftover stop
    del broker.fail["orders"]
    assert job.main() == 0
    assert broker.cancelled == ["SL1"]
