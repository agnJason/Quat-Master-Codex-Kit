#!/usr/bin/env python3
"""Local HTTP quote feed for EMA-T 5s bridge validation.

The feed is a tiny localhost "quote inbox". A TradeView companion, QMT helper,
or any other local collector can push fresh quotes into it. EMA-T then reads
them through scripts/ema_t_http_bridge.py using the normal quote bridge contract.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766
TOKEN_ENV = "EMA_T_QUOTE_FEED_TOKEN"
SNAPSHOT_PATH_ENV = "EMA_T_QUOTE_FEED_SNAPSHOT_PATH"


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _normalize_code(raw: Any) -> str | None:
    code = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return code if len(code) == 6 else None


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
        "source": str(item.get("source") or "local_quote_feed"),
    }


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


def _load_snapshot(path: Path | None) -> dict[str, dict[str, Any]]:
    if not path or not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    quotes: dict[str, dict[str, Any]] = {}
    for item in _extract_quotes(payload):
        quote = _normalize_quote(item)
        if quote:
            quotes[quote["code"]] = quote
    return quotes


def _save_snapshot(path: Path | None, quotes: dict[str, dict[str, Any]]) -> None:
    if not path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"success": True, "quotes": list(quotes.values())}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class QuoteFeedServer(HTTPServer):
    def __init__(self, server_address: tuple[str, int], snapshot_path: Path | None):
        super().__init__(server_address, EmaTQuoteFeedHandler)
        self.snapshot_path = snapshot_path
        self.quotes: dict[str, dict[str, Any]] = _load_snapshot(snapshot_path)
        self.last_push_at: str | None = None
        self.last_push_codes: list[str] = []
        self.last_push_stored = 0
        self.last_push_rejected = 0


class EmaTQuoteFeedHandler(BaseHTTPRequestHandler):
    server_version = "EmaTQuoteFeed/1.0"

    @property
    def feed_server(self) -> QuoteFeedServer:
        return self.server  # type: ignore[return-value]

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = _json_bytes({"feed": "ema_t_quote_feed_server", **payload})
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = os.getenv(TOKEN_ENV)
        if expected and self.headers.get("Authorization") != f"Bearer {expected}":
            self._send_json(401, {"success": False, "error": "Unauthorized"})
            return False
        return True

    def _read_json(self) -> dict[str, Any] | list[Any] | None:
        if not self._authorized():
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"success": False, "error": "Invalid Content-Length"})
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            self._send_json(400, {"success": False, "error": f"Invalid JSON: {exc}"})
            return None

    def _leaf(self) -> str:
        return urlparse(self.path).path.rstrip("/").rsplit("/", 1)[-1]

    def _request_codes(self) -> list[str]:
        query = parse_qs(urlparse(self.path).query)
        raw_values = query.get("codes") or []
        codes: list[str] = []
        for raw_value in raw_values:
            for raw_code in raw_value.split(","):
                code = _normalize_code(raw_code)
                if code and code not in codes:
                    codes.append(code)
        return codes

    def _refresh_snapshot(self) -> None:
        self.feed_server.quotes.update(_load_snapshot(self.feed_server.snapshot_path))

    def do_GET(self) -> None:
        leaf = self._leaf()
        if leaf == "health":
            self._refresh_snapshot()
            self._send_json(
                200,
                {
                    "success": True,
                    "status": "ok",
                    "quote_count": len(self.feed_server.quotes),
                    "snapshot_path": str(self.feed_server.snapshot_path) if self.feed_server.snapshot_path else None,
                    "last_push_at": self.feed_server.last_push_at,
                    "last_push_codes": self.feed_server.last_push_codes,
                    "last_push_stored": self.feed_server.last_push_stored,
                    "last_push_rejected": self.feed_server.last_push_rejected,
                },
            )
            return
        if leaf == "snapshot":
            if not self._authorized():
                return
            self._refresh_snapshot()
            codes = self._request_codes()
            quotes = [
                quote
                for code, quote in sorted(self.feed_server.quotes.items())
                if not codes or code in codes
            ]
            self._send_json(200, {"success": True, "quotes": quotes, "quote_count": len(quotes)})
            return
        self._send_json(404, {"success": False, "error": f"Unsupported GET path: {self.path}"})

    def do_POST(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        leaf = self._leaf()
        if leaf == "push":
            self._handle_push(payload)
            return
        if leaf == "quotes":
            self._handle_quotes(payload)
            return
        self._send_json(404, {"success": False, "error": f"Unsupported POST path: {self.path}"})

    def _handle_push(self, payload: Any) -> None:
        stored: list[str] = []
        rejected = 0
        for item in _extract_quotes(payload):
            quote = _normalize_quote(item)
            if not quote:
                rejected += 1
                continue
            self.feed_server.quotes[quote["code"]] = quote
            stored.append(quote["code"])
        now = datetime.now(MARKET_TZ)
        self.feed_server.last_push_at = now.isoformat(timespec="seconds")
        self.feed_server.last_push_codes = stored
        self.feed_server.last_push_stored = len(stored)
        self.feed_server.last_push_rejected = rejected
        _save_snapshot(self.feed_server.snapshot_path, self.feed_server.quotes)
        self._send_json(
            200 if stored else 400,
            {
                "success": bool(stored),
                "mode": "push",
                "stored": len(stored),
                "codes": stored,
                "rejected": rejected,
                "quote_count": len(self.feed_server.quotes),
            },
        )

    def _handle_quotes(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            self._send_json(400, {"success": False, "error": "Quote request must be a JSON object."})
            return
        if payload.get("schema") != "ema_t_quote_request.v1":
            self._send_json(400, {"success": False, "error": f"Unsupported schema: {payload.get('schema')}"})
            return
        self._refresh_snapshot()
        requested = []
        for raw_code in payload.get("codes") or []:
            code = _normalize_code(raw_code)
            if code and code not in requested:
                requested.append(code)
        quotes = [self.feed_server.quotes[code] for code in requested if code in self.feed_server.quotes]
        missing_codes = [code for code in requested if code not in self.feed_server.quotes]
        self._send_json(
            200,
            {
                "success": True,
                "mode": "quote_feed",
                "quotes": quotes,
                "missing_codes": missing_codes,
                "quote_count": len(quotes),
            },
        )

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.getenv("EMA_T_QUOTE_FEED_VERBOSE"):
            super().log_message(fmt, *args)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a local EMA-T quote feed server.")
    parser.add_argument("--host", default=os.getenv("EMA_T_QUOTE_FEED_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("EMA_T_QUOTE_FEED_PORT", str(DEFAULT_PORT))))
    parser.add_argument("--snapshot-path", default=os.getenv(SNAPSHOT_PATH_ENV))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    snapshot_path = Path(args.snapshot_path).expanduser() if args.snapshot_path else None
    server = QuoteFeedServer((args.host, args.port), snapshot_path)
    ready = {
        "success": True,
        "feed": "ema_t_quote_feed_server",
        "host": server.server_address[0],
        "port": server.server_address[1],
        "base_url": f"http://{server.server_address[0]}:{server.server_address[1]}/ema-t",
        "snapshot_path": str(snapshot_path) if snapshot_path else None,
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
