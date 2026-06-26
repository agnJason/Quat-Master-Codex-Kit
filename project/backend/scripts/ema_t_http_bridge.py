#!/usr/bin/env python3
"""Generic HTTP bridge for EMA-T quote, broker, account, and status payloads.

The EMA-T engine invokes bridge commands with stdin JSON and expects stdout JSON.
This script preserves that contract while forwarding the payload to an HTTP
service, which can be a local broker gateway, a paid quote feed adapter, or a
TradeView companion process.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any


SCHEMA_TO_ENV = {
    "ema_t_quote_request.v1": "EMA_T_HTTP_QUOTE_URL",
    "ema_t_broker_preflight.v1": "EMA_T_HTTP_PREFLIGHT_URL",
    "ema_t_order_intent.v1": "EMA_T_HTTP_ORDER_URL",
    "ema_t_broker_account_snapshot.v1": "EMA_T_HTTP_ACCOUNT_URL",
    "ema_t_broker_order_status.v1": "EMA_T_HTTP_ORDER_STATUS_URL",
}

SCHEMA_TO_PATH = {
    "ema_t_quote_request.v1": "/quotes",
    "ema_t_broker_preflight.v1": "/preflight",
    "ema_t_order_intent.v1": "/orders",
    "ema_t_broker_account_snapshot.v1": "/account",
    "ema_t_broker_order_status.v1": "/order-status",
}

BASE_URL_ENV = "EMA_T_HTTP_BRIDGE_BASE_URL"
TOKEN_ENV = "EMA_T_HTTP_BRIDGE_TOKEN"
TIMEOUT_ENV = "EMA_T_HTTP_BRIDGE_TIMEOUT_SECONDS"


def _json_response(success: bool, **extra: Any) -> None:
    print(json.dumps({"success": success, "bridge": "ema_t_http_bridge", **extra}, ensure_ascii=False))


def _fail(error: str, code: int = 1, **extra: Any) -> None:
    _json_response(False, error=error, **extra)
    raise SystemExit(code)


def _read_payload() -> dict[str, Any]:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        _fail(f"Invalid JSON: {exc}", code=2)
    if not isinstance(payload, dict):
        _fail("Payload must be a JSON object.", code=2)
    return payload


def _join_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _target_url(schema: str) -> str:
    specific_env = SCHEMA_TO_ENV.get(schema)
    if not specific_env:
        _fail(f"Unsupported schema: {schema}", code=2, supported_schemas=sorted(SCHEMA_TO_ENV))
    specific_url = os.getenv(specific_env or "")
    if specific_url:
        return specific_url
    base_url = os.getenv(BASE_URL_ENV)
    if base_url:
        return _join_url(base_url, SCHEMA_TO_PATH[schema])
    _fail(
        f"No HTTP target configured for schema {schema}.",
        code=2,
        required_env={"specific": specific_env, "base_url": BASE_URL_ENV},
    )
    raise AssertionError("unreachable")


def _timeout_seconds() -> float:
    raw = os.getenv(TIMEOUT_ENV, "5")
    try:
        return max(0.5, float(raw))
    except ValueError:
        return 5.0


def _headers() -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "quat-master-ema-t-http-bridge/1.0",
    }
    token = os.getenv(TOKEN_ENV)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=_headers(), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=_timeout_seconds()) as response:
            raw = response.read().decode("utf-8", errors="replace")
            status_code = int(response.status)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status_code = int(exc.code)
        try:
            error_payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            error_payload = {"raw_response": raw}
        if not isinstance(error_payload, dict):
            error_payload = {"raw_response": raw}
        return {
            "success": False,
            "bridge": "ema_t_http_bridge",
            "status_code": status_code,
            "error": error_payload.get("error") or error_payload.get("message") or f"HTTP {status_code}",
            "remote_response": error_payload,
        }
    except Exception as exc:
        return {
            "success": False,
            "bridge": "ema_t_http_bridge",
            "status_code": None,
            "error": f"HTTP bridge request failed: {exc}",
        }

    try:
        decoded = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {
            "success": False,
            "bridge": "ema_t_http_bridge",
            "status_code": status_code,
            "error": "HTTP bridge response was not JSON.",
            "raw_response": raw,
        }
    if not isinstance(decoded, dict):
        return {
            "success": False,
            "bridge": "ema_t_http_bridge",
            "status_code": status_code,
            "error": "HTTP bridge response JSON must be an object.",
            "remote_response": decoded,
        }
    decoded.setdefault("success", 200 <= status_code < 300)
    decoded.setdefault("bridge", "ema_t_http_bridge")
    decoded.setdefault("status_code", status_code)
    return decoded


def main() -> int:
    payload = _read_payload()
    schema = str(payload.get("schema") or "")
    url = _target_url(schema)
    response = _post_json(url, payload)
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response.get("success") is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
