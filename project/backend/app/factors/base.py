"""Factor calculation framework."""

import sqlite3
from abc import ABC, abstractmethod

import pandas as pd
import numpy as np

from app.core.config import DATA_DIR


class BaseFactor(ABC):
    """Base class for all factors."""

    name: str = "base"
    description: str = ""

    def __init__(self):
        self.db_path = DATA_DIR / "quat_master.db"

    def _get_conn(self):
        return sqlite3.connect(self.db_path)

    @abstractmethod
    def compute(self, trade_date: str) -> pd.Series:
        """
        Compute factor values for all stocks on a given date.
        Returns: pd.Series indexed by stock code, values are factor scores.
        """
        pass

    def compute_history(self, start_date: str, end_date: str) -> pd.DataFrame:
        """Compute factor for a date range. Returns DataFrame: index=date, columns=codes."""
        conn = self._get_conn()
        dates = pd.read_sql(
            "SELECT DISTINCT trade_date FROM daily_bars "
            "WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
            conn, params=[start_date, end_date]
        )["trade_date"].tolist()
        conn.close()

        results = {}
        for d in dates:
            results[d] = self.compute(d)

        return pd.DataFrame(results).T


class MomentumFactor(BaseFactor):
    """N-day price momentum (return over last N days)."""

    name = "momentum"

    def __init__(self, window: int = 20):
        super().__init__()
        self.window = window
        self.description = f"{window}-day momentum"

    def compute(self, trade_date: str) -> pd.Series:
        conn = self._get_conn()
        df = pd.read_sql(
            """SELECT code, close, trade_date FROM daily_bars
               WHERE trade_date <= ? ORDER BY trade_date DESC""",
            conn, params=[trade_date]
        )
        conn.close()

        if df.empty:
            return pd.Series(dtype=float)

        # Pivot and compute returns
        pivot = df.pivot_table(index="trade_date", columns="code", values="close")
        if len(pivot) < self.window + 1:
            return pd.Series(dtype=float)

        returns = pivot.iloc[0] / pivot.iloc[self.window] - 1
        return returns.dropna()


class TurnoverFactor(BaseFactor):
    """Average turnover rate over N days (liquidity factor)."""

    name = "turnover"

    def __init__(self, window: int = 20):
        super().__init__()
        self.window = window
        self.description = f"{window}-day avg turnover"

    def compute(self, trade_date: str) -> pd.Series:
        conn = self._get_conn()
        df = pd.read_sql(
            f"""SELECT code, turnover FROM daily_bars
                WHERE trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT (SELECT COUNT(DISTINCT code) FROM daily_bars WHERE trade_date = ?) * {self.window}""",
            conn, params=[trade_date, trade_date]
        )
        conn.close()

        if df.empty:
            return pd.Series(dtype=float)

        return df.groupby("code")["turnover"].mean()


class VolatilityFactor(BaseFactor):
    """N-day return volatility."""

    name = "volatility"

    def __init__(self, window: int = 20):
        super().__init__()
        self.window = window
        self.description = f"{window}-day volatility"

    def compute(self, trade_date: str) -> pd.Series:
        conn = self._get_conn()
        df = pd.read_sql(
            """SELECT code, pct_chg FROM daily_bars
               WHERE trade_date <= ?
               ORDER BY trade_date DESC""",
            conn, params=[trade_date]
        )
        conn.close()

        if df.empty:
            return pd.Series(dtype=float)

        # Group by code, take last N days, compute std
        result = {}
        for code, group in df.groupby("code"):
            vals = group["pct_chg"].head(self.window)
            if len(vals) >= self.window // 2:
                result[code] = vals.std()

        return pd.Series(result)
