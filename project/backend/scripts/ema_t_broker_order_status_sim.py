#!/usr/bin/env python3
"""Local simulator for the EMA-T broker order-status bridge.

The real broker status adapter should read pending orders from stdin and return
their latest broker state on stdout. This simulator never talks to a broker; it
returns deterministic states for integration rehearsal.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


SUPPORTED_SCHEMAS = {"ema_t_broker_order_status.v1"}
VALID_MODES = {"accepted", "partial", "filled", "rejected", "cancelled"}


def _response(success: bool, **extra: Any) -> None:
    print(json.dumps({"success": success, "bridge": "ema_t_broker_order_status_sim", "dry_run": True, **extra}, ensure_ascii=False))


def _fail(error: str, code: int = 1, **extra: Any) -> None:
    _response(False, error=error, **extra)
    raise SystemExit(code)


def _append_log(payload: dict[str, Any], response: dict[str, Any]) -> None:
    log_path = os.getenv("EMA_T_BROKER_STATUS_SIM_LOG")
    if not log_path:
        return
    path = Path(log_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts": datetime.now().isoformat(), "payload": payload, "response": response}, ensure_ascii=False) + "\n")


def _status_for_order(order: dict[str, Any], mode: str) -> dict[str, Any]:
    shares = int(order.get("shares") or 0)
    price = float(order.get("price") or 0)
    if shares <= 0:
        _fail("Pending order shares must be positive", order=order)

    base = {
        "event_id": order.get("event_id"),
        "client_order_id": order.get("client_order_id"),
        "broker_order_id": order.get("broker_order_id") or f"SIM-STATUS-{order.get('event_id')}",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if mode == "filled":
        return {**base, "order_status": "filled", "filled": True, "filled_shares": shares, "avg_fill_price": price}
    if mode == "partial":
        return {**base, "order_status": "partial_filled", "filled": False, "filled_shares": max(1, shares // 2), "avg_fill_price": price}
    if mode == "rejected":
        return {**base, "order_status": "rejected", "filled": False, "filled_shares": 0, "error": "Simulated broker rejection."}
    if mode == "cancelled":
        return {**base, "order_status": "cancelled", "filled": False, "filled_shares": 0, "error": "Simulated broker cancellation."}
    return {**base, "order_status": "accepted", "filled": False, "filled_shares": 0}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        _fail(f"Invalid JSON: {exc}")

    schema = payload.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        _fail(f"Unsupported schema: {schema}", supported_schemas=sorted(SUPPORTED_SCHEMAS))

    mode = str(os.getenv("EMA_T_BROKER_STATUS_SIM_MODE", "accepted")).strip().lower()
    if mode not in VALID_MODES:
        _fail(f"Unsupported simulated status mode: {mode}", valid_modes=sorted(VALID_MODES))

    pending_orders = payload.get("pending_orders")
    if not isinstance(pending_orders, list):
        _fail("pending_orders must be a list")

    response = {
        "success": True,
        "mode": "order_status",
        "status_mode": mode,
        "statuses": [_status_for_order(order, mode) for order in pending_orders if isinstance(order, dict)],
        "message": f"Simulated {mode} status returned for {len(pending_orders)} pending orders.",
    }
    _append_log(payload, response)
    _response(**response)


if __name__ == "__main__":
    main()
