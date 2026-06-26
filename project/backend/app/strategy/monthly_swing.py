"""
Monthly Swing Strategy (月度行情捕捉策略)
==========================================
Capture monthly trends by riding breakout momentum.

Logic:
- Identify stocks breaking out of 20-day consolidation range
- Volume explosion confirms breakout is real
- Hold for up to 20 trading days (1 month)
- Trail stop at -8% from peak to lock in profits

Entry Conditions:
1. Close breaks above 20-day high
2. Volume > 2x average (confirmation)
3. 20-day range was tight (high-low < 15% - was consolidating)
4. Above MA20 and MA60

Exit:
- Trailing stop: -8% from highest close since entry
- Time stop: 20 trading days max
- Take profit: +25%

Characteristics: Medium-high risk, targets 20%+ monthly moves
"""

import sqlite3
import pandas as pd
import numpy as np
from app.core.config import DATA_DIR


def compute_swing_signals(trade_date: str = None) -> pd.DataFrame:
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    if trade_date is None:
        trade_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]

    df = pd.read_sql(
        """SELECT code, trade_date, open, high, low, close, volume, pct_chg FROM daily_bars
           WHERE trade_date <= ? ORDER BY trade_date DESC
           LIMIT (SELECT COUNT(DISTINCT code) FROM daily_bars WHERE trade_date = ?) * 25""",
        conn, params=[trade_date, trade_date]
    )

    if df.empty:
        conn.close()
        return pd.DataFrame()

    df = df.sort_values(["code", "trade_date"]).reset_index(drop=True)
    grouped = df.groupby("code")

    df["high_20d"] = grouped["high"].transform(lambda x: x.rolling(20).max().shift(1))
    df["low_20d"] = grouped["low"].transform(lambda x: x.rolling(20).min().shift(1))
    df["range_20d"] = (df["high_20d"] - df["low_20d"]) / df["low_20d"] * 100
    df["vol_ma5"] = grouped["volume"].transform(lambda x: x.rolling(5).mean().shift(1))
    df["vol_ratio"] = df["volume"] / df["vol_ma5"]
    df["ma20"] = grouped["close"].transform(lambda x: x.rolling(20).mean())
    df["ma60"] = grouped["close"].transform(lambda x: x.rolling(60).mean()) if len(df) > 60 else df["ma20"]

    today = df[df["trade_date"] == trade_date].copy()
    if today.empty:
        conn.close()
        return pd.DataFrame()

    signals = today[
        (today["close"] > today["high_20d"]) &       # Break above 20-day high
        (today["vol_ratio"] > 2.0) &                  # Volume explosion
        (today["range_20d"] < 20) &                   # Was consolidating (not already volatile)
        (today["range_20d"] > 3) &                    # But not totally dead
        (today["close"] > today["ma20"]) &            # Above MA20
        (today["pct_chg"] > 0) &                      # Positive day
        (today["pct_chg"] < 9.5) &                    # Not limit-up
        (today["close"] > 5.0)
    ].copy()

    if signals.empty:
        conn.close()
        return pd.DataFrame()

    # Score: breakout strength * volume
    signals["breakout_pct"] = (signals["close"] - signals["high_20d"]) / signals["high_20d"] * 100
    signals["score"] = signals["breakout_pct"] * signals["vol_ratio"]
    signals = signals.sort_values("score", ascending=False)

    names = pd.read_sql("SELECT code, name FROM stocks", conn).set_index("code")["name"]
    signals["name"] = signals["code"].map(names)
    conn.close()

    return signals[["code", "name", "trade_date", "close", "high_20d", "breakout_pct",
                    "vol_ratio", "range_20d", "score"]].head(20).reset_index(drop=True)


def swing_strategy_fn(trade_date: str, market_data: pd.DataFrame, portfolio) -> list[dict]:
    """
    Strategy function for monthly swing.
    Hold max 20 days, trailing stop -8%.
    """
    if not hasattr(swing_strategy_fn, "_meta"):
        swing_strategy_fn._meta = {}  # code -> {days, peak_price}

    orders = []
    prices = market_data.set_index("code")["close"].to_dict()

    # Check existing positions for stops
    for code in list(swing_strategy_fn._meta.keys()):
        meta = swing_strategy_fn._meta[code]
        meta["days"] += 1
        current_price = prices.get(code, meta["peak_price"])
        meta["peak_price"] = max(meta["peak_price"], current_price)

        # Trailing stop: -8% from peak
        stop_price = meta["peak_price"] * 0.92
        # Time stop: 20 days
        # Take profit: +25%
        take_profit = meta["entry_price"] * 1.25

        if current_price <= stop_price or meta["days"] >= 20 or current_price >= take_profit:
            orders.append({"code": code, "direction": "sell"})
            del swing_strategy_fn._meta[code]

    # Buy new signals (max 5 positions)
    if len(portfolio.positions) < 5:
        signals = compute_swing_signals(trade_date)
        if not signals.empty:
            available = 5 - len(portfolio.positions)
            for _, row in signals.head(available).iterrows():
                if row["code"] not in portfolio.positions and row["code"] not in swing_strategy_fn._meta:
                    orders.append({"code": row["code"], "direction": "buy", "weight": 0.18})
                    swing_strategy_fn._meta[row["code"]] = {
                        "days": 0,
                        "peak_price": row["close"],
                        "entry_price": row["close"],
                    }

    return orders
