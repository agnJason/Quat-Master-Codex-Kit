#!/usr/bin/env python3
"""Bootstrap a usable local database from public data sources.

This script intentionally stores data in the user's local database only. It does
not require any bundled migration data.

Examples:
    PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 300 --daily-days 120 --news-pages 1
    PYTHONPATH=backend backend/venv/bin/python -m scripts.bootstrap_public_data --limit 0 --daily-days 260 --news-pages 3
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import DATA_DIR
from app.core.database import init_db
from scripts.classify_stocks_full import classify_stock
from scripts.update_daily import get_kline_tencent


DB_PATH = DATA_DIR / "quat_master.db"


def _market_for_code(code: str) -> str:
    if code.startswith(("60", "68", "90")):
        return "SH"
    if code.startswith(("00", "30", "20")):
        return "SZ"
    return ""


def _load_stock_list() -> pd.DataFrame:
    try:
        import akshare as ak
    except ImportError as exc:
        raise SystemExit(
            "akshare is required for public bootstrap. Install it with: "
            "backend/venv/bin/pip install akshare"
        ) from exc

    df = ak.stock_info_a_code_name()
    if "code" not in df.columns:
        df = df.rename(columns={df.columns[0]: "code", df.columns[1]: "name"})
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["name"] = df["name"].astype(str)
    df = df[df["code"].str.match(r"^(00|30|60|68)\d{4}$")].copy()
    df = df.drop_duplicates("code", keep="first").sort_values("code").reset_index(drop=True)
    return df[["code", "name"]]


def _save_stocks(conn: sqlite3.Connection, stocks: pd.DataFrame) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    rows = [
        (
            row.code,
            row.name,
            _market_for_code(row.code),
            None,
            None,
            1 if "ST" in row.name.upper() else 0,
            1,
            now,
        )
        for row in stocks.itertuples(index=False)
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO stocks
        (code, name, market, industry, listed_date, is_st, is_active, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()


def _save_classification_and_sectors(conn: sqlite3.Connection, stocks: pd.DataFrame) -> None:
    records = []
    sector_rows = []
    now = datetime.now().isoformat(timespec="seconds")
    for row in stocks.itertuples(index=False):
        major, minor, reason = classify_stock(row.code, row.name)
        records.append(
            {
                "code": row.code,
                "name": row.name,
                "major_category": major,
                "minor_category": minor,
                "sw_industry": "",
                "concepts": "[]",
                "classification_reason": reason,
                "updated_at": now,
            }
        )
        sector_rows.append((row.code, major))
        if minor and minor != major:
            sector_rows.append((row.code, minor))

    pd.DataFrame(records).to_sql("stock_classification", conn, if_exists="replace", index=False)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_class_code ON stock_classification(code)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_class_major ON stock_classification(major_category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_class_minor ON stock_classification(minor_category)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_sectors (
            code TEXT NOT NULL,
            sector TEXT NOT NULL,
            UNIQUE(code, sector)
        )
        """
    )
    conn.execute("DELETE FROM stock_sectors")
    conn.executemany("INSERT OR IGNORE INTO stock_sectors (code, sector) VALUES (?, ?)", sector_rows)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_sectors_sector ON stock_sectors(sector)")
    conn.commit()


def _save_daily_bars(conn: sqlite3.Connection, stocks: pd.DataFrame, days: int) -> None:
    total = len(stocks)
    saved = 0
    for idx, row in enumerate(stocks.itertuples(index=False), start=1):
        df = get_kline_tencent(row.code, days=days)
        if not df.empty:
            records = df.to_dict(orient="records")
            conn.executemany(
                """
                INSERT OR IGNORE INTO daily_bars
                (code, trade_date, open, close, high, low, volume, amount, pct_chg, turnover, amplitude)
                VALUES (:code, :trade_date, :open, :close, :high, :low, :volume, :amount, :pct_chg, :turnover, :amplitude)
                """,
                records,
            )
            saved += len(records)
        if idx % 100 == 0:
            conn.commit()
            logger.info("Daily bars progress: {}/{} stocks, {} rows", idx, total, saved)
        if idx % 10 == 0:
            time.sleep(0.1)
    conn.commit()
    logger.info("Saved {} daily bar rows", saved)


def _update_indices() -> None:
    try:
        from app.api.market import _update_indices_now

        _update_indices_now()
    except Exception as exc:
        logger.warning("Index update skipped: {}", exc)


def _collect_news(news_pages: int) -> None:
    if news_pages <= 0:
        return
    try:
        from app.data.crawlers.sentiment_collector import SentimentCollector

        SentimentCollector(db_path=DB_PATH).collect_all_news(pages=news_pages)
    except Exception as exc:
        logger.warning("News collection skipped: {}", exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap Quat Master public data")
    parser.add_argument("--limit", type=int, default=300, help="stock count for bootstrap; 0 means all")
    parser.add_argument("--daily-days", type=int, default=120, help="Tencent daily K-line days to fetch")
    parser.add_argument("--news-pages", type=int, default=0, help="news pages per source to crawl")
    parser.add_argument("--skip-daily", action="store_true", help="only initialize stocks/classification/sectors")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    stocks = _load_stock_list()
    if args.limit and args.limit > 0:
        stocks = stocks.head(args.limit).copy()

    conn = sqlite3.connect(DB_PATH)
    try:
        logger.info("Bootstrapping {} stocks into {}", len(stocks), DB_PATH)
        _save_stocks(conn, stocks)
        _save_classification_and_sectors(conn, stocks)
        if not args.skip_daily:
            _save_daily_bars(conn, stocks, days=args.daily_days)
    finally:
        conn.close()

    _update_indices()
    _collect_news(args.news_pages)
    logger.info("Bootstrap complete. Check /api/data/status after backend startup.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
