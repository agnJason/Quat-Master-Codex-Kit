#!/usr/bin/env python3
"""Generate a reproducible EMA-T optimization report for the TradingView A-share list."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import DATA_DIR
from app.strategy import ema_t_trader as ema_t


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate EMA-T optimization report JSON")
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--output", default=str(DATA_DIR / "ema_t_optimization_report.json"))
    args = parser.parse_args()

    watchlist = ema_t.discover_tradingview_a_share_watchlist()
    codes = watchlist.get("codes") or ema_t.DEFAULT_CODES
    base_params = {
        "codes": codes,
        "ema_span": 20,
        "threshold_pct": 3.0,
        "required_crosses": 2,
        "t_lot": 100,
        "initial_lots": 5,
        "max_daily_t": 5,
        "lookback_days": 10,
        "entry_wait_minutes": 0,
        "stop_open_before_close_minutes": 0,
        "execution_adapter": ema_t.PAPER_ADAPTER,
    }
    report = ema_t.optimization_report(
        codes=codes,
        start_date=args.start_date,
        end_date=args.end_date,
        base_params=base_params,
    )
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    rec = report.get("recommendations") or {}
    print(json.dumps({
        "success": report.get("success"),
        "output": str(output),
        "codes": report.get("codes"),
        "start_date": report.get("start_date"),
        "end_date": report.get("end_date"),
        "profit": rec.get("profit"),
        "win_rate": rec.get("win_rate"),
        "robust": rec.get("robust"),
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
