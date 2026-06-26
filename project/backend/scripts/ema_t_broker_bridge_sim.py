#!/usr/bin/env python3
"""Local simulator for the EMA-T broker bridge contract.

The real broker adapter should follow the same stdin JSON / stdout JSON
contract. This simulator never submits live orders; it only validates payloads
and returns deterministic accepted responses for integration rehearsal.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any


SUPPORTED_SCHEMAS = {"ema_t_broker_preflight.v1", "ema_t_order_intent.v1"}


def _response(success: bool, **extra: Any) -> None:
    print(json.dumps({"success": success, "bridge": "ema_t_broker_bridge_sim", "dry_run": True, **extra}, ensure_ascii=False))


def _fail(error: str, code: int = 1, **extra: Any) -> None:
    _response(False, accepted=False, error=error, **extra)
    raise SystemExit(code)


def _append_log(payload: dict[str, Any], response: dict[str, Any]) -> None:
    log_path = os.getenv("EMA_T_BROKER_SIM_LOG")
    if not log_path:
        return
    path = Path(log_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts": datetime.now().isoformat(), "payload": payload, "response": response}, ensure_ascii=False) + "\n")


def _validate_order_intent(payload: dict[str, Any]) -> dict[str, Any]:
    intent = payload.get("intent")
    if not isinstance(intent, dict):
        _fail("Missing intent object")
    client_order_id = str(payload.get("client_order_id") or "").strip()
    if not client_order_id:
        _fail("Missing client_order_id")
    risk = payload.get("risk")
    if not isinstance(risk, dict):
        _fail("Missing risk review object")
    if risk.get("passed") is not True:
        _fail("Risk review did not pass", risk=risk)
    code = "".join(ch for ch in str(intent.get("code") or "") if ch.isdigit())[:6]
    direction = str(intent.get("direction") or "").lower()
    try:
        shares = int(intent.get("shares") or 0)
        price = float(intent.get("price") or 0)
    except (TypeError, ValueError):
        _fail("Invalid shares or price")
    if len(code) != 6:
        _fail("Invalid stock code", intent=intent)
    if direction not in {"buy", "sell"}:
        _fail("Invalid direction", intent=intent)
    if shares <= 0 or shares % 100 != 0:
        _fail("Shares must be a positive board-lot multiple", intent=intent)
    if price <= 0:
        _fail("Price must be positive", intent=intent)
    return {**intent, "code": code, "direction": direction, "shares": shares, "price": price, "client_order_id": client_order_id}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        _fail(f"Invalid JSON: {exc}")

    schema = payload.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        _fail(f"Unsupported schema: {schema}", supported_schemas=sorted(SUPPORTED_SCHEMAS))

    if schema == "ema_t_broker_preflight.v1":
        response = {
            "success": True,
            "accepted": False,
            "mode": "preflight",
            "supported_schemas": sorted(SUPPORTED_SCHEMAS),
            "transport": "stdin_json_stdout_json",
            "message": "EMA-T broker simulator is reachable; no live order was sent.",
        }
        _append_log(payload, response)
        _response(**response)
        return

    intent = _validate_order_intent(payload)
    broker_order_id = f"SIM-{int(time.time() * 1000)}-{intent['code']}-{intent['direction'].upper()}"
    response = {
        "success": True,
        "accepted": True,
        "mode": "order_intent",
        "broker_order_id": broker_order_id,
        "client_order_id": intent["client_order_id"],
        "filled": False,
        "filled_shares": 0,
        "order_status": "accepted",
        "echo_intent": intent,
        "message": "Simulated order accepted; no live order was sent.",
    }
    _append_log(payload, response)
    _response(**response)


if __name__ == "__main__":
    main()
