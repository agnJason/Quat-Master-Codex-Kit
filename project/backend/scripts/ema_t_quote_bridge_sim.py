"""Dry-run realtime quote bridge for EMA-T.

Reads an ema_t_quote_request.v1 payload from stdin and writes quote JSON to
stdout. This is only a contract simulator; it does not connect to a live feed.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps({"success": False, "error": f"invalid json: {exc}"}))
        return 2

    if payload.get("schema") != "ema_t_quote_request.v1":
        print(json.dumps({"success": False, "error": "unsupported schema"}))
        return 2

    now = datetime.now(MARKET_TZ).strftime("%Y-%m-%d %H:%M:%S")
    quotes = []
    for index, raw_code in enumerate(payload.get("codes") or []):
        code = "".join(ch for ch in str(raw_code) if ch.isdigit())[:6]
        if len(code) != 6:
            continue
        quotes.append(
            {
                "code": code,
                "name": code,
                "price": round(10.0 + index * 0.01, 3),
                "datetime": now,
                "source": "quote_bridge_sim",
            }
        )

    print(json.dumps({"success": True, "mode": "sim", "quotes": quotes}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
