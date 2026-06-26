#!/usr/bin/env python3
"""Publish quotes into the local EMA-T quote feed at a fixed cadence.

This is the companion-side process for scripts/ema_t_quote_feed_server.py. It
can poll Tencent public snapshots for paper/shadow observation, poll xtquant/QMT
ticks locally, or relay quotes from a JSON file that another TradeView/QMT
collector overwrites every few seconds.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_API_BASE = "http://127.0.0.1:8000"
DEFAULT_FEED_URL = "http://127.0.0.1:8766/ema-t/push"
VALID_PROVIDERS = {"tencent", "file", "xtquant"}
XTQUANT_STUB_ENV = "EMA_T_XTQUANT_STUB_QUOTES_JSON"
XTQUANT_ALLOW_NOW_FALLBACK_ENV = "EMA_T_XTQUANT_ALLOW_NOW_FALLBACK"
XTQUANT_SUBSCRIBE_ENV = "EMA_T_XTQUANT_SUBSCRIBE"


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


def _normalize_codes(values: list[Any]) -> list[str]:
    normalized: list[str] = []
    for value in values:
        code = _normalize_code(value)
        if code and code not in normalized:
            normalized.append(code)
    return normalized


def _tc_code(code: str) -> str:
    return f"sh{code}" if code.startswith("6") else f"sz{code}"


def _xt_symbol(code: str) -> str:
    suffix = "SH" if code.startswith(("6", "9")) else "SZ"
    return f"{code}.{suffix}"


def _symbol_code(symbol: Any) -> str | None:
    return _normalize_code(str(symbol).split(".")[0])


def _parse_quote_dt(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return datetime.now(MARKET_TZ)
    text = str(raw).strip()
    if not text:
        return datetime.now(MARKET_TZ)
    if text.isdigit() and len(text) == 14:
        try:
            return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=MARKET_TZ)
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=MARKET_TZ)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=MARKET_TZ)
    return dt.astimezone(MARKET_TZ)


def _parse_xt_quote_dt(raw: Any, *, allow_now_fallback: bool = False) -> datetime | None:
    if raw is None or raw == "":
        return datetime.now(MARKET_TZ) if allow_now_fallback else None
    text = str(raw).strip()
    digits = "".join(ch for ch in text if ch.isdigit())

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S", "%Y%m%d%H%M%S%f"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=MARKET_TZ)
        except ValueError:
            pass

    if digits.startswith("20") and len(digits) >= 14:
        for length, fmt in ((17, "%Y%m%d%H%M%S%f"), (14, "%Y%m%d%H%M%S")):
            try:
                return datetime.strptime(digits[:length], fmt).replace(tzinfo=MARKET_TZ)
            except ValueError:
                pass

    try:
        value = int(float(text))
    except ValueError:
        value = None
    if value is not None:
        if value > 10_000_000_000:
            return datetime.fromtimestamp(value / 1000, MARKET_TZ)
        if 0 <= value <= 235959:
            today = datetime.now(MARKET_TZ).strftime("%Y%m%d")
            try:
                return datetime.strptime(f"{today}{value:06d}", "%Y%m%d%H%M%S").replace(tzinfo=MARKET_TZ)
            except ValueError:
                pass

    return datetime.now(MARKET_TZ) if allow_now_fallback else None


def _first_number(item: dict[str, Any], names: tuple[str, ...]) -> float | None:
    for name in names:
        if name not in item:
            continue
        try:
            value = float(item.get(name))
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def _first_value(item: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in item and item.get(name) not in (None, ""):
            return item.get(name)
    return None


def _extract_quotes(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    quotes = payload.get("quotes")
    if isinstance(quotes, dict):
        return [item for item in quotes.values() if isinstance(item, dict)]
    if isinstance(quotes, list):
        return [item for item in quotes if isinstance(item, dict)]
    if payload.get("code") or payload.get("symbol") or payload.get("stock_code"):
        return [payload]
    return []


def _normalize_quote(item: dict[str, Any]) -> dict[str, Any] | None:
    code = _normalize_code(item.get("code") or item.get("symbol") or item.get("stock_code"))
    if not code:
        return None
    price_raw = item.get("price", item.get("lastPrice", item.get("last_price")))
    try:
        price = float(price_raw)
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None
    quote_dt = _parse_quote_dt(
        item.get("datetime") or item.get("quote_datetime") or item.get("timestamp") or item.get("time")
    )
    if quote_dt is None:
        return None
    return {
        "code": code,
        "name": str(item.get("name") or item.get("stockName") or code),
        "price": price,
        "datetime": quote_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "source": str(item.get("source") or "quote_feed_publisher_file"),
    }


def _http_json(url: str, payload: dict[str, Any] | None = None, token: str | None = None, timeout: float = 5.0) -> dict[str, Any]:
    headers = {"Accept": "application/json", "User-Agent": "quat-master-ema-t-quote-feed-publisher/1.0"}
    data = None
    method = "GET"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        method = "POST"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", errors="replace")
    decoded = json.loads(raw) if raw else {}
    if not isinstance(decoded, dict):
        raise RuntimeError("HTTP response JSON must be an object")
    return decoded


def load_codes(codes_arg: str | None, api_base: str | None) -> list[str]:
    if codes_arg:
        return _normalize_codes(codes_arg.split(","))
    if not api_base:
        return []
    try:
        defaults = _http_json(f"{api_base.rstrip('/')}/api/ema-t/defaults", timeout=5)
    except Exception:
        return []
    codes = defaults.get("codes")
    return _normalize_codes(codes if isinstance(codes, list) else [])


def fetch_file_quotes(snapshot_path: Path, codes: list[str]) -> list[dict[str, Any]]:
    payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    allowed = set(codes)
    quotes: list[dict[str, Any]] = []
    for item in _extract_quotes(payload):
        quote = _normalize_quote(item)
        if quote and (not allowed or quote["code"] in allowed):
            quotes.append(quote)
    return quotes


def fetch_tencent_quotes(codes: list[str]) -> list[dict[str, Any]]:
    normalized = _normalize_codes(codes)
    if not normalized:
        return []
    params = urllib.parse.urlencode({"q": ",".join(_tc_code(code) for code in normalized)})
    request = urllib.request.Request(
        f"https://qt.gtimg.cn/?{params}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        text = response.read().decode("gbk", errors="replace")
    quotes: list[dict[str, Any]] = []
    for line in text.strip().splitlines():
        if "~" not in line:
            continue
        parts = line.split("~")
        if len(parts) < 31:
            continue
        code = _normalize_code(parts[2])
        if not code or code not in normalized:
            continue
        try:
            price = float(parts[3])
        except (TypeError, ValueError):
            continue
        quote_dt = _parse_quote_dt(parts[30])
        if price <= 0 or quote_dt is None:
            continue
        quotes.append(
            {
                "code": code,
                "name": parts[1] or code,
                "price": price,
                "datetime": quote_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "tencent_quote_feed_publisher",
            }
        )
    return quotes


def _normalize_xt_tick(code: str, tick: dict[str, Any], *, allow_now_fallback: bool) -> dict[str, Any] | None:
    price = _first_number(tick, ("lastPrice", "last_price", "price", "close", "last", "newPrice"))
    if price is None:
        return None
    raw_dt = _first_value(tick, ("time", "datetime", "quote_datetime", "timestamp", "stime"))
    quote_dt = _parse_xt_quote_dt(raw_dt, allow_now_fallback=allow_now_fallback)
    if quote_dt is None:
        return None
    return {
        "code": code,
        "name": str(_first_value(tick, ("stockName", "name", "shortName")) or code),
        "price": round(price, 4),
        "datetime": quote_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "xtquant_qmt_quote_feed_publisher",
        "raw_symbol": tick.get("symbol") or tick.get("code") or _xt_symbol(code),
    }


def _load_xtquant_stub_ticks() -> dict[str, dict[str, Any]] | None:
    raw = os.getenv(XTQUANT_STUB_ENV)
    if not raw:
        return None
    payload = json.loads(raw)
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        quote_items = payload.get("quotes") if "quotes" in payload else payload
        items = list(quote_items.values()) if isinstance(quote_items, dict) else quote_items or []
    else:
        raise ValueError(f"{XTQUANT_STUB_ENV} must be a JSON list or object")
    ticks: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        code = _normalize_code(item.get("code") or item.get("symbol"))
        if code:
            ticks[code] = item
    return ticks


def _subscribe_xtquant_if_requested(xtdata: Any, symbols: list[str]) -> None:
    if os.getenv(XTQUANT_SUBSCRIBE_ENV, "0").strip().lower() not in {"1", "true", "yes"}:
        return
    subscribe = getattr(xtdata, "subscribe_quote", None)
    if not callable(subscribe):
        return
    for symbol in symbols:
        for kwargs in ({"stock_code": symbol, "period": "tick"}, {"stock_code": symbol}, {}):
            try:
                if kwargs:
                    subscribe(**kwargs)
                else:
                    subscribe(symbol)
                break
            except TypeError:
                continue
            except Exception:
                break


def _fetch_xtquant_ticks(symbols: list[str]) -> dict[str, dict[str, Any]]:
    from xtquant import xtdata  # type: ignore

    connect = getattr(xtdata, "connect", None)
    if callable(connect):
        try:
            connect()
        except Exception:
            pass
    _subscribe_xtquant_if_requested(xtdata, symbols)

    get_full_tick = getattr(xtdata, "get_full_tick", None)
    if not callable(get_full_tick):
        raise RuntimeError("xtquant.xtdata.get_full_tick is not available")
    raw_ticks = get_full_tick(symbols)
    if not isinstance(raw_ticks, dict):
        raise RuntimeError("xtdata.get_full_tick did not return a dict")
    ticks: dict[str, dict[str, Any]] = {}
    for symbol, tick in raw_ticks.items():
        if not isinstance(tick, dict):
            continue
        code = _symbol_code(symbol)
        if code:
            ticks[code] = {**tick, "symbol": symbol}
    return ticks


def fetch_xtquant_quotes(codes: list[str]) -> list[dict[str, Any]]:
    normalized = _normalize_codes(codes)
    if not normalized:
        return []
    allow_now_fallback = os.getenv(XTQUANT_ALLOW_NOW_FALLBACK_ENV, "0").strip().lower() in {"1", "true", "yes"}
    stub_ticks = _load_xtquant_stub_ticks()
    ticks = stub_ticks if stub_ticks is not None else _fetch_xtquant_ticks([_xt_symbol(code) for code in normalized])
    quotes: list[dict[str, Any]] = []
    for code in normalized:
        quote = _normalize_xt_tick(code, ticks.get(code) or {}, allow_now_fallback=allow_now_fallback)
        if quote:
            quotes.append(quote)
    return quotes


def push_quotes(feed_url: str, quotes: list[dict[str, Any]], token: str | None = None) -> dict[str, Any]:
    payload = {
        "schema": "ema_t_quote_feed_push.v1",
        "created_at": datetime.now(MARKET_TZ).isoformat(timespec="seconds"),
        "quotes": quotes,
    }
    return _http_json(feed_url, payload=payload, token=token, timeout=5)


def run_once(provider: str, codes: list[str], feed_url: str, snapshot_path: Path | None, token: str | None) -> dict[str, Any]:
    if provider == "file":
        if snapshot_path is None:
            raise RuntimeError("--snapshot-path is required for provider=file")
        quotes = fetch_file_quotes(snapshot_path, codes)
    elif provider == "tencent":
        quotes = fetch_tencent_quotes(codes)
    elif provider == "xtquant":
        quotes = fetch_xtquant_quotes(codes)
    else:
        raise RuntimeError(f"Unsupported provider: {provider}")
    push_result = push_quotes(feed_url, quotes, token=token) if quotes else {"success": False, "stored": 0, "error": "No quotes fetched"}
    return {
        "success": bool(quotes) and push_result.get("success") is not False,
        "provider": provider,
        "codes": codes,
        "quotes": len(quotes),
        "push": push_result,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish quotes to the EMA-T local quote feed.")
    parser.add_argument("--provider", choices=sorted(VALID_PROVIDERS), default=os.getenv("EMA_T_QUOTE_FEED_PUBLISHER_PROVIDER", "tencent"))
    parser.add_argument("--codes", default=os.getenv("EMA_T_QUOTE_FEED_CODES"))
    parser.add_argument("--api-base", default=os.getenv("EMA_T_API_BASE_URL", DEFAULT_API_BASE))
    parser.add_argument("--feed-url", default=os.getenv("EMA_T_QUOTE_FEED_PUSH_URL", DEFAULT_FEED_URL))
    parser.add_argument("--feed-token", default=os.getenv("EMA_T_QUOTE_FEED_TOKEN"))
    parser.add_argument("--snapshot-path", default=os.getenv("EMA_T_QUOTE_FEED_SOURCE_PATH"))
    parser.add_argument("--interval-seconds", type=float, default=float(os.getenv("EMA_T_QUOTE_FEED_INTERVAL_SECONDS", "5")))
    parser.add_argument("--iterations", type=int, default=int(os.getenv("EMA_T_QUOTE_FEED_ITERATIONS", "0")))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    codes = load_codes(args.codes, args.api_base)
    if args.provider == "tencent" and not codes:
        print(json.dumps({"success": False, "error": "No codes available for Tencent polling."}, ensure_ascii=False))
        return 2
    snapshot_path = Path(args.snapshot_path).expanduser() if args.snapshot_path else None
    iteration = 0
    last_success = False
    while True:
        iteration += 1
        try:
            result = run_once(args.provider, codes, args.feed_url, snapshot_path, args.feed_token)
        except (urllib.error.URLError, OSError, RuntimeError, ValueError, ModuleNotFoundError, json.JSONDecodeError) as exc:
            result = {"success": False, "provider": args.provider, "codes": codes, "quotes": 0, "error": str(exc)}
        result["iteration"] = iteration
        print(json.dumps(result, ensure_ascii=False), flush=True)
        last_success = bool(result.get("success"))
        if args.iterations and iteration >= args.iterations:
            return 0 if last_success else 1
        time.sleep(max(0.1, args.interval_seconds))


if __name__ == "__main__":
    raise SystemExit(main())
