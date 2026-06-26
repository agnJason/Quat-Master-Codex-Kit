"""Event-driven backtest engine."""

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

import pandas as pd
import numpy as np
from loguru import logger

from app.core.config import DATA_DIR


@dataclass
class Position:
    code: str
    shares: int
    avg_cost: float
    current_price: float = 0.0

    @property
    def market_value(self) -> float:
        return self.shares * self.current_price

    @property
    def pnl(self) -> float:
        return (self.current_price - self.avg_cost) * self.shares

    @property
    def pnl_pct(self) -> float:
        if self.avg_cost == 0:
            return 0
        return (self.current_price / self.avg_cost - 1) * 100


@dataclass
class Trade:
    date: str
    code: str
    direction: str  # "buy" or "sell"
    price: float
    shares: int
    amount: float
    commission: float


@dataclass
class Portfolio:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    trades: list[Trade] = field(default_factory=list)
    nav_history: list[dict] = field(default_factory=list)

    @property
    def total_market_value(self) -> float:
        return sum(p.market_value for p in self.positions.values())

    @property
    def total_nav(self) -> float:
        return self.cash + self.total_market_value

    def buy(self, date: str, code: str, price: float, shares: int, commission_rate: float = 0.0003):
        amount = price * shares
        commission = max(amount * commission_rate, 5.0)
        total_cost = amount + commission

        if total_cost > self.cash:
            return False

        self.cash -= total_cost

        if code in self.positions:
            pos = self.positions[code]
            total_shares = pos.shares + shares
            pos.avg_cost = (pos.avg_cost * pos.shares + price * shares) / total_shares
            pos.shares = total_shares
        else:
            self.positions[code] = Position(code=code, shares=shares, avg_cost=price)

        self.trades.append(Trade(
            date=date, code=code, direction="buy",
            price=price, shares=shares, amount=amount, commission=commission
        ))
        return True

    def sell(self, date: str, code: str, price: float, shares: int, commission_rate: float = 0.0003):
        if code not in self.positions or self.positions[code].shares < shares:
            return False

        amount = price * shares
        commission = max(amount * commission_rate, 5.0)
        # Stamp duty for sell (0.05%)
        stamp = amount * 0.0005

        self.cash += amount - commission - stamp

        pos = self.positions[code]
        pos.shares -= shares
        if pos.shares == 0:
            del self.positions[code]

        self.trades.append(Trade(
            date=date, code=code, direction="sell",
            price=price, shares=shares, amount=amount, commission=commission + stamp
        ))
        return True

    def update_prices(self, prices: dict[str, float]):
        for code, pos in self.positions.items():
            if code in prices:
                pos.current_price = prices[code]

    def snapshot(self, date: str):
        self.nav_history.append({
            "date": date,
            "nav": self.total_nav,
            "cash": self.cash,
            "market_value": self.total_market_value,
            "n_positions": len(self.positions),
        })


class BacktestEngine:
    """Simple event-driven backtest engine."""

    def __init__(self, initial_cash: float = 1_000_000, commission_rate: float = 0.0003):
        self.initial_cash = initial_cash
        self.commission_rate = commission_rate
        self.db_path = DATA_DIR / "quat_master.db"

    def run(
        self,
        strategy_fn: Callable[[str, pd.DataFrame, "Portfolio"], list[dict]],
        start_date: str = "2024-01-02",
        end_date: str = "2026-04-30",
    ) -> dict:
        """
        Run backtest.

        strategy_fn(date, market_data, portfolio) -> list of orders
        Each order: {"code": str, "direction": "buy"|"sell", "weight": float}
        """
        conn = sqlite3.connect(self.db_path)
        portfolio = Portfolio(cash=self.initial_cash)

        # Get trading dates
        dates = pd.read_sql(
            "SELECT DISTINCT trade_date FROM daily_bars "
            "WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
            conn, params=[start_date, end_date]
        )["trade_date"].tolist()

        logger.info(f"Backtest: {start_date} ~ {end_date}, {len(dates)} trading days")

        for i, trade_date in enumerate(dates):
            # Get market data for this date
            market_data = pd.read_sql(
                "SELECT code, open, high, low, close, volume, pct_chg, turnover "
                "FROM daily_bars WHERE trade_date = ?",
                conn, params=[trade_date]
            )

            if market_data.empty:
                continue

            # Update portfolio prices
            prices = market_data.set_index("code")["close"].to_dict()
            portfolio.update_prices(prices)

            # Get strategy signals
            orders = strategy_fn(trade_date, market_data, portfolio)

            # Execute orders
            for order in orders:
                code = order["code"]
                direction = order["direction"]
                weight = order.get("weight", 0.1)

                if code not in prices:
                    continue

                price = prices[code]

                if direction == "buy":
                    amount = portfolio.total_nav * weight
                    shares = int(amount / price / 100) * 100  # Round to lot
                    if shares >= 100:
                        portfolio.buy(trade_date, code, price, shares, self.commission_rate)
                elif direction == "sell":
                    if code in portfolio.positions:
                        portfolio.sell(
                            trade_date, code, price,
                            portfolio.positions[code].shares, self.commission_rate
                        )

            # Daily snapshot
            portfolio.snapshot(trade_date)

        conn.close()

        # Compute performance metrics
        return self._compute_metrics(portfolio)

    def _compute_metrics(self, portfolio: Portfolio) -> dict:
        if not portfolio.nav_history:
            return {"error": "No data"}

        nav_series = pd.DataFrame(portfolio.nav_history)
        nav_series["return"] = nav_series["nav"].pct_change()

        total_return = (nav_series["nav"].iloc[-1] / self.initial_cash - 1) * 100
        n_days = len(nav_series)
        annual_return = ((1 + total_return / 100) ** (252 / max(n_days, 1)) - 1) * 100

        # Sharpe ratio (annualized, rf=0)
        daily_returns = nav_series["return"].dropna()
        sharpe = (daily_returns.mean() / daily_returns.std() * np.sqrt(252)) if daily_returns.std() > 0 else 0

        # Max drawdown
        cummax = nav_series["nav"].cummax()
        drawdown = (nav_series["nav"] - cummax) / cummax
        max_drawdown = drawdown.min() * 100

        # Win rate
        n_trades = len(portfolio.trades)
        if n_trades > 0:
            sell_trades = [t for t in portfolio.trades if t.direction == "sell"]
            # Simplified: count profitable sells
            wins = sum(1 for t in sell_trades if t.price > 0)  # placeholder
        else:
            wins = 0

        return {
            "total_return": round(total_return, 2),
            "annual_return": round(annual_return, 2),
            "sharpe_ratio": round(sharpe, 3),
            "max_drawdown": round(max_drawdown, 2),
            "n_trades": n_trades,
            "n_days": n_days,
            "final_nav": round(nav_series["nav"].iloc[-1], 2),
            "nav_history": nav_series[["date", "nav"]].to_dict(orient="records"),
        }
