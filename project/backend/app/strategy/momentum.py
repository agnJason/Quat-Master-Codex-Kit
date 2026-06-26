"""Simple momentum strategy for demonstration."""

import sqlite3
import pandas as pd
from loguru import logger

from app.core.config import DATA_DIR


def momentum_strategy(trade_date: str, market_data: pd.DataFrame, portfolio) -> list[dict]:
    """
    Simple 20-day momentum strategy:
    - Every 5 trading days (weekly rebalance)
    - Buy top 10 stocks by 20-day momentum
    - Sell positions not in top 10
    - Equal weight allocation
    """
    # Only rebalance every 5 days
    if not hasattr(momentum_strategy, "_counter"):
        momentum_strategy._counter = 0
    momentum_strategy._counter += 1

    if momentum_strategy._counter % 5 != 0:
        return []

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Get 20-day returns for all stocks
    hist = pd.read_sql(
        """SELECT code, close, trade_date FROM daily_bars
           WHERE trade_date <= ? ORDER BY trade_date DESC
           LIMIT 200000""",
        conn, params=[trade_date]
    )
    conn.close()

    if hist.empty:
        return []

    # Compute 20-day returns
    pivot = hist.pivot_table(index="trade_date", columns="code", values="close")
    if len(pivot) < 21:
        return []

    returns = pivot.iloc[0] / pivot.iloc[20] - 1
    returns = returns.dropna()

    # Filter: must be in today's market data and have volume
    active_codes = set(market_data[market_data["volume"] > 0]["code"].tolist())
    returns = returns[returns.index.isin(active_codes)]

    # Exclude extreme movers (likely limit up/down)
    returns = returns[(returns > -0.3) & (returns < 0.5)]

    # Top 10 by momentum
    top10 = returns.sort_values(ascending=False).head(10).index.tolist()

    orders = []

    # Sell positions not in top 10
    for code in list(portfolio.positions.keys()):
        if code not in top10:
            orders.append({"code": code, "direction": "sell"})

    # Buy new positions
    target_weight = 0.09  # ~9% per stock, leave some cash
    for code in top10:
        if code not in portfolio.positions:
            orders.append({"code": code, "direction": "buy", "weight": target_weight})

    return orders
