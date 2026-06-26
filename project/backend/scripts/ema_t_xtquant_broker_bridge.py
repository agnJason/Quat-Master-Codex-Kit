#!/usr/bin/env python3
"""xtquant/QMT broker bridge for EMA-T.

Supports the EMA-T stdin/stdout bridge schemas for broker preflight, account
snapshot, order intent, and order status. Real order submission is gated by
adapter-local environment variables in addition to the EMA-T engine gates.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from typing import Any


SUPPORTED_SCHEMAS = {
    "ema_t_broker_preflight.v1",
    "ema_t_broker_account_snapshot.v1",
    "ema_t_order_intent.v1",
    "ema_t_broker_order_status.v1",
}
USER_PATH_ENV = "EMA_T_XTQUANT_USER_PATH"
ACCOUNT_ID_ENV = "EMA_T_XTQUANT_ACCOUNT_ID"
ACCOUNT_TYPE_ENV = "EMA_T_XTQUANT_ACCOUNT_TYPE"
SESSION_ID_ENV = "EMA_T_XTQUANT_SESSION_ID"
ENABLE_TRADING_ENV = "EMA_T_XTQUANT_ENABLE_TRADING"
TRADING_CONFIRM_ENV = "EMA_T_XTQUANT_TRADING_CONFIRM"
TRADING_CONFIRM_VALUE = "I_UNDERSTAND_REAL_MONEY_RISK"
STUB_ACCOUNT_ENV = "EMA_T_XTQUANT_STUB_ACCOUNT_JSON"
STUB_ORDER_ENV = "EMA_T_XTQUANT_STUB_ORDER_JSON"
STUB_STATUS_ENV = "EMA_T_XTQUANT_STUB_STATUS_JSON"


def _emit(success: bool, **extra: Any) -> int:
    print(json.dumps({"success": success, "bridge": "ema_t_xtquant_broker_bridge", **extra}, ensure_ascii=False))
    return 0 if success else 1


def _read_payload() -> dict[str, Any]:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid json: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    schema = payload.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        raise ValueError(f"unsupported schema: {schema}")
    return payload


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


def _market_code(code: str) -> str:
    suffix = "SH" if code.startswith(("6", "9")) else "SZ"
    return f"{code}.{suffix}"


def _first_attr(obj: Any, names: tuple[str, ...], default: Any = None) -> Any:
    if isinstance(obj, dict):
        for name in names:
            if name in obj and obj.get(name) is not None:
                return obj.get(name)
        return default
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _load_stub(env_name: str) -> Any | None:
    raw = os.getenv(env_name)
    if not raw:
        return None
    return json.loads(raw)


def _trading_enabled() -> bool:
    return (
        os.getenv(ENABLE_TRADING_ENV, "").strip() == "1"
        and os.getenv(TRADING_CONFIRM_ENV, "").strip() == TRADING_CONFIRM_VALUE
    )


def _config() -> dict[str, Any]:
    return {
        "user_path": os.getenv(USER_PATH_ENV),
        "account_id": os.getenv(ACCOUNT_ID_ENV),
        "account_type": os.getenv(ACCOUNT_TYPE_ENV, "STOCK"),
        "session_id": int(os.getenv(SESSION_ID_ENV, str(int(time.time())))),
        "trading_enabled": _trading_enabled(),
    }


def _missing_config(config: dict[str, Any]) -> list[str]:
    missing = []
    if not config.get("user_path"):
        missing.append(USER_PATH_ENV)
    if not config.get("account_id"):
        missing.append(ACCOUNT_ID_ENV)
    return missing


def _xt_context() -> tuple[Any, Any, Any, dict[str, Any]]:
    config = _config()
    missing = _missing_config(config)
    if missing:
        raise RuntimeError("missing xtquant config: " + ", ".join(missing))

    from xtquant.xttrader import XtQuantTrader  # type: ignore
    from xtquant.xttype import StockAccount  # type: ignore

    trader = XtQuantTrader(config["user_path"], config["session_id"])
    trader.start()
    connect_result = trader.connect()
    if connect_result not in (0, True, None):
        raise RuntimeError(f"xtquant connect failed: {connect_result}")
    account = StockAccount(config["account_id"], config["account_type"])
    subscribe = getattr(trader, "subscribe", None)
    if callable(subscribe):
        subscribe(account)
    return trader, account, _xt_constants(), config


def _xt_constants() -> Any | None:
    try:
        from xtquant import xtconstant  # type: ignore

        return xtconstant
    except Exception:
        return None


def _constant(constants: Any, names: tuple[str, ...], default: Any) -> Any:
    for name in names:
        if constants is not None and hasattr(constants, name):
            return getattr(constants, name)
    return default


def _position_to_json(position: Any) -> dict[str, Any] | None:
    raw_code = _first_attr(position, ("stock_code", "stockCode", "code", "m_strInstrumentID"))
    code = _normalize_code(raw_code)
    if not code:
        return None
    shares = _as_int(_first_attr(position, ("volume", "total_volume", "totalVolume", "m_nVolume")))
    sellable = _as_int(_first_attr(position, ("can_use_volume", "available_volume", "enable_amount", "m_nCanUseVolume")), shares)
    price = _as_float(_first_attr(position, ("last_price", "lastPrice", "price", "market_price", "m_dLastPrice")))
    market_value = _as_float(_first_attr(position, ("market_value", "marketValue", "m_dMarketValue")), shares * price if price else 0.0)
    return {
        "code": code,
        "name": str(_first_attr(position, ("stock_name", "stockName", "name"), code)),
        "shares": shares,
        "sellable_shares": sellable,
        "price": price,
        "market_value": market_value,
        "raw_code": str(raw_code),
    }


def _order_to_status(order: Any, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    fallback = fallback or {}
    broker_order_id = str(_first_attr(order, ("order_id", "orderID", "entrust_no", "order_sysid"), fallback.get("broker_order_id") or ""))
    client_order_id = str(
        _first_attr(order, ("order_remark", "strategy_remark", "remark", "client_order_id"), fallback.get("client_order_id") or "")
    )
    status_raw = str(_first_attr(order, ("order_status", "orderStatus", "status"), fallback.get("order_status") or "accepted"))
    filled_shares = _as_int(_first_attr(order, ("traded_volume", "filled_volume", "filled_shares"), fallback.get("filled_shares") or 0))
    target_shares = _as_int(fallback.get("shares") or _first_attr(order, ("order_volume", "volume"), 0))
    avg_price = _as_float(_first_attr(order, ("traded_price", "avg_price", "avgFillPrice"), fallback.get("avg_fill_price") or fallback.get("price") or 0))
    terminal_filled = target_shares > 0 and filled_shares >= target_shares
    lowered = status_raw.lower()
    rejected = any(token in lowered for token in ("reject", "cancel", "fail", "废", "撤", "拒"))
    return {
        "client_order_id": client_order_id,
        "broker_order_id": broker_order_id,
        "order_status": "filled" if terminal_filled else ("rejected" if rejected else status_raw),
        "filled": terminal_filled,
        "filled_shares": filled_shares,
        "avg_fill_price": avg_price,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def _handle_preflight(payload: dict[str, Any]) -> int:
    config = _config()
    stub_ok = bool(_load_stub(STUB_ACCOUNT_ENV) or _load_stub(STUB_ORDER_ENV) or _load_stub(STUB_STATUS_ENV))
    if stub_ok:
        return _emit(
            True,
            accepted=False,
            mode="preflight",
            dry_run=True,
            trading_enabled=config["trading_enabled"],
            message="xtquant broker bridge stub is configured.",
        )
    missing = _missing_config(config)
    if missing:
        return _emit(False, accepted=False, mode="preflight", error="missing config: " + ", ".join(missing))
    try:
        _xt_context()
    except Exception as exc:
        return _emit(False, accepted=False, mode="preflight", error=str(exc))
    return _emit(
        True,
        accepted=False,
        mode="preflight",
        trading_enabled=config["trading_enabled"],
        message="xtquant broker bridge is reachable.",
    )


def _handle_account(payload: dict[str, Any]) -> int:
    stub = _load_stub(STUB_ACCOUNT_ENV)
    if isinstance(stub, dict):
        stub.setdefault("mode", "account_snapshot")
        return _emit(True, **stub)

    trader, account, _constants, _config_item = _xt_context()
    asset = trader.query_stock_asset(account)
    positions = trader.query_stock_positions(account)
    json_positions = []
    for position in positions or []:
        item = _position_to_json(position)
        if item:
            json_positions.append(item)
    cash = _as_float(_first_attr(asset, ("cash", "available_cash", "m_dCash", "enable_balance")))
    available_cash = _as_float(_first_attr(asset, ("available_cash", "cash", "enable_balance", "m_dCash")), cash)
    return _emit(
        True,
        mode="account_snapshot",
        cash=cash,
        available_cash=available_cash,
        positions=json_positions,
        message="xtquant account snapshot returned.",
    )


def _validate_intent(payload: dict[str, Any]) -> dict[str, Any]:
    intent = payload.get("intent")
    if not isinstance(intent, dict):
        raise ValueError("missing intent object")
    risk = payload.get("risk")
    if not isinstance(risk, dict) or risk.get("passed") is not True:
        raise ValueError("risk review did not pass")
    code = _normalize_code(intent.get("code"))
    direction = str(intent.get("direction") or "").lower()
    shares = _as_int(intent.get("shares"))
    price = _as_float(intent.get("price"))
    client_order_id = str(payload.get("client_order_id") or "").strip()
    if not code or direction not in {"buy", "sell"} or shares <= 0 or shares % 100 != 0 or price <= 0 or not client_order_id:
        raise ValueError("invalid order intent")
    return {**intent, "code": code, "direction": direction, "shares": shares, "price": price, "client_order_id": client_order_id}


def _handle_order(payload: dict[str, Any]) -> int:
    intent = _validate_intent(payload)
    if payload.get("rehearsal") or payload.get("dry_run_only"):
        return _emit(
            True,
            accepted=False,
            dry_run=True,
            mode="order_rehearsal",
            client_order_id=intent["client_order_id"],
            echo_intent=intent,
            message="Dry-run rehearsal accepted; no xtquant order was sent.",
        )
    stub = _load_stub(STUB_ORDER_ENV)
    if isinstance(stub, dict):
        response = {
            "accepted": True,
            "filled": False,
            "filled_shares": 0,
            "order_status": "accepted",
            "client_order_id": intent["client_order_id"],
            "broker_order_id": f"XT-STUB-{intent['client_order_id']}",
        }
        response.update(stub)
        return _emit(True, mode="order_intent_stub", echo_intent=intent, **response)
    if not _trading_enabled():
        return _emit(
            False,
            accepted=False,
            error=f"real xtquant trading requires {ENABLE_TRADING_ENV}=1 and {TRADING_CONFIRM_ENV}={TRADING_CONFIRM_VALUE}",
        )

    trader, account, constants, _config_item = _xt_context()
    order_type = _constant(constants, ("STOCK_BUY", "BUY"), 23) if intent["direction"] == "buy" else _constant(constants, ("STOCK_SELL", "SELL"), 24)
    price_type = _constant(constants, ("FIX_PRICE", "FIXED_PRICE", "LATEST_PRICE"), 11)
    broker_order_id = trader.order_stock(
        account,
        _market_code(intent["code"]),
        order_type,
        intent["shares"],
        price_type,
        intent["price"],
        "EMA_T",
        intent["client_order_id"],
    )
    return _emit(
        True,
        accepted=True,
        filled=False,
        filled_shares=0,
        order_status="accepted",
        broker_order_id=str(broker_order_id),
        client_order_id=intent["client_order_id"],
        echo_intent=intent,
    )


def _handle_status(payload: dict[str, Any]) -> int:
    pending = payload.get("pending_orders")
    if not isinstance(pending, list):
        raise ValueError("pending_orders must be a list")
    stub = _load_stub(STUB_STATUS_ENV)
    if isinstance(stub, dict) and isinstance(stub.get("statuses"), list):
        return _emit(True, mode="order_status_stub", statuses=stub["statuses"])

    trader, account, _constants, _config_item = _xt_context()
    query_orders = getattr(trader, "query_stock_orders", None)
    if not callable(query_orders):
        raise RuntimeError("xtquant trader does not expose query_stock_orders")
    broker_orders = query_orders(account) or []
    statuses = []
    for pending_order in pending:
        if not isinstance(pending_order, dict):
            continue
        client_order_id = str(pending_order.get("client_order_id") or "")
        broker_order_id = str(pending_order.get("broker_order_id") or "")
        matched = None
        for order in broker_orders:
            order_id = str(_first_attr(order, ("order_id", "orderID", "entrust_no", "order_sysid"), ""))
            remark = str(_first_attr(order, ("order_remark", "strategy_remark", "remark"), ""))
            if (broker_order_id and broker_order_id == order_id) or (client_order_id and client_order_id == remark):
                matched = order
                break
        if matched is None:
            statuses.append({
                "event_id": pending_order.get("event_id"),
                "client_order_id": client_order_id,
                "broker_order_id": broker_order_id,
                "order_status": "accepted",
                "filled": False,
                "filled_shares": 0,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            })
        else:
            statuses.append({"event_id": pending_order.get("event_id"), **_order_to_status(matched, pending_order)})
    return _emit(True, mode="order_status", statuses=statuses)


def main() -> int:
    try:
        payload = _read_payload()
        schema = payload["schema"]
        if schema == "ema_t_broker_preflight.v1":
            return _handle_preflight(payload)
        if schema == "ema_t_broker_account_snapshot.v1":
            return _handle_account(payload)
        if schema == "ema_t_order_intent.v1":
            return _handle_order(payload)
        if schema == "ema_t_broker_order_status.v1":
            return _handle_status(payload)
        raise ValueError(f"unsupported schema: {schema}")
    except ModuleNotFoundError as exc:
        return _emit(False, error=f"xtquant is not installed or not on PYTHONPATH: {exc}")
    except Exception as exc:
        return _emit(False, error=str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
