#!/usr/bin/env python3
"""Local simulator for the EMA-T broker account snapshot bridge.

The real broker account adapter should follow the same stdin JSON / stdout JSON
contract. This simulator never submits orders; it only returns deterministic
cash and position data for live-admission rehearsal.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


SUPPORTED_SCHEMAS = {"ema_t_broker_account_snapshot.v1"}
DEFAULT_PRICE = 20.0


def _response(success: bool, **extra: Any) -> None:
    print(json.dumps({"success": success, "bridge": "ema_t_broker_account_sim", "dry_run": True, **extra}, ensure_ascii=False))


def _fail(error: str, code: int = 1, **extra: Any) -> None:
    _response(False, error=error, **extra)
    raise SystemExit(code)


def _append_log(payload: dict[str, Any], response: dict[str, Any]) -> None:
    log_path = os.getenv("EMA_T_BROKER_ACCOUNT_SIM_LOG")
    if not log_path:
        return
    path = Path(log_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts": datetime.now().isoformat(), "payload": payload, "response": response}, ensure_ascii=False) + "\n")


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        _fail(f"Invalid JSON: {exc}")

    schema = payload.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        _fail(f"Unsupported schema: {schema}", supported_schemas=sorted(SUPPORTED_SCHEMAS))

    requirements = payload.get("requirements") if isinstance(payload.get("requirements"), dict) else {}
    base_shares = int(requirements.get("base_shares_per_code") or 500)
    sellable = int(requirements.get("required_sellable_shares") or requirements.get("t_lot") or 100)
    codes = [_normalize_code(code) for code in payload.get("codes", [])]
    clean_codes = [code for code in codes if code]
    positions = [
        {
            "code": code,
            "name": f"SIM{code}",
            "shares": base_shares,
            "sellable_shares": max(sellable, base_shares),
            "price": DEFAULT_PRICE,
            "market_value": round(base_shares * DEFAULT_PRICE, 2),
        }
        for code in clean_codes
    ]
    cash = float(os.getenv("EMA_T_BROKER_ACCOUNT_SIM_CASH", "200000"))
    response = {
        "success": True,
        "mode": "account_snapshot",
        "cash": cash,
        "available_cash": cash,
        "positions": positions,
        "message": "Simulated account snapshot returned; no live broker state was read.",
    }
    _append_log(payload, response)
    _response(**response)


if __name__ == "__main__":
    main()
