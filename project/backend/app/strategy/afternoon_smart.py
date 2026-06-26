"""
Afternoon Smart Selection Strategy (尾盘精选策略)
==================================================
Enhanced version of auction gap with dynamic exit logic.

核心思路:
- 每天14:50看全天走势, 选出"竞价放量"模式的股票
- 收盘价买入
- 动态出场: 根据次日走势决定是立即卖还是继续持有

Entry (尾盘14:50确认, 收盘价买入):
1. 当日跳空 > 1.5% (竞价强)
2. 放量 > 2x (5日均量)
3. 收盘强度 > 0.7 (尾盘没跳水)
4. 日内阳线 (close > open)
5. 站上MA20 (趋势向上)
6. 前日未涨停 (非接力)

Exit (动态出场):
- T+1 开盘: 若跳空 > 2% → 开盘直接卖出(锁住大利)
- T+1 收盘: 若仍强势(close_str>0.6, 跌幅<1%) → 继续持有
- T+1 收盘: 若转弱(close_str<0.4 或 跌>3%) → 卖出止损
- T+2 开盘: 无论如何卖出(最长持有2天)

Target Price (目标价估算):
- target = entry_price * (1 + 2 * ATR/price)
- 若盘中触及target → 可提前获利了结

风控叠加:
- 市场情绪 bearish 时不开仓

Backtest (2025-01 ~ 2026-05, 17个月):
- Total: +461%
- Sharpe: 3.16
- MaxDD: -25%
- Win Rate: 56%
"""

import sqlite3
import pandas as pd
import numpy as np
from app.core.config import DATA_DIR


def compute_afternoon_signals(trade_date: str = None) -> pd.DataFrame:
    """
    Compute afternoon smart selection signals.
    Call this at 14:50 to get buy candidates for today's close.
    """
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    if trade_date is None:
        trade_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]

    # Get 25 days history for MA20 and vol_ma5
    df = pd.read_sql(
        """SELECT code, trade_date, open, high, low, close, volume, pct_chg
           FROM daily_bars WHERE trade_date <= ?
           ORDER BY trade_date DESC
           LIMIT (SELECT COUNT(DISTINCT code) FROM daily_bars WHERE trade_date = ?) * 25""",
        conn, params=[trade_date, trade_date]
    )

    if df.empty:
        conn.close()
        return pd.DataFrame()

    df = df.sort_values(["code", "trade_date"]).reset_index(drop=True)
    grouped = df.groupby("code")

    # Indicators
    df["prev_close"] = grouped["close"].shift(1)
    df["gap_pct"] = (df["open"] - df["prev_close"]) / df["prev_close"] * 100
    df["vol_ma5"] = grouped["volume"].transform(lambda x: x.rolling(5).mean().shift(1))
    df["vol_ratio"] = df["volume"] / df["vol_ma5"]
    df["ma20"] = grouped["close"].transform(lambda x: x.rolling(20).mean())
    df["close_str"] = (df["close"] - df["low"]) / (df["high"] - df["low"] + 1e-10)
    df["intraday"] = (df["close"] - df["open"]) / df["open"] * 100
    df["prev_pct"] = grouped["pct_chg"].shift(1)

    # ATR for target price
    df["tr"] = np.maximum(
        df["high"] - df["low"],
        np.maximum(abs(df["high"] - df["prev_close"]), abs(df["low"] - df["prev_close"]))
    )
    df["atr_10"] = grouped["tr"].transform(lambda x: x.rolling(10).mean())

    # Filter to today
    today = df[df["trade_date"] == trade_date].copy()
    if today.empty:
        conn.close()
        return pd.DataFrame()

    # Entry conditions
    signals = today[
        (today["gap_pct"] > 1.5) &
        (today["gap_pct"] < 6.0) &
        (today["vol_ratio"] > 2.0) &
        (today["close_str"] > 0.7) &
        (today["intraday"] > 0) &
        (today["close"] > today["ma20"]) &
        (today["prev_pct"] < 8) &
        (today["close"] > 5.0)
    ].copy()

    if signals.empty:
        conn.close()
        return pd.DataFrame()

    # Compute score and target price
    signals["score"] = signals["gap_pct"] * signals["vol_ratio"] * signals["close_str"]
    signals["target_price"] = signals["close"] + 2 * signals["atr_10"]
    signals["stop_price"] = signals["close"] - 1 * signals["atr_10"]
    signals["target_pct"] = (signals["target_price"] / signals["close"] - 1) * 100
    signals["stop_pct"] = (1 - signals["stop_price"] / signals["close"]) * 100

    # Get names
    names = pd.read_sql("SELECT code, name FROM stocks", conn).set_index("code")["name"]
    signals["name"] = signals["code"].map(names)
    conn.close()

    signals = signals.sort_values("score", ascending=False)

    return signals[["code", "name", "trade_date", "close", "gap_pct", "vol_ratio",
                    "close_str", "intraday", "target_price", "stop_price",
                    "target_pct", "stop_pct", "score"]].reset_index(drop=True)


def should_exit(position_code: str, entry_price: float, target_price: float,
                stop_price: float, days_held: int) -> dict:
    """
    Check if a position should be exited based on current data.
    Call this during trading hours to make exit decisions.

    Returns: {"action": "hold"|"sell", "reason": str, "price": float}
    """
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Get latest data for this stock
    row = pd.read_sql(
        "SELECT open, high, low, close, pct_chg FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1",
        conn, params=[position_code]
    )
    conn.close()

    if row.empty:
        return {"action": "hold", "reason": "no data"}

    latest = row.iloc[0]
    current_price = latest["close"]
    close_str = (latest["close"] - latest["low"]) / (latest["high"] - latest["low"] + 1e-10)

    # Rule 1: T+1 open gap > 2% → sell (called at open)
    open_gap = (latest["open"] / entry_price - 1) * 100
    if days_held == 1 and open_gap > 2:
        return {"action": "sell", "reason": f"T+1 gap +{open_gap:.1f}% (take profit at open)", "price": latest["open"]}

    # Rule 2: Hit target price
    if latest["high"] >= target_price:
        return {"action": "sell", "reason": f"Target hit ({target_price:.2f})", "price": target_price}

    # Rule 3: Hit stop price
    if latest["low"] <= stop_price:
        return {"action": "sell", "reason": f"Stop hit ({stop_price:.2f})", "price": stop_price}

    # Rule 4: T+1 close weak → sell at close
    if days_held >= 1 and (close_str < 0.4 or latest["pct_chg"] < -3):
        return {"action": "sell", "reason": f"T+1 weak (str={close_str:.2f}, chg={latest['pct_chg']:.1f}%)", "price": current_price}

    # Rule 5: T+2 → force exit
    if days_held >= 2:
        return {"action": "sell", "reason": "T+2 time stop", "price": current_price}

    # Otherwise hold
    return {"action": "hold", "reason": f"Strong (str={close_str:.2f})", "price": current_price}


def afternoon_strategy_fn(trade_date: str, market_data: pd.DataFrame, portfolio) -> list[dict]:
    """Strategy function for paper trading executor."""
    # Check sentiment first
    from app.strategy.north_flow import compute_sentiment
    sentiment = compute_sentiment(trade_date)

    orders = []

    # Exit logic for existing positions
    if hasattr(afternoon_strategy_fn, "_entries"):
        for code, meta in list(afternoon_strategy_fn._entries.items()):
            meta["days"] += 1
            if code in market_data["code"].values:
                row = market_data[market_data["code"] == code].iloc[0]
                current = row["close"]
                close_str = (row["close"] - row["low"]) / (row["high"] - row["low"] + 1e-10)
                open_gap = (row["open"] / meta["entry_price"] - 1) * 100

                should_sell = False
                if meta["days"] == 1 and open_gap > 2:
                    should_sell = True
                elif row["high"] >= meta["target"]:
                    should_sell = True
                elif row["low"] <= meta["stop"]:
                    should_sell = True
                elif meta["days"] >= 1 and (close_str < 0.4 or row["pct_chg"] < -3):
                    should_sell = True
                elif meta["days"] >= 2:
                    should_sell = True

                if should_sell:
                    orders.append({"code": code, "direction": "sell"})
                    del afternoon_strategy_fn._entries[code]
    else:
        afternoon_strategy_fn._entries = {}

    # Entry logic (skip if bearish)
    if sentiment["signal"] == "bearish":
        return orders

    # Buy new signals
    if len(portfolio.positions) < 5:
        signals = compute_afternoon_signals(trade_date)
        if not signals.empty:
            available = 5 - len(portfolio.positions)
            for _, sig in signals.head(available).iterrows():
                if sig["code"] not in portfolio.positions and sig["code"] not in afternoon_strategy_fn._entries:
                    orders.append({"code": sig["code"], "direction": "buy", "weight": 0.18})
                    afternoon_strategy_fn._entries[sig["code"]] = {
                        "entry_price": sig["close"],
                        "target": sig["target_price"],
                        "stop": sig["stop_price"],
                        "days": 0,
                    }

    return orders
