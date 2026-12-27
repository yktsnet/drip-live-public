import pytest

from lib import broker_client, oco_manager

STOP = {"OrderId": "SL1", "Uic": 999, "OpenOrderType": "Stop", "Amount": 1000, "ExternalReference": "OCO-AVG-999-STP"}


@pytest.mark.parametrize("status", [0, 401, 503])
def test_orders_are_kept_when_positions_are_unknown(broker, status):
    broker.amount = 1000
    broker.orders = [STOP]
    broker.fail["positions"] = status
    with pytest.raises(broker_client.BrokerQueryError):
        oco_manager.ensure()
    assert broker.cancelled == []


def test_rejected_stop_is_reported_as_error(broker):
    broker.amount = 1000
    broker.fail["Stop"] = 400
    assert oco_manager.ensure()["status"] == "error"


def test_orphan_orders_are_cancelled_when_flat(broker):
    broker.orders = [STOP]
    assert oco_manager.ensure()["status"] == "no_net"
    assert broker.cancelled == ["SL1"]
