import pytest

from lib import broker_client, env_auth, token_io


class Broker:
    """Stands in for the broker at the HTTP boundary. Set a status in `fail` to make that request fail."""

    def __init__(self):
        self.amount = 0
        self.avg = 150.0
        self.orders = []
        self.fail = {}
        self.placed = []
        self.cancelled = []

    def __call__(self, url, method, headers, payload=None):
        kind = self._kind(url, method, payload)
        if kind in self.fail:
            return self.fail[kind], {"ErrorInfo": {"ErrorCode": "Stubbed"}}, {}
        if kind == "positions":
            return 200, {"Data": self._positions()}, {}
        if kind == "orders":
            return 200, {"Data": list(self.orders)}, {}
        if kind == "cancel":
            order_id = url.split("?")[0].rsplit("/", 1)[1]
            self.cancelled.append(order_id)
            self.orders = [o for o in self.orders if o["OrderId"] != order_id]
            return 200, {}, {}
        self.placed.append(payload)
        if kind == "Market":
            self.amount += payload["Amount"] * (1 if payload["BuySell"] == "Buy" else -1)
        return 200, {}, {}

    def _positions(self):
        if not self.amount:
            return []
        return [{
            "NetPositionBase": {"Amount": self.amount, "Uic": 999},
            "NetPositionView": {"AverageOpenPrice": self.avg},
        }]

    @staticmethod
    def _kind(url, method, payload):
        if method == "DELETE":
            return "cancel"
        if method == "POST":
            return payload["OrderType"]
        return "positions" if "/netpositions/" in url else "orders"


@pytest.fixture
def broker(monkeypatch, tmp_path):
    (tmp_path / "state" / "snap").mkdir(parents=True)
    (tmp_path / "env").mkdir()
    monkeypatch.setenv("DRIP_LIVE_DATA", str(tmp_path))
    monkeypatch.setenv("INSTRUMENT_ID", "999")
    monkeypatch.setenv("BT_DYNAMIC_CONFIG", "examples/config.json")
    env = {"ACCOUNT_KEY": "K", "INSTRUMENT_ID": "999", "BROKER_API_BASE": "http://stub.invalid"}
    monkeypatch.setattr(env_auth, "load_trade_env", lambda: dict(env))
    monkeypatch.setattr(token_io, "get_access_token", lambda: "T")
    monkeypatch.setattr("time.sleep", lambda _: None)
    stub = Broker()
    monkeypatch.setattr(broker_client, "_make_req", stub)
    return stub
