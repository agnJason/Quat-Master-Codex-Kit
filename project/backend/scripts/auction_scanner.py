"""
Pre-market Auction Scanner (竞价扫描器)
========================================
9:25竞价结束后自动运行，获取真实竞价数据并生成交易信号。

数据获取:
- 9:25:05 调用腾讯实时行情 qt.gtimg.cn (此时volume=竞价量)
- 对比前5日竞价量均值计算竞价量比
- 结合前日收盘价计算跳空幅度

执行时机:
- scheduler自动调度: 每天9:25
- 手动运行: python -m scripts.auction_scanner

输出:
- 终端打印 top10 候选
- 保存到 data/auction_live.json
- 日志写入 data/auction_log/YYYY-MM-DD.log
"""

import sys
import time
import json
import sqlite3
from pathlib import Path
from datetime import datetime, date

import requests
import pandas as pd
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.config import DATA_DIR

# Ensure log directory exists
LOG_DIR = DATA_DIR / "auction_log"
LOG_DIR.mkdir(exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
})


def fetch_auction_quotes(codes: list[str]) -> pd.DataFrame:
    """
    Fetch real-time quotes from Tencent at 9:25-9:30.
    At this moment, volume = auction volume (only trade so far).

    Returns DataFrame with: code, name, open(=auction_price), volume(=auction_vol), prev_close
    """
    results = []
    total = len(codes)

    for i in range(0, total, 50):
        batch = codes[i:i + 50]
        tc_codes = []
        for code in batch:
            prefix = "sh" if code.startswith("6") or code.startswith("9") else "sz"
            tc_codes.append(f"{prefix}{code}")

        url = f"https://qt.gtimg.cn/q={','.join(tc_codes)}"
        try:
            resp = SESSION.get(url, timeout=10)
            for line in resp.text.strip().split("\n"):
                if "~" not in line:
                    continue
                parts = line.split("~")
                if len(parts) < 50:
                    continue

                code = parts[2]
                name = parts[1]
                current = _f(parts[3])
                prev_close = _f(parts[4])
                open_price = _f(parts[5])
                volume = _f(parts[6])      # 手 (at 9:25 this = auction volume)
                amount = _f(parts[37])     # 万元
                high = _f(parts[33])
                low = _f(parts[34])
                bid1_price = _f(parts[9])  # 买一价
                ask1_price = _f(parts[19]) # 卖一价

                if open_price and prev_close and volume:
                    results.append({
                        "code": code,
                        "name": name,
                        "auction_price": open_price,
                        "auction_vol": volume,        # 手
                        "auction_amount": amount,     # 万元
                        "prev_close": prev_close,
                        "current": current,
                        "high": high,
                        "low": low,
                        "bid1": bid1_price,
                        "ask1": ask1_price,
                    })
        except Exception as e:
            logger.error(f"Fetch error batch {i}: {e}")

        # Minimal delay (need speed at 9:25)
        if i > 0 and i % 200 == 0:
            time.sleep(0.05)

    logger.info(f"Fetched quotes for {len(results)}/{total} stocks")
    return pd.DataFrame(results) if results else pd.DataFrame()


def fetch_auction_trend(code: str) -> list[dict]:
    """
    Fetch 9:15-9:25 auction price trend from East Money.
    Shows how the virtual match price evolved during auction.

    Returns list of {time, price} for the auction period.
    """
    market = "1" if code.startswith("6") or code.startswith("9") else "0"
    secid = f"{market}.{code}"

    url = "https://push2.eastmoney.com/api/qt/stock/trends2/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "ndays": "1",
        "_": int(time.time() * 1000),
    }

    try:
        resp = SESSION.get(url, params=params, timeout=5)
        data = resp.json()
        trends = data.get("data", {}).get("trends", [])

        auction_points = []
        for t in trends:
            parts = t.split(",")
            time_str = parts[0]
            # Only 9:15-9:25
            if " 09:1" in time_str or " 09:2" in time_str:
                minute = time_str.split(" ")[1]
                if minute <= "09:25":
                    auction_points.append({
                        "time": minute,
                        "price": float(parts[1]),
                    })
        return auction_points
    except Exception:
        return []


def get_historical_auction_vol(codes: list[str], days: int = 5) -> dict:
    """
    Get average first-minute volume (proxy for auction vol) from recent days.
    Uses Tencent minute data for the 5-day history.
    """
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # We use a simpler proxy: first-minute volume is stored in our minute data
    # Since we don't have minute history stored, use a fraction of daily volume
    # Typical auction vol = 0.3-1% of daily volume
    # Better: store actual auction volumes going forward

    # For now, get 5-day average daily volume and estimate auction as 0.5%
    result = {}
    for code in codes:
        row = conn.execute(
            "SELECT AVG(volume) as avg_vol FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 5",
            (code,)
        ).fetchone()
        if row and row[0]:
            # Estimate historical auction vol as 0.5% of daily
            result[code] = row[0] * 0.005
        else:
            result[code] = 0

    conn.close()
    return result


def store_auction_data(quotes: pd.DataFrame, trade_date: str, is_live: bool):
    """
    Store auction data to DB for historical backtesting.
    Only stores if is_live=True (real 9:25 data) or if no data exists for this date.
    """
    if quotes.empty:
        return

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Check if we already have data for today
    existing = conn.execute(
        "SELECT COUNT(*) FROM auction_data WHERE trade_date = ?", (trade_date,)
    ).fetchone()[0]

    if existing > 0 and not is_live:
        # Don't overwrite live data with non-live (after-hours) data
        logger.info(f"Auction data already stored for {trade_date}, skipping")
        conn.close()
        return

    if existing > 0 and is_live:
        # Overwrite with live data (more accurate)
        conn.execute("DELETE FROM auction_data WHERE trade_date = ?", (trade_date,))
        logger.info(f"Replacing auction data for {trade_date} with live data")

    # Prepare records
    records = quotes.dropna(subset=["auction_price", "prev_close", "auction_vol"]).copy()
    records["trade_date"] = trade_date
    records["gap_pct"] = (records["auction_price"] - records["prev_close"]) / records["prev_close"] * 100

    # Compute auction_vol_ratio vs 5-day avg first-minute volume
    # For now store raw, compute ratio later when we have history
    records["auction_vol_ratio"] = None

    # Insert
    insert_data = records[["code", "trade_date", "auction_price", "auction_vol",
                           "auction_amount", "prev_close", "gap_pct", "auction_vol_ratio"]]
    insert_data.to_sql("auction_data", conn, if_exists="append", index=False)
    conn.commit()
    conn.close()

    logger.info(f"Stored {len(insert_data)} auction records for {trade_date} (live={is_live})")


def backfill_auction_from_minute():
    """
    Backfill auction data from Tencent 5-day minute history.
    Call this once to seed the DB with recent auction volumes.
    """
    logger.info("Backfilling auction data from 5-day minute history...")
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    codes = pd.read_sql(
        "SELECT code FROM stocks WHERE is_active = 1 AND code > '000001'", conn
    )["code"].tolist()

    all_records = []
    total = len(codes)

    for i, code in enumerate(codes):
        prefix = "sh" if code.startswith("6") or code.startswith("9") else "sz"
        tc_code = f"{prefix}{code}"

        try:
            url = "https://web.ifzq.gtimg.cn/appstock/app/day/query"
            params = {"_var": "fdays_data", "code": tc_code}
            resp = SESSION.get(url, params=params, timeout=5)
            text = resp.text.split("=", 1)[1] if "=" in resp.text else ""
            data = json.loads(text)
            days_data = data.get("data", {}).get(tc_code, {}).get("data", [])

            for d in days_data:
                date_str = d.get("date", "")
                mins = d.get("data", [])
                prec = float(d.get("prec", 0) or 0)

                if mins and prec > 0 and date_str:
                    parts = mins[0].split(" ")
                    if len(parts) >= 3:
                        auction_price = float(parts[1])
                        auction_vol = int(parts[2])
                        total_vol = int(mins[-1].split(" ")[2]) if mins[-1] else 0
                        # Amount: auction_price * auction_vol * 100 (手→股)
                        auction_amount = auction_price * auction_vol * 100
                        gap_pct = (auction_price / prec - 1) * 100
                        trade_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"

                        all_records.append({
                            "code": code,
                            "trade_date": trade_date,
                            "auction_price": auction_price,
                            "auction_vol": auction_vol,
                            "auction_amount": auction_amount,
                            "prev_close": prec,
                            "gap_pct": gap_pct,
                            "auction_vol_ratio": None,
                        })
        except Exception:
            pass

        if (i + 1) % 200 == 0:
            logger.info(f"  Backfill progress: {i+1}/{total}, records: {len(all_records)}")
            time.sleep(0.1)

        if (i + 1) % 20 == 0:
            time.sleep(0.05)

    # Store to DB
    if all_records:
        df = pd.DataFrame(all_records)
        # Remove duplicates (keep first = earliest fetch)
        df = df.drop_duplicates(subset=["code", "trade_date"], keep="first")

        # Only insert records not already in DB
        existing = pd.read_sql("SELECT code, trade_date FROM auction_data", conn)
        if not existing.empty:
            merged = df.merge(existing, on=["code", "trade_date"], how="left", indicator=True)
            df = merged[merged["_merge"] == "left_only"].drop(columns=["_merge"])

        if not df.empty:
            df.to_sql("auction_data", conn, if_exists="append", index=False)
            logger.info(f"Backfilled {len(df)} auction records")
        else:
            logger.info("No new records to backfill")
    else:
        logger.info("No records fetched")

    conn.commit()
    conn.close()


def compute_signals(quotes: pd.DataFrame) -> pd.DataFrame:
    """Compute auction signals from real-time data."""
    if quotes.empty:
        return pd.DataFrame()

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Get MA20 for all stocks
    ma20_df = pd.read_sql(
        """SELECT code, AVG(close) as ma20
           FROM (SELECT code, close FROM daily_bars ORDER BY trade_date DESC LIMIT 100000)
           GROUP BY code""",
        conn
    ).set_index("code")["ma20"]

    # Get 5-day avg volume for auction vol comparison
    vol5_df = pd.read_sql(
        """SELECT code, AVG(volume) as vol5
           FROM (
               SELECT code, volume, trade_date FROM daily_bars
               WHERE trade_date >= (SELECT MAX(trade_date) FROM daily_bars LIMIT 1)
               ORDER BY trade_date DESC
           )
           GROUP BY code""",
        conn
    )
    # Simpler: just get 5-day avg from latest
    vol5_df = pd.read_sql(
        """SELECT code, AVG(volume) as daily_vol_5d
           FROM daily_bars
           WHERE trade_date > (SELECT date(MAX(trade_date), '-7 days') FROM daily_bars)
           GROUP BY code""",
        conn
    ).set_index("code")["daily_vol_5d"]

    conn.close()

    # Compute features
    quotes["gap_pct"] = (quotes["auction_price"] - quotes["prev_close"]) / quotes["prev_close"] * 100
    quotes["ma20"] = quotes["code"].map(ma20_df)
    quotes["above_ma20"] = (quotes["auction_price"] > quotes["ma20"]).astype(int)
    quotes["daily_vol_5d"] = quotes["code"].map(vol5_df)

    # Auction volume ratio: compare with estimated historical auction vol
    # Historical auction ≈ 0.5% of daily volume (手)
    quotes["hist_auction_vol"] = quotes["daily_vol_5d"] * 0.005
    quotes["auction_vol_ratio"] = quotes["auction_vol"] / (quotes["hist_auction_vol"] + 1)

    # Apply filters
    signals = quotes[
        (quotes["gap_pct"] > 1.0) &              # Gap up > 1%
        (quotes["gap_pct"] < 7.0) &              # Not limit-up
        (quotes["auction_vol_ratio"] > 1.5) &    # Auction vol above historical
        (quotes["above_ma20"] == 1) &            # Trend intact
        (quotes["auction_price"] > 5.0) &        # No penny stocks
        (quotes["auction_vol"] > 500)            # Min auction volume (500手=5万股)
    ].copy()

    if signals.empty:
        return pd.DataFrame()

    # Score: gap * auction_vol_ratio
    signals["score"] = signals["gap_pct"] * signals["auction_vol_ratio"]
    signals = signals.sort_values("score", ascending=False)

    return signals


def main():
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    logger.add(LOG_DIR / f"{today_str}.log", rotation="1 day")

    logger.info(f"{'='*60}")
    logger.info(f"  AUCTION SCANNER | {now.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"{'='*60}")

    # Check time window
    is_auction_window = (now.hour == 9 and 25 <= now.minute <= 29)
    if is_auction_window:
        logger.info("In 9:25-9:30 window - fetching LIVE auction data!")
    else:
        logger.warning(f"Not in auction window (current: {now.strftime('%H:%M')})")
        logger.info("Running anyway for testing/verification...")

    # Get active codes
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    codes = pd.read_sql(
        "SELECT code FROM stocks WHERE is_active = 1 AND code > '000001'",
        conn
    )["code"].tolist()
    conn.close()
    logger.info(f"Scanning {len(codes)} stocks...")

    # === Step 1: Fetch real-time auction data ===
    t0 = time.time()
    quotes = fetch_auction_quotes(codes)
    elapsed = time.time() - t0
    logger.info(f"Quotes fetched in {elapsed:.1f}s")

    if quotes.empty:
        logger.error("No quotes received!")
        return

    # === Step 1.5: Store auction data to DB ===
    store_auction_data(quotes, today_str, is_auction_window)

    # === Step 2: Compute signals ===
    signals = compute_signals(quotes)
    logger.info(f"Signals found: {len(signals)}")

    # === Step 3: Get auction trend for top picks (optional, slower) ===
    if not signals.empty and is_auction_window:
        logger.info("Fetching auction trends for top 5...")
        for _, row in signals.head(5).iterrows():
            trend = fetch_auction_trend(row["code"])
            if trend:
                prices = [p["price"] for p in trend]
                trend_direction = "UP" if prices[-1] > prices[0] else "DOWN"
                signals.loc[signals["code"] == row["code"], "trend"] = trend_direction
                logger.info(f"  {row['code']} trend: {trend[0]['price']} -> {trend[-1]['price']} ({trend_direction})")
            time.sleep(0.3)

    # === Step 4: Output results ===
    if signals.empty:
        logger.info("No signals today.")
        output = {"date": today_str, "time": now.strftime("%H:%M:%S"), "signals": [], "count": 0}
    else:
        top = signals.head(10)

        logger.info(f"\n{'='*70}")
        logger.info(f"  TOP AUCTION SIGNALS ({len(signals)} total)")
        logger.info(f"{'='*70}")
        logger.info(f"{'Code':<8} {'Name':<8} {'AuctPrice':>9} {'Gap%':>6} {'AucVol':>8} {'VolR':>5} {'Score':>7}")
        logger.info(f"{'-'*70}")

        for _, row in top.iterrows():
            logger.info(
                f"{row['code']:<8} {row['name']:<8} {row['auction_price']:>9.2f} "
                f"{row['gap_pct']:>+5.1f}% {row['auction_vol']:>8,.0f} "
                f"{row['auction_vol_ratio']:>4.1f}x {row['score']:>7.1f}"
            )

        logger.info(f"\n{'='*70}")
        logger.info(f"  BUY CANDIDATES (top 5):")
        for _, row in top.head(5).iterrows():
            logger.info(f"  >> {row['code']} {row['name']} @ {row['auction_price']:.2f} "
                       f"(gap +{row['gap_pct']:.1f}%, vol {row['auction_vol_ratio']:.1f}x)")
        logger.info(f"{'='*70}")

        # Prepare output
        output = {
            "date": today_str,
            "time": now.strftime("%H:%M:%S"),
            "is_live": is_auction_window,
            "count": len(signals),
            "signals": top[["code", "name", "auction_price", "prev_close", "gap_pct",
                           "auction_vol", "auction_vol_ratio", "score"]].round(3).to_dict(orient="records"),
        }

    # Save to file
    output_path = DATA_DIR / "auction_live.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    logger.info(f"Results saved to: {output_path}")

    return output


def _f(val):
    """Safe float conversion."""
    try:
        v = float(val)
        return v if v != 0 else None
    except (ValueError, TypeError):
        return None


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", action="store_true", help="Backfill 5-day auction history from Tencent")
    args = parser.parse_args()

    if args.backfill:
        backfill_auction_from_minute()
    else:
        main()
