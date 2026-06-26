#!/usr/bin/env python3
"""HTTP gateway simulator for EMA-T live bridge rehearsal.

Run this alongside `ema_t_http_bridge.py` to exercise the same HTTP shape a real
broker gateway or TradeView companion service would expose. It never talks to a
broker and never submits real orders.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
VALID_STATUS_MODES = {"accepted", "partial", "filled", "rejected", "cancelled"}


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


def _status_mode() -> str:
    mode = str(os.getenv("EMA_T_HTTP_GATEWAY_STATUS_MODE", "accepted")).strip().lower()
    return mode if mode in VALID_STATUS_MODES else "accepted"


def _gateway_token() -> str | None:
    return os.getenv("EMA_T_HTTP_GATEWAY_TOKEN")


def _quote_price(index: int) -> float:
    try:
        base = float(os.getenv("EMA_T_HTTP_GATEWAY_BASE_PRICE", "10.0"))
    except ValueError:
        base = 10.0
    return round(base + index * 0.01, 3)


def _status_for_order(order: dict[str, Any], mode: str) -> dict[str, Any]:
    shares = int(order.get("shares") or 0)
    price = float(order.get("price") or 0)
    base = {
        "event_id": order.get("event_id"),
        "client_order_id": order.get("client_order_id"),
        "broker_order_id": order.get("broker_order_id") or f"HTTP-SIM-{order.get('event_id')}",
        "updated_at": datetime.now(MARKET_TZ).isoformat(timespec="seconds"),
    }
    if mode == "filled":
        return {**base, "order_status": "filled", "filled": True, "filled_shares": shares, "avg_fill_price": price}
    if mode == "partial":
        return {**base, "order_status": "partial_filled", "filled": False, "filled_shares": max(1, shares // 2), "avg_fill_price": price}
    if mode == "rejected":
        return {**base, "order_status": "rejected", "filled": False, "filled_shares": 0, "error": "HTTP simulator rejection."}
    if mode == "cancelled":
        return {**base, "order_status": "cancelled", "filled": False, "filled_shares": 0, "error": "HTTP simulator cancellation."}
    return {**base, "order_status": "accepted", "filled": False, "filled_shares": 0}


class EmaTGatewayHandler(BaseHTTPRequestHandler):
    server_version = "EmaTHttpGatewaySim/1.0"

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = _json_bytes({"gateway": "ema_t_http_gateway_sim", "dry_run": True, **payload})
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any] | None:
        expected_token = _gateway_token()
        if expected_token and self.headers.get("Authorization") != f"Bearer {expected_token}":
            self._send_json(401, {"success": False, "error": "Unauthorized"})
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"success": False, "error": "Invalid Content-Length"})
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            self._send_json(400, {"success": False, "error": f"Invalid JSON: {exc}"})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"success": False, "error": "Payload must be a JSON object"})
            return None
        return payload

    def _path_leaf(self) -> str:
        return self.path.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]

    def do_GET(self) -> None:
        if self._path_leaf() == "health":
            self._send_json(200, {"success": True, "status": "ok", "message": "EMA-T HTTP gateway simulator is running."})
            return
        self._send_json(404, {"success": False, "error": f"Unsupported GET path: {self.path}"})

    def do_POST(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        leaf = self._path_leaf()
        if leaf == "quotes":
            self._handle_quotes(payload)
        elif leaf == "preflight":
            self._handle_preflight(payload)
        elif leaf == "orders":
            self._handle_order(payload)
        elif leaf == "account":
            self._handle_account(payload)
        elif leaf == "order-status":
            self._handle_order_status(payload)
        else:
            self._send_json(404, {"success": False, "error": f"Unsupported POST path: {self.path}"})

    def _require_schema(self, payload: dict[str, Any], schema: str) -> bool:
        if payload.get("schema") != schema:
            self._send_json(400, {"success": False, "error": f"Unsupported schema for this endpoint: {payload.get('schema')}"})
            return False
        return True

    def _handle_quotes(self, payload: dict[str, Any]) -> None:
        if not self._require_schema(payload, "ema_t_quote_request.v1"):
            return
        now = datetime.now(MARKET_TZ).strftime("%Y-%m-%d %H:%M:%S")
        quotes = []
        for index, raw_code in enumerate(payload.get("codes") or []):
            code = _normalize_code(raw_code)
            if code:
                quotes.append({"code": code, "name": f"HTTP{code}", "price": _quote_price(index), "datetime": now, "source": "http_gateway_sim"})
        self._send_json(200, {"success": True, "mode": "quotes", "quotes": quotes})

    def _handle_preflight(self, payload: dict[str, Any]) -> None:
        if not self._require_schema(payload, "ema_t_broker_preflight.v1"):
            return
        self._send_json(200, {"success": True, "accepted": False, "mode": "preflight", "transport": "http_json", "message": "HTTP simulator preflight OK."})

    def _handle_order(self, payload: dict[str, Any]) -> None:
        if not self._require_schema(payload, "ema_t_order_intent.v1"):
            return
        intent = payload.get("intent") if isinstance(payload.get("intent"), dict) else {}
        risk = payload.get("risk") if isinstance(payload.get("risk"), dict) else {}
        if risk.get("passed") is not True:
            self._send_json(400, {"success": False, "accepted": False, "error": "Risk review did not pass."})
            return
        code = _normalize_code(intent.get("code"))
        direction = str(intent.get("direction") or "").lower()
        shares = int(intent.get("shares") or 0)
        price = float(intent.get("price") or 0)
        if not code or direction not in {"buy", "sell"} or shares <= 0 or price <= 0:
            self._send_json(400, {"success": False, "accepted": False, "error": "Invalid order intent."})
            return
        broker_order_id = f"HTTP-SIM-{int(time.time() * 1000)}-{code}-{direction.upper()}"
        mode = _status_mode()
        filled = mode == "filled"
        rejected = mode in {"rejected", "cancelled"}
        self._send_json(
            200 if not rejected else 400,
            {
                "success": not rejected,
                "accepted": not rejected,
                "mode": "order_intent",
                "broker_order_id": broker_order_id,
                "client_order_id": payload.get("client_order_id"),
                "filled": filled,
                "filled_shares": shares if filled else 0,
                "order_status": "filled" if filled else mode,
                "avg_fill_price": price if filled else None,
                "message": f"HTTP simulator order mode: {mode}.",
            },
        )

    def _handle_account(self, payload: dict[str, Any]) -> None:
        if not self._require_schema(payload, "ema_t_broker_account_snapshot.v1"):
            return
        requirements = payload.get("requirements") if isinstance(payload.get("requirements"), dict) else {}
        base_shares = int(requirements.get("base_shares_per_code") or 500)
        sellable = int(requirements.get("required_sellable_shares") or requirements.get("t_lot") or 100)
        positions = []
        for index, raw_code in enumerate(payload.get("codes") or []):
            code = _normalize_code(raw_code)
            if code:
                price = _quote_price(index)
                positions.append(
                    {
                        "code": code,
                        "name": f"HTTP{code}",
                        "shares": base_shares,
                        "sellable_shares": max(sellable, base_shares),
                        "price": price,
                        "market_value": round(base_shares * price, 2),
                    }
                )
        cash = float(os.getenv("EMA_T_HTTP_GATEWAY_CASH", "200000"))
        self._send_json(200, {"success": True, "mode": "account_snapshot", "cash": cash, "available_cash": cash, "positions": positions})

    def _handle_order_status(self, payload: dict[str, Any]) -> None:
        if not self._require_schema(payload, "ema_t_broker_order_status.v1"):
            return
        pending_orders = payload.get("pending_orders")
        if not isinstance(pending_orders, list):
            self._send_json(400, {"success": False, "error": "pending_orders must be a list"})
            return
        mode = _status_mode()
        statuses = [_status_for_order(order, mode) for order in pending_orders if isinstance(order, dict)]
        self._send_json(200, {"success": True, "mode": "order_status", "status_mode": mode, "statuses": statuses})

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.getenv("EMA_T_HTTP_GATEWAY_VERBOSE"):
            super().log_message(fmt, *args)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the EMA-T HTTP gateway simulator.")
    parser.add_argument("--host", default=os.getenv("EMA_T_HTTP_GATEWAY_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("EMA_T_HTTP_GATEWAY_PORT", str(DEFAULT_PORT))))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    server = HTTPServer((args.host, args.port), EmaTGatewayHandler)
    ready = {
        "success": True,
        "gateway": "ema_t_http_gateway_sim",
        "host": server.server_address[0],
        "port": server.server_address[1],
        "base_url": f"http://{server.server_address[0]}:{server.server_address[1]}/ema-t",
    }
    print(json.dumps(ready, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
