"""
Update daily bars using Tencent Finance API (no IP blocking).
Fetches data from last available date to today for all active stocks.

Usage:
    cd backend
    source venv/bin/activate
    python -m scripts.update_daily
"""

import sys
import time
import random
import sqlite3
from pathlib import Path
from datetime import date, datetime

import requests
import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.config import DATA_DIR

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
})


def get_kline_tencent(code: str, days: int = 60) -> pd.DataFrame:
    """
    Get daily kline from Tencent Finance (web.ifzq.gtimg.cn).
    This API does NOT block IPs.
    """
    # Tencent uses sh/sz prefix
    prefix = "sh" if code.startswith("6") or code.startswith("9") else "sz"
    symbol = f"{prefix}{code}"

    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    params = {
        "_var": f"kline_dayqfq{symbol}",
        "param": f"{symbol},day,,,{days},qfq",
    }

    try:
        resp = SESSION.get(url, params=params, timeout=10)
        text = resp.text

        # Parse JSONP response
        import json
        json_str = text.split("=", 1)[1] if "=" in text else text
        data = json.loads(json_str)

        stock_data = data.get("data", {}).get(symbol, {})
        # Try qfqday (前复权) first, then day
        klines = stock_data.get("qfqday") or stock_data.get("day", [])

        if not klines:
            return pd.DataFrame()

        records = []
        for k in klines:
            if len(k) >= 6:
                records.append({
                    "code": code,
                    "trade_date": k[0],
                    "open": float(k[1]),
                    "close": float(k[2]),
                    "high": float(k[3]),
                    "low": float(k[4]),
                    "volume": int(float(k[5])),
                    "amount": 0.0,
                    "pct_chg": 0.0,
                    "turnover": 0.0,
                    "amplitude": 0.0,
                })

        if records:
            df = pd.DataFrame(records)
            # Compute pct_chg
            df = df.sort_values("trade_date").reset_index(drop=True)
            df["pct_chg"] = df["close"].pct_change() * 100
            df.iloc[0, df.columns.get_loc("pct_chg")] = 0
            return df

        return pd.DataFrame()
    except Exception as e:
        logger.error(f"Error fetching {code}: {e}")
        return pd.DataFrame()


def main():
    db_path = DATA_DIR / "quat_master.db"
    conn = sqlite3.connect(db_path)

    # Clean up any partial data from failed previous run
    conn.execute("DELETE FROM daily_bars WHERE trade_date > '2026-04-30' AND code IN (SELECT code FROM daily_bars WHERE trade_date > '2026-04-30' GROUP BY code HAVING COUNT(*) < 5)")
    conn.commit()

    # Get last date in DB
    last_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]
    logger.info(f"Last date in DB: {last_date}")
    logger.info(f"Today: {date.today().isoformat()}")

    # Get all active codes
    codes = pd.read_sql(
        "SELECT code FROM stocks WHERE is_active = 1",
        conn
    )["code"].tolist()
    logger.info(f"Active stocks: {len(codes)}")

    # Calculate days to fetch
    last_dt = datetime.strptime(last_date, "%Y-%m-%d")
    days_gap = (datetime.now() - last_dt).days + 5
    logger.info(f"Fetching last {days_gap} days of data...")

    # Fetch data
    new_records = 0
    errors = 0
    batch_records = []

    for i, code in enumerate(codes):
        df = get_kline_tencent(code, days=days_gap)

        if not df.empty:
            # Only keep records after last_date
            df = df[df["trade_date"] > last_date]
            if not df.empty:
                batch_records.append(df)
                new_records += len(df)
        else:
            errors += 1

        # Batch insert every 200 stocks
        if (i + 1) % 200 == 0:
            if batch_records:
                combined = pd.concat(batch_records, ignore_index=True)
                combined.to_sql("daily_bars", conn, if_exists="append", index=False)
                batch_records = []
                conn.commit()
            logger.info(f"  Progress: {i+1}/{len(codes)}, new records: {new_records}, errors: {errors}")

        # Minimal throttle (tencent doesn't block but be polite)
        if (i + 1) % 10 == 0:
            time.sleep(0.1)

    # Final batch
    if batch_records:
        combined = pd.concat(batch_records, ignore_index=True)
        combined.to_sql("daily_bars", conn, if_exists="append", index=False)
        conn.commit()

    # Rebuild index
    try:
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_code_date ON daily_bars(code, trade_date)")
    except Exception:
        pass  # May fail if duplicates exist
    conn.close()

    logger.info(f"=== Update complete ===")
    logger.info(f"New records: {new_records}")
    logger.info(f"Errors: {errors}")


if __name__ == "__main__":
    main()
