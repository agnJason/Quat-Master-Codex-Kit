#!/usr/bin/env python3
"""One-command EMA-T live/shadow readiness preflight.

The script is read-only by default. It does not place broker orders. When
``--dry-run-order`` is set it calls the bridge rehearsal endpoint with an order
rehearsal payload that must be treated as dry-run by the adapter.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib import parse, request
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.strategy import ema_t_trader as ema_t


MARKET_TZ = ZoneInfo("Asia/Shanghai")
PASS_VALUES = {"pass", "ready", "go", "shadow_ready", "live_ready", "ok"}
HOLD_VALUES = {"hold", "warmup", "off_session"}


def _now_iso() -> str:
    return datetime.now(MARKET_TZ).isoformat()


def _get_nested(item: dict[str, Any] | None, *keys: str) -> Any:
    current: Any = item or {}
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _status_from_result(result: Any) -> str:
    if not isinstance(result, dict):
        return "block"
    if result.get("success") is False:
        return "block"
    raw = str(result.get("status") or result.get("readiness") or "").lower()
    if raw in PASS_VALUES:
        return "pass"
    if raw in HOLD_VALUES:
        return "hold"
    if result.get("allowed") is True or result.get("ready") is True:
        return "pass"
    if result.get("allowed") is False or result.get("ready") is False:
        return "block"
    if raw:
        return "block"
    if result.get("success") is True:
        return "pass"
    return "block"


def _message_from_result(result: Any) -> str:
    if not isinstance(result, dict):
        return "No result returned."
    if result.get("message"):
        return str(result["message"])
    reasons = result.get("reasons")
    if isinstance(reasons, list) and reasons:
        return str(reasons[0])
    if result.get("error"):
        return str(result["error"])
    if result.get("status"):
        return str(result["status"])
    summary = result.get("summary")
    if isinstance(summary, dict) and summary.get("required_ok") is False:
        return "Required bridge checks are not ready."
    if result.get("allowed") is False:
        return "Check is not allowed."
    if result.get("ready") is False:
        return "Check is not ready."
    return "OK"


def _check(key: str, label: str, result: Any, *, required: bool = True, details: dict[str, Any] | None = None) -> dict[str, Any]:
    status = _status_from_result(result)
    return {
        "key": key,
        "label": label,
        "status": status,
        "required": required,
        "message": _message_from_result(result),
        "details": details if details is not None else (result if isinstance(result, dict) else {"result": result}),
    }


def _overall(checks: list[dict[str, Any]]) -> str:
    required = [item for item in checks if item.get("required")]
    if any(item.get("status") == "block" for item in required):
        return "block"
    if any(item.get("status") == "hold" for item in required):
        return "hold"
    return "ready"


def _api_json(api_url: str, method: str, path: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
    query = parse.urlencode({key: value for key, value in (params or {}).items() if value is not None})
    url = f"{api_url.rstrip('/')}{path}"
    if query:
        url = f"{url}?{query}"
    req = request.Request(url, method=method)
    with request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload if isinstance(payload, dict) else {"success": False, "error": "API returned non-object JSON", "raw": payload}


def _api_preflight(args: argparse.Namespace) -> dict[str, Any]:
    api = args.api_url.rstrip("/")
    checks: list[dict[str, Any]] = []
    defaults = _api_json(api, "GET", "/api/ema-t/defaults")
    watchlist_codes = defaults.get("codes") or _get_nested(defaults, "tradingview_watchlist", "codes") or []
    checks.append(_check(
        "watchlist",
        "TradingView A-share watchlist",
        {"success": bool(watchlist_codes), "status": "ready" if watchlist_codes else "missing", "message": f"{len(watchlist_codes)} codes loaded."},
        details={"codes": watchlist_codes},
    ))

    quote_status = _api_json(api, "GET", "/api/ema-t/quote-provider/status", {"provider": args.quote_provider})
    checks.append(_check("quote_provider", "Quote provider configured", quote_status))

    quote_preflight = _api_json(api, "GET", "/api/ema-t/quote-provider/preflight", {
        "provider": args.quote_provider,
        "account_name": args.account_name,
        "codes": ",".join(args.codes) if args.codes else None,
    })
    checks.append(_check("quote_preflight", "Quote freshness preflight", quote_preflight))

    broker_preflight = _api_json(api, "GET", "/api/ema-t/broker-bridge/preflight", {
        "adapter": args.adapter,
        "enforce_runtime_guard": "false",
    })
    checks.append(_check("broker_preflight", "Broker bridge preflight", broker_preflight))

    account_status = _api_json(api, "GET", "/api/ema-t/broker-account/status", {"adapter": args.adapter})
    checks.append(_check("broker_account_status", "Broker account bridge configured", account_status))

    account_reconcile = _api_json(api, "GET", "/api/ema-t/broker-account/reconcile", {
        "adapter": args.adapter,
        "account_name": args.account_name,
        "codes": ",".join(args.codes) if args.codes else None,
    }, timeout=45)
    checks.append(_check("broker_account_reconcile", "Broker account reconcile", account_reconcile))

    order_status = _api_json(api, "GET", "/api/ema-t/broker-order-status/status", {"adapter": args.adapter})
    checks.append(_check("broker_order_status", "Broker order-status bridge configured", order_status))

    rehearsal = _api_json(api, "POST", "/api/ema-t/bridge-rehearsal", {
        "adapter": args.adapter,
        "account_name": args.account_name,
        "codes": ",".join(args.codes) if args.codes else None,
        "send_order": "true" if args.dry_run_order else "false",
    }, timeout=45)
    checks.append(_check("bridge_rehearsal", "Bridge contract rehearsal", rehearsal))

    live_admission = _api_json(api, "GET", "/api/ema-t/live-admission", {
        "adapter": args.adapter,
        "quote_audit_limit": args.quote_audit_limit,
    }, timeout=45)
    checks.append(_check("live_admission", "Live admission gate", live_admission, required=False))

    go_live = _api_json(
        api,
        "POST" if args.record_snapshot else "GET",
        "/api/ema-t/go-live-report",
        {
            "adapter": args.adapter,
            "window_minutes": args.window_minutes,
            "quote_audit_limit": args.quote_audit_limit,
        },
        timeout=60,
    )
    report = go_live.get("report") if isinstance(go_live.get("report"), dict) else go_live
    checks.append(_check("go_live_report", "Go-live report", report, required=False))
    return {
        "success": True,
        "mode": "api",
        "api_url": api,
        "generated_at": _now_iso(),
        "adapter": args.adapter,
        "quote_provider": args.quote_provider,
        "dry_run_order": args.dry_run_order,
        "overall_status": _overall(checks),
        "checks": checks,
        "watchlist_codes": watchlist_codes,
        "go_live_report_id": go_live.get("report_id"),
    }


def _direct_preflight(args: argparse.Namespace) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    watchlist = ema_t.discover_tradingview_a_share_watchlist()
    codes = args.codes or watchlist.get("codes") or ema_t.DEFAULT_CODES
    checks.append(_check(
        "watchlist",
        "TradingView A-share watchlist",
        {"success": bool(codes), "status": "ready" if codes else "missing", "message": f"{len(codes)} codes loaded."},
        details={"codes": codes, "source": watchlist.get("source")},
    ))
    quote_status = ema_t.quote_provider_status(args.quote_provider)
    checks.append(_check("quote_provider", "Quote provider configured", quote_status))
    quote_preflight = ema_t.quote_provider_preflight(codes=codes, provider=args.quote_provider, account_name=args.account_name)
    checks.append(_check("quote_preflight", "Quote freshness preflight", quote_preflight))
    broker_preflight = ema_t.broker_bridge_preflight(args.adapter, enforce_runtime_guard=False)
    checks.append(_check("broker_preflight", "Broker bridge preflight", broker_preflight))
    account_status = ema_t.broker_account_status(args.adapter)
    checks.append(_check("broker_account_status", "Broker account bridge configured", account_status))
    account_reconcile = ema_t.broker_account_reconcile(args.adapter, account_name=args.account_name, codes=codes)
    checks.append(_check("broker_account_reconcile", "Broker account reconcile", account_reconcile))
    order_status = ema_t.broker_order_status_status(args.adapter)
    checks.append(_check("broker_order_status", "Broker order-status bridge configured", order_status))
    rehearsal = ema_t.bridge_contract_rehearsal(args.adapter, account_name=args.account_name, codes=codes, send_order=args.dry_run_order)
    checks.append(_check("bridge_rehearsal", "Bridge contract rehearsal", rehearsal))
    live_admission = ema_t.live_admission_status(args.adapter, quote_audit_limit=args.quote_audit_limit)
    checks.append(_check("live_admission", "Live admission gate", live_admission, required=False))
    go_live = ema_t.go_live_readiness_report(
        adapter=args.adapter,
        window_minutes=args.window_minutes,
        quote_audit_limit=args.quote_audit_limit,
    )
    checks.append(_check("go_live_report", "Go-live report", go_live, required=False))
    return {
        "success": True,
        "mode": "direct",
        "generated_at": _now_iso(),
        "adapter": args.adapter,
        "quote_provider": args.quote_provider,
        "dry_run_order": args.dry_run_order,
        "overall_status": _overall(checks),
        "checks": checks,
        "watchlist_codes": codes,
    }


def _print_text(result: dict[str, Any]) -> None:
    print(f"EMA-T Live Preflight @ {result.get('generated_at')}")
    print(f"Mode: {result.get('mode')} | Adapter: {result.get('adapter')} | Quote: {result.get('quote_provider')}")
    print(f"Overall: {result.get('overall_status')}")
    if result.get("go_live_report_id"):
        print(f"Saved go-live report id: {result.get('go_live_report_id')}")
    print("")
    for item in result.get("checks") or []:
        status = str(item.get("status") or "").upper()
        marker = "OK" if status == "PASS" else ("HOLD" if status == "HOLD" else "BLOCK")
        required = "required" if item.get("required") else "info"
        print(f"[{marker}] {item.get('label')} ({required}): {item.get('message')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="EMA-T live/shadow preflight")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--direct", action="store_true", help="read modules directly instead of the running API")
    parser.add_argument("--adapter", default="broker")
    parser.add_argument("--quote-provider", default="bridge")
    parser.add_argument("--account-name", default=ema_t.DEFAULT_ACCOUNT_NAME)
    parser.add_argument("--codes", default="", help="comma-separated stock codes; default uses TradingView watchlist/account")
    parser.add_argument("--window-minutes", type=int, default=5)
    parser.add_argument("--quote-audit-limit", type=int, default=240)
    parser.add_argument("--dry-run-order", action="store_true", help="include a dry-run order rehearsal; adapters must not place a real order")
    parser.add_argument("--record-snapshot", action="store_true", help="persist a go-live report through the API")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    args.codes = [item.strip() for item in str(args.codes or "").split(",") if item.strip()]

    try:
        result = _direct_preflight(args) if args.direct else _api_preflight(args)
    except Exception as exc:
        result = {"success": False, "overall_status": "block", "generated_at": _now_iso(), "error": str(exc)}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        _print_text(result)
        if result.get("error"):
            print(f"\nError: {result['error']}")
    return 0 if result.get("success") and result.get("overall_status") == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
