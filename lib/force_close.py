"""Force-close every open position and cancel our bracket orders.

Shared by the EOD close and the kill-switch check. Raises ``NoPos`` when
there is nothing to close so callers can treat that as success.
"""
from __future__ import annotations

import time

from lib import broker_client, env_auth, oco_manager, token_io


def _cancel_bracket_orders(token: str, instrument_id: int) -> list[str]:
    errors = []
    orders_data = broker_client.list_open_orders(token)
    for order in orders_data["Data"]:
        if int(order.get("Uic", 0)) != instrument_id:
            continue
        if order.get("OpenOrderType") not in ("Limit", "StopIfTraded", "Stop"):
            continue
        order_id = str(order.get("OrderId", ""))
        if not order_id:
            continue
        code, _, _ = broker_client.cancel_order(order_id, instrument_id)
        # 404: the order is already gone
        if code not in (200, 202, 204, 404):
            errors.append(f"cancel HTTP {code}")
    time.sleep(0.5)
    return errors


def close_all_positions() -> None:
    token = token_io.get_access_token()
    env = env_auth.load_trade_env()
    account_key = env.get("ACCOUNT_KEY")
    instrument_id = int(env["INSTRUMENT_ID"])

    data = broker_client.get_netpositions_me(token)
    positions = data["Data"]

    if not positions:
        # A retry gets here after the position closed but its TP/SL could not be cancelled.
        # Left alone, such an order would open a new position
        oco_manager.cancel_orphans(instrument_id)
        raise Exception("NoPos")

    # Closing matters more than cancelling, so a failure here must not stop the close
    try:
        errors = _cancel_bracket_orders(token, instrument_id)
    except broker_client.BrokerQueryError as e:
        errors = [str(e)]
    lot_size = broker_client.get_lot_size()

    for pos in positions:
        net_base = pos.get("NetPositionBase", {})
        amount = float(net_base.get("Amount", 0))

        if amount == 0:
            continue

        side = "Sell" if amount > 0 else "Buy"
        lots = abs(amount) / lot_size

        code, resp = broker_client.place_market_order(token, lots, side, account_key)
        if code not in (200, 201):
            # The message reaches the journal, so leave out the rest of the response
            detail = (resp or {}).get("ErrorInfo") or resp or {}
            errors.append(f"order HTTP {code} {detail.get('ErrorCode') or ''}".strip())

    if errors:
        raise Exception(f"CloseErrors: {', '.join(errors)}")
