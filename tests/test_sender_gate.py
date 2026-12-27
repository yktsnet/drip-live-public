import datetime
import json

import pytest

from core import sender_gate


def _at(monkeypatch, time_utc):
    now = datetime.datetime.fromisoformat(time_utc.replace("Z", "+00:00"))
    monkeypatch.setattr(sender_gate, "_now_utc", lambda: now)


def _setup_dirs(tmp_path, monkeypatch):
    # The orchestrator starts 5 minutes after the slot
    _at(monkeypatch, "2026-01-05T09:05:00Z")
    monkeypatch.setenv("DRIP_LIVE_DATA", str(tmp_path))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "env").mkdir(parents=True, exist_ok=True)


def _write_signal(tmp_path, record):
    path = tmp_path / "state" / "signal.jsonl"
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


SIGNAL = {
    "time_utc": "2026-01-05T09:00:00Z",
    "direction": "BUY",
    "entry_price": 100.0,
    "tp": 100.2,
    "sl": 99.9,
    "lot": 0.1,
}


def test_dry_run_records_without_broker(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    _write_signal(tmp_path, SIGNAL)

    rec = sender_gate.send_latest_signal()

    assert rec["status"] == "ok"
    assert rec["dry_run"] is True
    assert rec["net_lot"] is None
    sent_lines = (tmp_path / "state" / "sent.jsonl").read_text().splitlines()
    assert len(sent_lines) == 1


def test_same_slot_is_sent_only_once(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    _write_signal(tmp_path, SIGNAL)

    assert sender_gate.send_latest_signal() is not None
    assert sender_gate.send_latest_signal() is None
    sent_lines = (tmp_path / "state" / "sent.jsonl").read_text().splitlines()
    assert len(sent_lines) == 1


def test_new_slot_is_sent_again(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    _write_signal(tmp_path, SIGNAL)
    assert sender_gate.send_latest_signal() is not None

    _write_signal(tmp_path, {**SIGNAL, "time_utc": "2026-01-05T09:30:00Z"})
    assert sender_gate.send_latest_signal() is not None
    sent_lines = (tmp_path / "state" / "sent.jsonl").read_text().splitlines()
    assert len(sent_lines) == 2


def test_no_signal_is_a_noop(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    assert sender_gate.send_latest_signal() is None
    assert not (tmp_path / "state" / "sent.jsonl").exists()


def test_calc_net_lot_ignores_dry_run_and_failures(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    sent = tmp_path / "state" / "sent.jsonl"
    rows = [
        {"status": "ok", "dry_run": False, "direction": "BUY", "lot": 0.2},
        {"status": "ok", "dry_run": True, "direction": "BUY", "lot": 9.9},
        {"status": "fail", "dry_run": False, "direction": "BUY", "lot": 9.9},
        {"status": "ok", "dry_run": False, "direction": "SELL", "lot": 0.05},
    ]
    sent.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    net = sender_gate._calc_net_lot(sent, "BUY", 0.1)
    assert abs(net - 0.25) < 1e-9


def _force_live(tmp_path, monkeypatch):
    (tmp_path / "env" / ".env.drip_live").write_text(
        "ENABLE_EXEC_REQUESTS=1\n", encoding="utf-8"
    )
    monkeypatch.setattr(sender_gate.env_auth, "load_trade_env", lambda: {"ACCOUNT_KEY": "K"})
    monkeypatch.setattr(sender_gate.token_io, "get_access_token", lambda: "T")


def test_rejected_order_records_reason_and_exits_non_zero(tmp_path, monkeypatch, capsys):
    _setup_dirs(tmp_path, monkeypatch)
    _write_signal(tmp_path, SIGNAL)
    _force_live(tmp_path, monkeypatch)
    monkeypatch.setattr(
        sender_gate.broker_client,
        "place_market_order",
        lambda *a, **k: (400, {"ErrorCode": "TooSmall", "Message": "below minimum size"}),
    )

    assert sender_gate.main() == 1

    rec = json.loads((tmp_path / "state" / "sent.jsonl").read_text().splitlines()[-1])
    assert rec["status"] == "fail" and rec["status_code"] == 400
    assert "TooSmall" in rec["error"] and "below minimum size" in rec["error"]
    # The only clue that reaches the journal, so it must also go to stderr
    assert "400" in capsys.readouterr().err


@pytest.mark.parametrize("failure", ["rejected", "exception"])
def test_missing_stop_exits_non_zero(tmp_path, monkeypatch, capsys, failure):
    def ensure():
        if failure == "exception":
            raise RuntimeError("unreachable")
        return {"status": "error", "reason": "stop_not_placed"}

    _setup_dirs(tmp_path, monkeypatch)
    _write_signal(tmp_path, SIGNAL)
    _force_live(tmp_path, monkeypatch)
    monkeypatch.setattr(sender_gate.broker_client, "place_market_order", lambda *a, **k: (200, {}))
    monkeypatch.setattr(sender_gate.oco_manager, "ensure", ensure)

    assert sender_gate.main() == 1
    assert "no stop" in capsys.readouterr().err


@pytest.mark.parametrize(
    "now, sent", [("2026-01-05T09:29:59Z", 1), ("2026-01-05T09:30:00Z", 0), ("2026-01-06T09:05:00Z", 0)]
)
def test_expired_signal_is_not_sent(tmp_path, monkeypatch, now, sent):
    _setup_dirs(tmp_path, monkeypatch)
    _at(monkeypatch, now)
    _write_signal(tmp_path, SIGNAL)
    _force_live(tmp_path, monkeypatch)
    orders = []
    monkeypatch.setattr(
        sender_gate.broker_client, "place_market_order", lambda *a, **k: orders.append(1) or (200, {})
    )
    monkeypatch.setattr(sender_gate.oco_manager, "ensure", lambda: "noop")

    sender_gate.send_latest_signal()

    assert len(orders) == sent
