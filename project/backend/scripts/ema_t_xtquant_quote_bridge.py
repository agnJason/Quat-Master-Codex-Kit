#!/usr/bin/env python3
"""xtquant/QMT realtime quote bridge for EMA-T.

Reads an ema_t_quote_request.v1 payload from stdin and writes the standard
EMA-T quote response to stdout. This adapter is intentionally quote-only:
broker order/account bridges remain separate safety gates.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")
STUB_ENV = "EMA_T_XTQUANT_STUB_QUOTES_JSON"
ALLOW_NOW_FALLBACK_ENV = "EMA_T_XTQUANT_ALLOW_NOW_FALLBACK"
SUBSCRIBE_ENV = "EMA_T_XTQUANT_SUBSCRIBE"


def _emit(success: bool, **extra: Any) -> int:
    print(json.dumps({"success": success, "bridge": "ema_t_xtquant_quote_bridge", **extra}, ensure_ascii=False))
    return 0 if success else 1


def _read_payload() -> dict[str, Any]:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid json: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    if payload.get("schema") != "ema_t_quote_request.v1":
        raise ValueError("unsupported schema")
    return payload


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


def _xt_symbol(code: str) -> str:
    suffix = "SH" if code.startswith(("6", "9")) else "SZ"
    return f"{code}.{suffix}"


def _symbol_code(symbol: Any) -> str | None:
    return _normalize_code(str(symbol).split(".")[0])


def _parse_quote_dt(raw: Any, *, allow_now_fallback: bool = False) -> datetime | None:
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


def _normalize_tick(code: str, tick: dict[str, Any], *, allow_now_fallback: bool) -> dict[str, Any] | None:
    price = _first_number(tick, ("lastPrice", "last_price", "price", "close", "last", "newPrice"))
    if price is None:
        return None
    raw_dt = _first_value(tick, ("time", "datetime", "quote_datetime", "timestamp", "stime"))
    quote_dt = _parse_quote_dt(raw_dt, allow_now_fallback=allow_now_fallback)
    if quote_dt is None:
        return None
    return {
        "code": code,
        "name": str(_first_value(tick, ("stockName", "name", "shortName")) or code),
        "price": round(price, 4),
        "datetime": quote_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "xtquant_qmt",
        "raw_symbol": tick.get("symbol") or tick.get("code") or _xt_symbol(code),
    }


def _load_stub_ticks() -> dict[str, dict[str, Any]] | None:
    raw = os.getenv(STUB_ENV)
    if not raw:
        return None
    payload = json.loads(raw)
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = list(payload.values()) if "quotes" not in payload else payload.get("quotes") or []
    else:
        raise ValueError(f"{STUB_ENV} must be a JSON list or object")
    ticks: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        code = _normalize_code(item.get("code") or item.get("symbol"))
        if code:
            ticks[code] = item
    return ticks


def _subscribe_if_requested(xtdata: Any, symbols: list[str]) -> None:
    if os.getenv(SUBSCRIBE_ENV, "0").strip().lower() not in {"1", "true", "yes"}:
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
    _subscribe_if_requested(xtdata, symbols)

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
            tick = {**tick, "symbol": symbol}
            ticks[code] = tick
    return ticks


def main() -> int:
    try:
        payload = _read_payload()
        codes = [_normalize_code(code) for code in payload.get("codes") or []]
        selected_codes = [code for code in codes if code]
        if not selected_codes:
            return _emit(False, error="no valid stock codes requested")

        allow_now_fallback = os.getenv(ALLOW_NOW_FALLBACK_ENV, "0").strip().lower() in {"1", "true", "yes"}
        stub_ticks = _load_stub_ticks()
        ticks = stub_ticks if stub_ticks is not None else _fetch_xtquant_ticks([_xt_symbol(code) for code in selected_codes])

        quotes = []
        missing = []
        for code in selected_codes:
            quote = _normalize_tick(code, ticks.get(code) or {}, allow_now_fallback=allow_now_fallback)
            if quote:
                quotes.append(quote)
            else:
                missing.append(code)
        return _emit(
            True,
            mode="xtquant_stub" if stub_ticks is not None else "xtquant",
            quotes=quotes,
            missing_codes=missing,
            quote_count=len(quotes),
        )
    except ModuleNotFoundError as exc:
        return _emit(False, error=f"xtquant is not installed or not on PYTHONPATH: {exc}")
    except Exception as exc:
        return _emit(False, error=str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
