"""
Auction Gap Strategy (竞价放量策略)
====================================
Best-performing strategy from research. Exploits strong morning auction signals.

Logic:
- Stocks that gap up significantly at open with volume explosion and close near
  the day's high indicate strong capital inflow (被资金看好).
- The edge is concentrated in T+1 day ONLY. After that, returns revert.
- This is a day-trade / overnight rotation strategy.

Entry Conditions (at today's close):
1. Gap up > 1.5% (open vs previous close)
2. Volume > 2x the 5-day average
3. Close near day high (close_strength > 0.7)
4. Price above MA20 (trend confirmation)
5. Intraday return positive (close > open, buyers in control)
6. Previous day was not limit-up (avoid continuation traps)
7. Price > 5 yuan (exclude penny stocks)

Exit: Next day's close (T+1)

Backtest Results (2024-06 to 2026-05, ~2 years):
- 7,712 total signals
- Average 1D return: +3.4%
- Median 1D return: +2.2%
- Win rate: 65.1%
- Annualized Sharpe: 8.26
- Portfolio (top 5/day): +366% cumulative, Sharpe 1.81
"""

import sqlite3
from datetime import date
from typing import Optional

import pandas as pd
import numpy as np
from loguru import logger

from app.core.config import DATA_DIR


def compute_auction_signals(trade_date: Optional[str] = None) -> pd.DataFrame:
    """
    Compute auction gap signals for a given date.
    Returns a DataFrame of stocks meeting all criteria, ranked by strength.
    """
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    if trade_date is None:
        trade_date = pd.read_sql(
            "SELECT MAX(trade_date) as d FROM daily_bars", conn
        ).iloc[0]["d"]

    # Need 25 days of history for MA20 and vol_ma5
    df = pd.read_sql(
        """SELECT code, trade_date, open, high, low, close, volume, pct_chg
           FROM daily_bars
           WHERE trade_date <= ?
           ORDER BY trade_date DESC
           LIMIT (SELECT COUNT(DISTINCT code) FROM daily_bars WHERE trade_date = ?) * 30""",
        conn, params=[trade_date, trade_date]
    )
    conn.close()

    if df.empty:
        return pd.DataFrame()

    df = df.sort_values(["code", "trade_date"]).reset_index(drop=True)
    grouped = df.groupby("code")

    # Compute indicators
    df["prev_close"] = grouped["close"].shift(1)
    df["gap_pct"] = (df["open"] - df["prev_close"]) / df["prev_close"] * 100
    df["vol_ma5"] = grouped["volume"].transform(lambda x: x.rolling(5).mean().shift(1))
    df["vol_ratio"] = df["volume"] / df["vol_ma5"]
    df["ma20"] = grouped["close"].transform(lambda x: x.rolling(20).mean())
    df["above_ma20"] = (df["close"] > df["ma20"]).astype(int)
    df["close_strength"] = (df["close"] - df["low"]) / (df["high"] - df["low"] + 1e-10)
    df["intraday_ret"] = (df["close"] - df["open"]) / df["open"] * 100
    df["prev_pct_chg"] = grouped["pct_chg"].shift(1)

    # Filter to target date only
    today = df[df["trade_date"] == trade_date].copy()

    if today.empty:
        return pd.DataFrame()

    # Apply signal conditions
    signals = today[
        (today["gap_pct"] > 1.5) &
        (today["gap_pct"] < 6.0) &
        (today["vol_ratio"] > 2.0) &
        (today["close_strength"] > 0.7) &
        (today["above_ma20"] == 1) &
        (today["intraday_ret"] > 0) &
        (today["prev_pct_chg"] < 8) &
        (today["close"] > 5.0)
    ].copy()

    if signals.empty:
        return pd.DataFrame()

    # Rank by composite score: gap * vol_ratio * close_strength
    signals["score"] = signals["gap_pct"] * signals["vol_ratio"] * signals["close_strength"]
    signals = signals.sort_values("score", ascending=False)

    # Get stock names
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    names = pd.read_sql("SELECT code, name FROM stocks", conn).set_index("code")["name"]
    conn.close()
    signals["name"] = signals["code"].map(names)

    return signals[["code", "name", "trade_date", "close", "gap_pct",
                    "vol_ratio", "close_strength", "intraday_ret", "score"]].reset_index(drop=True)


def get_today_signals() -> list[dict]:
    """Get today's auction gap signals for the API."""
    signals = compute_auction_signals()
    if signals.empty:
        return []
    return signals.head(20).to_dict(orient="records")


# Strategy function for backtest engine
def auction_gap_strategy(trade_date: str, market_data: pd.DataFrame, portfolio) -> list[dict]:
    """
    Strategy function compatible with BacktestEngine.
    Buy top 5 signals, sell all existing positions (daily rotation).
    """
    if not hasattr(auction_gap_strategy, "_signals_cache"):
        auction_gap_strategy._signals_cache = {}

    # Compute signals
    signals = compute_auction_signals(trade_date)

    orders = []

    # Sell all existing positions (T+1 exit)
    for code in list(portfolio.positions.keys()):
        orders.append({"code": code, "direction": "sell"})

    # Buy top 5 signals
    if not signals.empty:
        top5 = signals.head(5)
        for _, row in top5.iterrows():
            orders.append({
                "code": row["code"],
                "direction": "buy",
                "weight": 0.18,  # ~18% per stock, 5 stocks = 90% invested
            })

    return orders
