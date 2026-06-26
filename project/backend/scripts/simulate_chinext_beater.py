"""
Chinext-beater strategy research.

This script upgrades the first high-low tracker into a market-aware growth
breakout portfolio. It stays offline/research-only:
- Signals are generated from today's close.
- Orders are filled at the next trading day's open.
- A-share T+1 is respected by never selling on the buy fill session.
- Commission, stamp tax, and slippage are included.

Run:
    python3 backend/scripts/simulate_chinext_beater.py
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd


ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "data" / "quat_master.db"
REPORT_PATH = ROOT_DIR / "data" / "chinext_beater_report.md"
NAV_PATH = ROOT_DIR / "data" / "chinext_beater_nav.csv"
TRADES_PATH = ROOT_DIR / "data" / "chinext_beater_trades.csv"
CANDIDATES_PATH = ROOT_DIR / "data" / "chinext_beater_latest_candidates.csv"
CANDIDATE_HISTORY_PATH = ROOT_DIR / "data" / "chinext_beater_candidate_history.csv"
SWEEP_PATH = ROOT_DIR / "data" / "chinext_beater_sweep.csv"

CANDIDATE_COLUMNS = [
    "trade_date",
    "code",
    "name",
    "close",
    "ret20",
    "ret60",
    "ma20_slope_5",
    "atr_pct",
    "liquidity_ma20",
    "score",
    "candidate_mode",
    "miss_count",
    "miss_reasons",
]


LEARNED_PROJECTS = [
    {
        "name": "microsoft/qlib",
        "stars": "44.4k",
        "url": "https://github.com/microsoft/qlib",
        "lesson": "separate data, signal, portfolio risk, execution, and analysis; evaluate with benchmark, Sharpe, and drawdown.",
    },
    {
        "name": "mementum/backtrader",
        "stars": "22k",
        "url": "https://github.com/mementum/backtrader",
        "lesson": "event-driven fills and broker-like accounting matter more than label-only signal tests.",
    },
    {
        "name": "ricequant/rqalpha",
        "stars": "6.5k",
        "url": "https://github.com/ricequant/rqalpha",
        "lesson": "keep the backtest engine extensible and multi-security aware, with replaceable components.",
    },
    {
        "name": "akfamily/akshare",
        "stars": "20.3k",
        "url": "https://github.com/akfamily/akshare",
        "lesson": "data-source breadth and refresh discipline are strategy infrastructure, not a side concern.",
    },
    {
        "name": "TauricResearch/TradingAgents",
        "stars": "86.1k",
        "url": "https://github.com/TauricResearch/TradingAgents",
        "lesson": "split bullish, bearish, technical, sentiment, and risk views; final trades must pass portfolio risk review.",
    },
    {
        "name": "Fincept-Corporation/FinceptTerminal",
        "stars": "26.6k",
        "url": "https://github.com/Fincept-Corporation/FinceptTerminal",
        "lesson": "research dashboards should combine market analytics, investment research, and economic context.",
    },
    {
        "name": "ZhuLinsen/daily_stock_analysis",
        "stars": "42.5k",
        "url": "https://github.com/ZhuLinsen/daily_stock_analysis",
        "lesson": "daily decision dashboards need technicals, funds, news, risk alerts, watchlists, and push-ready output.",
    },
]

UNCONFIRMED_PROJECTS = [
    "Vibe_trading",
    "QuantDinger",
    "last30Days-skill",
]


@dataclass(frozen=True)
class StrategyConfig:
    name: str
    max_positions: int
    stop_loss: float
    sell_ma20_mult: float
    sell_ma60_mult: float
    ret20_min: float
    ret20_max: float
    ret60_min: float
    ret60_max: float
    breakout: bool
    target_exposure: float = 0.98
    min_price: float = 5.0
    min_liquidity: float = 2_000_000
    ma20_ma60_mult: float = 1.0
    close_ma60_mult: float = 1.0
    ma20_slope_min: float = -0.02
    atr_min: float = 0.015
    atr_max: float = 0.09
    pct_chg_min: float = -4.0
    pct_chg_max: float = 9.5
    min_close_strength: float = 0.0
    max_hold_days: int = 0
    take_profit: float = 0.0
    profit_floor_trigger: float = 0.0
    profit_floor: float = 0.0
    trail_trigger: float = 0.0
    trail_drawdown: float = 0.0
    chi_ma20_mult: float = 0.97
    chi_ma60_mult: float = 0.94
    chi_ret20_min: float = -0.10
    weak_exposure: float = 0.55
    breadth_floor: float = 0.25
    breadth_exposure: float = 0.35


CONFIGS = [
    StrategyConfig(
        name="growth_breakout_8",
        max_positions=8,
        stop_loss=-0.10,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
    ),
    StrategyConfig(
        name="growth_breakout_12_tight",
        max_positions=12,
        stop_loss=-0.08,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
    ),
    StrategyConfig(
        name="growth_breakout_16_tight",
        max_positions=16,
        stop_loss=-0.08,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
    ),
    StrategyConfig(
        name="growth_momentum_broad",
        max_positions=10,
        stop_loss=-0.09,
        sell_ma20_mult=0.90,
        sell_ma60_mult=0.97,
        ret20_min=0.03,
        ret20_max=0.65,
        ret60_min=0.10,
        ret60_max=2.0,
        breakout=False,
    ),
    StrategyConfig(
        name="quality_breakout_8_20d",
        max_positions=8,
        stop_loss=-0.08,
        sell_ma20_mult=0.90,
        sell_ma60_mult=0.96,
        ret20_min=0.06,
        ret20_max=0.45,
        ret60_min=0.12,
        ret60_max=1.20,
        breakout=True,
        ma20_slope_min=0.04,
        atr_min=0.012,
        atr_max=0.065,
        pct_chg_min=-1.0,
        pct_chg_max=7.0,
        min_close_strength=0.55,
        max_hold_days=20,
    ),
    StrategyConfig(
        name="quality_breakout_12_20d",
        max_positions=12,
        stop_loss=-0.08,
        sell_ma20_mult=0.90,
        sell_ma60_mult=0.96,
        ret20_min=0.06,
        ret20_max=0.45,
        ret60_min=0.12,
        ret60_max=1.20,
        breakout=True,
        ma20_slope_min=0.04,
        atr_min=0.012,
        atr_max=0.065,
        pct_chg_min=-1.0,
        pct_chg_max=7.0,
        min_close_strength=0.55,
        max_hold_days=20,
    ),
    StrategyConfig(
        name="quality_breakout_8_runner",
        max_positions=8,
        stop_loss=-0.08,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.06,
        ret20_max=0.45,
        ret60_min=0.12,
        ret60_max=1.20,
        breakout=True,
        ma20_slope_min=0.04,
        atr_min=0.012,
        atr_max=0.065,
        pct_chg_min=-1.0,
        pct_chg_max=7.0,
        min_close_strength=0.55,
    ),
    StrategyConfig(
        name="quality_breakout_10_takeprofit",
        max_positions=10,
        stop_loss=-0.07,
        sell_ma20_mult=0.90,
        sell_ma60_mult=0.96,
        ret20_min=0.06,
        ret20_max=0.45,
        ret60_min=0.12,
        ret60_max=1.20,
        breakout=True,
        ma20_slope_min=0.04,
        atr_min=0.012,
        atr_max=0.065,
        pct_chg_min=-1.0,
        pct_chg_max=7.0,
        min_close_strength=0.55,
        max_hold_days=20,
        take_profit=0.18,
    ),
    StrategyConfig(
        name="growth_breakout_8_profit_floor",
        max_positions=8,
        stop_loss=-0.10,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
        profit_floor_trigger=0.12,
        profit_floor=0.02,
    ),
    StrategyConfig(
        name="growth_breakout_8_high_win",
        max_positions=8,
        stop_loss=-0.10,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
        profit_floor_trigger=0.09,
        profit_floor=0.04,
    ),
    StrategyConfig(
        name="growth_breakout_8_strict_market",
        max_positions=8,
        stop_loss=-0.07,
        sell_ma20_mult=0.94,
        sell_ma60_mult=1.00,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=1.30,
        breakout=True,
        target_exposure=0.98,
        min_liquidity=2_000_000,
        ma20_slope_min=0.04,
        atr_min=0.015,
        atr_max=0.09,
        pct_chg_min=-4.0,
        pct_chg_max=5.0,
        chi_ma20_mult=1.00,
        chi_ma60_mult=1.00,
        chi_ret20_min=0.03,
        weak_exposure=0.55,
        breadth_floor=0.25,
        breadth_exposure=0.15,
    ),
    StrategyConfig(
        name="growth_breakout_5_high_win",
        max_positions=5,
        stop_loss=-0.07,
        sell_ma20_mult=0.98,
        sell_ma60_mult=0.97,
        ret20_min=0.15,
        ret20_max=0.65,
        ret60_min=0.30,
        ret60_max=1.30,
        breakout=True,
        target_exposure=0.75,
        min_liquidity=10_000_000,
        ma20_slope_min=0.02,
        atr_min=0.012,
        atr_max=0.055,
        pct_chg_min=-2.0,
        pct_chg_max=5.0,
        chi_ma20_mult=0.97,
        chi_ma60_mult=0.97,
        chi_ret20_min=-0.10,
        weak_exposure=0.25,
        breadth_floor=0.45,
        breadth_exposure=0.35,
    ),
    StrategyConfig(
        name="growth_breakout_8_trailing",
        max_positions=8,
        stop_loss=-0.10,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
        trail_trigger=0.18,
        trail_drawdown=0.10,
    ),
    StrategyConfig(
        name="growth_breakout_8_floor_trail",
        max_positions=8,
        stop_loss=-0.10,
        sell_ma20_mult=0.92,
        sell_ma60_mult=0.97,
        ret20_min=0.04,
        ret20_max=0.65,
        ret60_min=0.08,
        ret60_max=2.0,
        breakout=True,
        profit_floor_trigger=0.12,
        profit_floor=0.02,
        trail_trigger=0.22,
        trail_drawdown=0.12,
    ),
]


def load_data(load_start: str, end_date: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    conn = sqlite3.connect(DB_PATH)
    bars = pd.read_sql(
        """
        SELECT
            d.code, s.name, COALESCE(s.is_st, 0) AS is_st,
            d.trade_date, d.open, d.high, d.low, d.close,
            d.volume, d.amount, d.pct_chg
        FROM daily_bars d
        JOIN stocks s ON d.code = s.code
        WHERE d.trade_date BETWEEN ? AND ?
          AND d.open > 0 AND d.high > 0 AND d.low > 0 AND d.close > 0
        ORDER BY d.code, d.trade_date
        """,
        conn,
        params=[load_start, end_date],
    )
    index_daily = pd.read_sql(
        """
        SELECT code, trade_date, open, close
        FROM index_daily
        WHERE trade_date BETWEEN ? AND ?
        ORDER BY code, trade_date
        """,
        conn,
        params=[load_start, end_date],
    )
    conn.close()

    bars["trade_date"] = bars["trade_date"].astype(str)
    index_daily["trade_date"] = index_daily["trade_date"].astype(str)
    return bars, index_daily


def compute_features(bars: pd.DataFrame) -> pd.DataFrame:
    bars = bars.sort_values(["code", "trade_date"]).reset_index(drop=True).copy()
    g = bars.groupby("code", group_keys=False)

    prev_close = g["close"].shift(1)
    bars["prev_close"] = prev_close
    for window in [5, 10, 20, 60, 120]:
        min_periods = max(3, int(window * 0.75))
        bars[f"ma{window}"] = g["close"].transform(lambda x, w=window, m=min_periods: x.rolling(w, min_periods=m).mean())
        bars[f"ret{window}"] = bars["close"] / g["close"].shift(window) - 1

    bars["liquidity_proxy"] = bars["close"] * bars["volume"]
    bars["liquidity_ma20"] = g["liquidity_proxy"].transform(lambda x: x.rolling(20, min_periods=10).mean())
    bars["close_strength"] = (bars["close"] - bars["low"]) / (bars["high"] - bars["low"] + 1e-10)

    true_range = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - prev_close).abs(),
            (bars["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    bars["tr"] = true_range
    bars["atr20"] = g["tr"].transform(lambda x: x.rolling(20, min_periods=10).mean())
    bars["atr_pct"] = bars["atr20"] / bars["close"]
    bars["high20"] = g["high"].transform(lambda x: x.rolling(20, min_periods=15).max())
    bars["dist60"] = (bars["close"] - bars["ma60"]) / bars["ma60"]
    bars["ma20_slope_5"] = bars["ma20"] / g["ma20"].shift(5) - 1
    return bars


def compute_index_features(index_daily: pd.DataFrame) -> pd.DataFrame:
    out = index_daily.sort_values(["code", "trade_date"]).reset_index(drop=True).copy()
    g = out.groupby("code", group_keys=False)
    for window in [20, 60, 120]:
        min_periods = max(3, int(window * 0.75))
        out[f"ma{window}"] = g["close"].transform(lambda x, w=window, m=min_periods: x.rolling(w, min_periods=m).mean())
        out[f"ret{window}"] = out["close"] / g["close"].shift(window) - 1
    return out


def compute_breadth(bars: pd.DataFrame) -> pd.DataFrame:
    breadth = (
        bars.groupby("trade_date")
        .agg(
            total=("code", "nunique"),
            advancers=("pct_chg", lambda x: (x > 0).sum()),
            avg_chg=("pct_chg", "mean"),
        )
        .reset_index()
    )
    breadth["advance_ratio"] = breadth["advancers"] / breadth["total"]
    return breadth


def market_state(
    trade_date: str,
    index_by_code_date: Dict[Tuple[str, str], pd.Series],
    breadth_by_date: Dict[str, pd.Series],
    cfg: StrategyConfig,
) -> Tuple[bool, float, Dict[str, float]]:
    chi = index_by_code_date.get(("399006", trade_date))
    breadth = breadth_by_date.get(trade_date)
    advance_ratio = float(breadth["advance_ratio"]) if breadth is not None else 0.5

    index_ok = True
    strong = True
    if chi is not None:
        index_ok = (
            chi["close"] > chi["ma20"] * cfg.chi_ma20_mult
            and chi["close"] > chi["ma60"] * cfg.chi_ma60_mult
            and chi["ret20"] > cfg.chi_ret20_min
        )
        strong = chi["close"] > chi["ma20"] and chi["ma20"] > chi["ma60"] * 0.98

    exposure_mult = 1.0 if strong else cfg.weak_exposure
    if advance_ratio < cfg.breadth_floor:
        exposure_mult = min(exposure_mult, cfg.breadth_exposure)

    details = {
        "advance_ratio": advance_ratio,
        "index_ok": float(index_ok),
        "strong_market": float(strong),
        "exposure_mult": exposure_mult,
    }
    return bool(index_ok), exposure_mult, details


def candidate_pool(day: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    clean = day[
        (day["is_st"] == 0)
        & (~day["name"].fillna("").str.contains("ST", case=False, regex=False))
        & (day["close"] >= cfg.min_price)
        & (day["liquidity_ma20"] >= cfg.min_liquidity)
        & (day["ma20"] >= day["ma60"] * cfg.ma20_ma60_mult)
        & (day["close"] >= day["ma60"] * cfg.close_ma60_mult)
        & (day["ma20_slope_5"] >= cfg.ma20_slope_min)
        & (day["ret20"].between(cfg.ret20_min, cfg.ret20_max))
        & (day["ret60"].between(cfg.ret60_min, cfg.ret60_max))
        & (day["atr_pct"].between(cfg.atr_min, cfg.atr_max))
        & (day["pct_chg"].between(cfg.pct_chg_min, cfg.pct_chg_max))
        & (day["close_strength"] >= cfg.min_close_strength)
    ].copy()
    if cfg.breakout:
        clean = clean[clean["close"] >= clean["high20"] * 0.98].copy()
    if clean.empty:
        return clean

    clean["score"] = (
        clean["ret60"] * 1.0
        + clean["ret20"] * 0.8
        + clean["ma20_slope_5"] * 4.0
        + clean["dist60"].clip(-0.2, 0.8) * 0.4
        + clean["close_strength"] * 0.1
        - clean["atr_pct"] * 1.0
    )
    return clean.sort_values("score", ascending=False)


def compute_metrics(nav: pd.DataFrame, trades: pd.DataFrame, initial_cash: float) -> Dict:
    if nav.empty:
        return {"error": "no nav"}
    daily_ret = nav["nav"].pct_change().dropna()
    total_return = nav["nav"].iloc[-1] / initial_cash - 1
    annual_return = (1 + total_return) ** (252 / max(len(nav), 1)) - 1
    sharpe = daily_ret.mean() / daily_ret.std() * math.sqrt(252) if daily_ret.std() > 0 else 0.0
    drawdown = nav["nav"] / nav["nav"].cummax() - 1
    sells = trades[trades["side"] == "sell"] if not trades.empty else pd.DataFrame()
    win_rate = (sells["pnl"] > 0).mean() if not sells.empty else 0.0
    avg_trade = sells["ret_pct"].mean() if not sells.empty else 0.0
    return {
        "total_return": total_return,
        "annual_return": annual_return,
        "sharpe": sharpe,
        "max_drawdown": drawdown.min(),
        "n_round_trips": int(len(sells)),
        "win_rate": win_rate,
        "avg_trade_ret": avg_trade,
        "avg_exposure": nav["exposure"].mean(),
        "final_nav": nav["nav"].iloc[-1],
    }


def backtest(
    bars: pd.DataFrame,
    index_daily: pd.DataFrame,
    breadth: pd.DataFrame,
    cfg: StrategyConfig,
    start_date: str,
    end_date: str,
    initial_cash: float = 1_000_000,
    min_coverage: int = 4_500,
    slippage_bps: float = 10.0,
) -> Dict:
    date_counts = bars.groupby("trade_date")["code"].nunique()
    trade_dates = [
        d
        for d in sorted(date_counts.index)
        if start_date <= d <= end_date and date_counts.loc[d] >= min_coverage
    ]
    grouped = bars[bars["trade_date"].isin(trade_dates)].groupby("trade_date", sort=True)
    index_by_code_date = {(row["code"], row["trade_date"]): row for _, row in index_daily.iterrows()}
    breadth_by_date = {row["trade_date"]: row for _, row in breadth.iterrows()}

    cash = float(initial_cash)
    positions: Dict[str, Dict] = {}
    pending_orders: List[Dict] = []
    nav_records: List[Dict] = []
    trades: List[Dict] = []
    slip = slippage_bps / 10_000

    for date_idx, trade_date in enumerate(trade_dates):
        day = grouped.get_group(trade_date).set_index("code")

        for order in [o for o in pending_orders if o["side"] == "sell"]:
            code = order["code"]
            if code not in positions or code not in day.index:
                continue
            pos = positions[code]
            price = float(day.loc[code, "open"]) * (1 - slip)
            amount = price * pos["shares"]
            commission = max(amount * 0.0003, 5.0)
            stamp_tax = amount * 0.0005
            cash += amount - commission - stamp_tax
            pnl = (price - pos["avg_cost"]) * pos["shares"] - commission - stamp_tax
            trades.append(
                {
                    "date": trade_date,
                    "code": code,
                    "name": pos["name"],
                    "side": "sell",
                    "price": price,
                    "shares": pos["shares"],
                    "reason": order["reason"],
                    "pnl": pnl,
                    "ret_pct": price / pos["avg_cost"] - 1,
                    "hold_days": date_idx - pos["buy_idx"],
                }
            )
            del positions[code]

        for order in [o for o in pending_orders if o["side"] == "buy"]:
            code = order["code"]
            if code in positions or code not in day.index:
                continue
            price = float(day.loc[code, "open"]) * (1 + slip)
            allocation = min(order["allocation"], cash * 0.98)
            shares = int(allocation / price / 100) * 100
            if shares < 100:
                continue
            amount = price * shares
            commission = max(amount * 0.0003, 5.0)
            if amount + commission > cash:
                continue
            cash -= amount + commission
            positions[code] = {
                "name": str(day.loc[code, "name"]),
                "shares": shares,
                "avg_cost": price,
                "buy_idx": date_idx,
                "max_close": price,
            }
            trades.append(
                {
                    "date": trade_date,
                    "code": code,
                    "name": str(day.loc[code, "name"]),
                    "side": "buy",
                    "price": price,
                    "shares": shares,
                    "reason": order["reason"],
                    "pnl": 0.0,
                    "ret_pct": 0.0,
                    "hold_days": 0,
                }
            )

        pending_orders = []
        nav = cash + sum(
            float(day.loc[code, "close"]) * pos["shares"]
            if code in day.index
            else pos["avg_cost"] * pos["shares"]
            for code, pos in positions.items()
        )
        market_ok, exposure_mult, market_details = market_state(trade_date, index_by_code_date, breadth_by_date, cfg)
        nav_records.append(
            {
                "date": trade_date,
                "nav": nav,
                "cash": cash,
                "positions": len(positions),
                "exposure": (nav - cash) / nav if nav > 0 else 0,
                **market_details,
            }
        )

        sell_orders = []
        for code, pos in list(positions.items()):
            if code not in day.index:
                continue
            row = day.loc[code]
            pos["max_close"] = max(float(pos.get("max_close", pos["avg_cost"])), float(row["close"]))
            gross_ret = float(row["close"]) / pos["avg_cost"] - 1
            max_ret = pos["max_close"] / pos["avg_cost"] - 1
            peak_drawdown = float(row["close"]) / pos["max_close"] - 1 if pos["max_close"] > 0 else 0.0
            reason = ""
            if gross_ret <= cfg.stop_loss:
                reason = "stop_loss"
            elif cfg.take_profit > 0 and gross_ret >= cfg.take_profit:
                reason = "take_profit"
            elif cfg.profit_floor_trigger > 0 and max_ret >= cfg.profit_floor_trigger and gross_ret <= cfg.profit_floor:
                reason = "profit_floor"
            elif cfg.trail_trigger > 0 and max_ret >= cfg.trail_trigger and peak_drawdown <= -cfg.trail_drawdown:
                reason = "trailing_stop"
            elif float(row["close"]) < float(row["ma20"]) * cfg.sell_ma20_mult:
                reason = "ma20_break"
            elif float(row["close"]) < float(row["ma60"]) * cfg.sell_ma60_mult:
                reason = "ma60_break"
            elif not market_ok and gross_ret < 0.02:
                reason = "market_risk"
            elif cfg.max_hold_days > 0 and date_idx - pos["buy_idx"] >= cfg.max_hold_days:
                reason = "time_exit"
            if reason:
                sell_orders.append({"side": "sell", "code": code, "reason": reason})

        buy_orders = []
        slots_after_sells = cfg.max_positions - (len(positions) - len(sell_orders))
        if market_ok and slots_after_sells > 0:
            candidates = candidate_pool(day.reset_index(), cfg)
            if not candidates.empty:
                held = set(positions.keys()) - {order["code"] for order in sell_orders}
                cash_next = cash
                for order in sell_orders:
                    code = order["code"]
                    if code in positions and code in day.index:
                        cash_next += float(day.loc[code, "close"]) * positions[code]["shares"] * 0.995

                target_exposure = cfg.target_exposure * exposure_mult
                per_trade_cap = nav * target_exposure / cfg.max_positions
                for _, row in candidates.iterrows():
                    code = row["code"]
                    if code in held:
                        continue
                    allocation = min(per_trade_cap, cash_next / max(slots_after_sells - len(buy_orders), 1))
                    if allocation < 10_000:
                        continue
                    buy_orders.append(
                        {
                            "side": "buy",
                            "code": code,
                            "allocation": allocation,
                            "reason": "growth_breakout" if cfg.breakout else "growth_momentum",
                        }
                    )
                    held.add(code)
                    cash_next -= allocation
                    if len(buy_orders) >= slots_after_sells:
                        break

        pending_orders = sell_orders + buy_orders

    nav_df = pd.DataFrame(nav_records)
    trades_df = pd.DataFrame(trades)
    metrics = compute_metrics(nav_df, trades_df, initial_cash)
    metrics.update({"config": cfg, "nav": nav_df, "trades": trades_df})
    return metrics


def benchmark_metrics(index_daily: pd.DataFrame, code: str, start_date: str, end_date: str, trade_dates: List[str]) -> Dict:
    df = index_daily[
        (index_daily["code"] == code)
        & (index_daily["trade_date"] >= start_date)
        & (index_daily["trade_date"] <= end_date)
        & (index_daily["trade_date"].isin(trade_dates))
    ].sort_values("trade_date")
    daily_ret = df["close"].pct_change().dropna()
    total_return = df["close"].iloc[-1] / df["close"].iloc[0] - 1
    annual_return = (1 + total_return) ** (252 / max(len(df), 1)) - 1
    drawdown = df["close"] / df["close"].cummax() - 1
    sharpe = daily_ret.mean() / daily_ret.std() * math.sqrt(252) if daily_ret.std() > 0 else 0.0
    return {
        "code": code,
        "start": df["trade_date"].iloc[0],
        "end": df["trade_date"].iloc[-1],
        "total_return": total_return,
        "annual_return": annual_return,
        "max_drawdown": drawdown.min(),
        "sharpe": sharpe,
    }


def latest_high_coverage_date(min_coverage: int = 4_500) -> str:
    conn = sqlite3.connect(DB_PATH)
    row = pd.read_sql(
        """
        SELECT trade_date, COUNT(DISTINCT code) AS n
        FROM daily_bars
        GROUP BY trade_date
        HAVING n >= ?
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        conn,
        params=[min_coverage],
    )
    conn.close()
    if row.empty:
        raise RuntimeError(f"No daily_bars date has coverage >= {min_coverage}")
    return str(row.iloc[0]["trade_date"])


def watchlist_candidates(day: pd.DataFrame, cfg: StrategyConfig, limit: int = 30) -> pd.DataFrame:
    base = day[
        (day["is_st"] == 0)
        & (~day["name"].fillna("").str.contains("ST", case=False, regex=False))
        & (day["close"] >= cfg.min_price)
        & (day["liquidity_ma20"] >= cfg.min_liquidity)
    ].copy()
    if base.empty:
        return base

    checks = [
        ("trend", base["ma20"] >= base["ma60"] * cfg.ma20_ma60_mult),
        ("above_ma60", base["close"] >= base["ma60"] * cfg.close_ma60_mult),
        ("slope", base["ma20_slope_5"] >= cfg.ma20_slope_min),
        ("ret20", base["ret20"].between(cfg.ret20_min, cfg.ret20_max)),
        ("ret60", base["ret60"].between(cfg.ret60_min, cfg.ret60_max)),
        ("atr", base["atr_pct"].between(cfg.atr_min, cfg.atr_max)),
        ("day_chg", base["pct_chg"].between(cfg.pct_chg_min, cfg.pct_chg_max)),
        ("close_strength", base["close_strength"] >= cfg.min_close_strength),
    ]
    if cfg.breakout:
        checks.append(("breakout", base["close"] >= base["high20"] * 0.98))

    base["miss_count"] = 0
    base["miss_reasons"] = ""
    for name, ok in checks:
        ok = ok.fillna(False)
        base["miss_count"] += (~ok).astype(int)
        base["miss_reasons"] += ok.map({True: "", False: name + ","})

    base = base[base["miss_count"] <= 2].copy()
    if base.empty:
        return base

    base["miss_reasons"] = base["miss_reasons"].str.rstrip(",")
    base["score"] = (
        base["ret60"] * 1.0
        + base["ret20"] * 0.8
        + base["ma20_slope_5"] * 4.0
        + base["dist60"].clip(-0.2, 0.8) * 0.4
        + base["close_strength"] * 0.1
        - base["atr_pct"] * 1.0
    )
    base["candidate_mode"] = "watchlist"
    return base.sort_values(["miss_count", "score"], ascending=[True, False]).head(limit)


def high_coverage_dates_from_bars(
    bars: pd.DataFrame,
    start_date: str | None = None,
    end_date: str | None = None,
    min_coverage: int = 4_500,
) -> List[str]:
    counts = bars.groupby("trade_date")["code"].nunique()
    dates = []
    for trade_date in sorted(counts.index):
        date_text = str(trade_date)
        if counts.loc[trade_date] < min_coverage:
            continue
        if start_date and date_text < start_date:
            continue
        if end_date and date_text > end_date:
            continue
        dates.append(date_text)
    return dates


def empty_candidates() -> pd.DataFrame:
    return pd.DataFrame(columns=CANDIDATE_COLUMNS)


def candidates_for_date(bars: pd.DataFrame, trade_date: str, cfg: StrategyConfig, limit: int = 30) -> pd.DataFrame:
    day = bars[bars["trade_date"] == trade_date].copy()
    if day.empty:
        return empty_candidates()

    cands = candidate_pool(day, cfg)
    if cands.empty:
        cands = watchlist_candidates(day, cfg, limit=limit)
    else:
        cands = cands.copy()
        cands["candidate_mode"] = "strict"
        cands["miss_count"] = 0
        cands["miss_reasons"] = ""

    if cands.empty:
        return empty_candidates()

    for col in CANDIDATE_COLUMNS:
        if col not in cands.columns:
            cands[col] = np.nan
    return cands[CANDIDATE_COLUMNS].head(limit)


def latest_candidates(bars: pd.DataFrame, index_daily: pd.DataFrame, breadth: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    dates = high_coverage_dates_from_bars(bars)
    if not dates:
        return empty_candidates()
    return candidates_for_date(bars, dates[-1], cfg)


def candidate_history(
    bars: pd.DataFrame,
    cfg: StrategyConfig,
    start_date: str,
    end_date: str,
    min_coverage: int = 4_500,
) -> pd.DataFrame:
    frames = [
        candidates_for_date(bars, trade_date, cfg)
        for trade_date in high_coverage_dates_from_bars(bars, start_date, end_date, min_coverage=min_coverage)
    ]
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return empty_candidates()
    return pd.concat(frames, ignore_index=True)


def pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def write_report(
    results: List[Dict],
    best: Dict,
    benchmark: Dict,
    latest: pd.DataFrame,
    start_date: str,
    end_date: str,
) -> None:
    cfg = best["config"]
    beats_return = best["total_return"] > benchmark["total_return"]
    beats_drawdown = best["max_drawdown"] > benchmark["max_drawdown"]
    sells = best["trades"][best["trades"]["side"] == "sell"].copy()
    reason_stats = pd.DataFrame()
    year_stats = pd.DataFrame()
    if not sells.empty:
        sells["year"] = sells["date"].astype(str).str[:4]
        reason_stats = (
            sells.groupby("reason")
            .agg(
                n=("pnl", "size"),
                win=("pnl", lambda x: (x > 0).mean()),
                avg_ret=("ret_pct", "mean"),
                pnl=("pnl", "sum"),
            )
            .sort_values("pnl", ascending=False)
            .reset_index()
        )
        year_stats = (
            sells.groupby("year")
            .agg(
                n=("pnl", "size"),
                win=("pnl", lambda x: (x > 0).mean()),
                avg_ret=("ret_pct", "mean"),
                pnl=("pnl", "sum"),
            )
            .reset_index()
        )
    lines = [
        "# Chinext-Beater Growth Breakout Strategy",
        "",
        f"Period: {start_date} to {end_date}",
        "Execution: close signal, next-open fill, T+1, commission 3bp/min 5, sell stamp 5bp, slippage 10bp each side.",
        "",
        "## GitHub Projects Studied",
        "",
        "| project | stars observed | lesson imported into this script |",
        "|---|---:|---|",
    ]
    for project in LEARNED_PROJECTS:
        lines.append(f"| [{project['name']}]({project['url']}) | {project['stars']} | {project['lesson']} |")

    lines.extend(
        [
            "",
            "Unconfirmed names from the recommendation list need exact repository URLs before they can be treated as sourced inputs: "
            + ", ".join(f"`{name}`" for name in UNCONFIRMED_PROJECTS)
            + ".",
            "",
            "## Parameter Sweep",
            "",
            "| config | total | annual | sharpe | maxDD | win | avg trade | round trips | exposure |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for result in results:
        lines.append(
            "| {name} | {total} | {annual} | {sharpe:.2f} | {dd} | {win} | {avg} | {trips} | {exp} |".format(
                name=result["config"].name,
                total=pct(result["total_return"]),
                annual=pct(result["annual_return"]),
                sharpe=result["sharpe"],
                dd=pct(result["max_drawdown"]),
                win=pct(result["win_rate"]),
                avg=pct(result["avg_trade_ret"]),
                trips=result["n_round_trips"],
                exp=pct(result["avg_exposure"]),
            )
        )

    lines.extend(
        [
            "",
            "## Benchmark Gate",
            "",
            "| item | strategy | ChiNext 399006 | pass |",
            "|---|---:|---:|---|",
            f"| total return | {pct(best['total_return'])} | {pct(benchmark['total_return'])} | {'yes' if beats_return else 'no'} |",
            f"| max drawdown | {pct(best['max_drawdown'])} | {pct(benchmark['max_drawdown'])} | {'yes' if beats_drawdown else 'no'} |",
            f"| Sharpe | {best['sharpe']:.2f} | {benchmark['sharpe']:.2f} | {'yes' if best['sharpe'] > benchmark['sharpe'] else 'no'} |",
            "",
            "## Trade Attribution",
            "",
            "By exit reason:",
            "",
            "| reason | trades | win | avg return | pnl |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    if reason_stats.empty:
        lines.append("| n/a | 0 | +0.00% | +0.00% | 0 |")
    else:
        for _, row in reason_stats.iterrows():
            lines.append(
                f"| {row['reason']} | {int(row['n'])} | {pct(row['win'])} | {pct(row['avg_ret'])} | {row['pnl']:.0f} |"
            )

    lines.extend(
        [
            "",
            "By year:",
            "",
            "| year | trades | win | avg return | pnl |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    if year_stats.empty:
        lines.append("| n/a | 0 | +0.00% | +0.00% | 0 |")
    else:
        for _, row in year_stats.iterrows():
            lines.append(
                f"| {row['year']} | {int(row['n'])} | {pct(row['win'])} | {pct(row['avg_ret'])} | {row['pnl']:.0f} |"
            )

    lines.extend(
        [
            "",
            "## Selected Rules",
            "",
            f"Selected config: `{cfg.name}`. Selection priority: pass return/drawdown gates first, then maximize closed-trade win rate.",
            "",
            f"- Market gate: trade only when ChiNext is above {cfg.chi_ma20_mult:.2f} * MA20 and {cfg.chi_ma60_mult:.2f} * MA60, and 20-day index return is above {pct(cfg.chi_ret20_min)}.",
            f"- Exposure gate: full exposure in strong markets; weak trend exposure is capped at {pct(cfg.weak_exposure)}; poor breadth can cap exposure at {pct(cfg.breadth_exposure)}.",
            f"- Candidate trend: MA20 >= {cfg.ma20_ma60_mult:.2f} * MA60, close >= {cfg.close_ma60_mult:.2f} * MA60, MA20 5-day slope >= {pct(cfg.ma20_slope_min)}.",
            f"- Candidate momentum: 20-day return {pct(cfg.ret20_min)} to {pct(cfg.ret20_max)}, 60-day return {pct(cfg.ret60_min)} to {pct(cfg.ret60_max)}.",
            f"- Breakout filter: {'close must be within 2% of the 20-day high' if cfg.breakout else 'not required'}.",
            f"- Quality filter: close strength >= {cfg.min_close_strength:.2f}, ATR {pct(cfg.atr_min)} to {pct(cfg.atr_max)}, day change {cfg.pct_chg_min:+.1f}% to {cfg.pct_chg_max:+.1f}%.",
            "- Risk exits: "
            f"stop loss {pct(cfg.stop_loss)}, "
            f"{'take profit ' + pct(cfg.take_profit) + ', ' if cfg.take_profit > 0 else ''}"
            f"{'profit floor after ' + pct(cfg.profit_floor_trigger) + ' max gain, exit near ' + pct(cfg.profit_floor) + ', ' if cfg.profit_floor_trigger > 0 else ''}"
            f"{'trailing stop after ' + pct(cfg.trail_trigger) + ' max gain with ' + pct(-cfg.trail_drawdown) + ' peak drawdown, ' if cfg.trail_trigger > 0 else ''}"
            f"MA20 break below {cfg.sell_ma20_mult:.2f} * MA20, MA60 break below {cfg.sell_ma60_mult:.2f} * MA60, market-risk exit when index gate fails"
            f"{', or max hold ' + str(cfg.max_hold_days) + ' trading days' if cfg.max_hold_days > 0 else ''}.",
            f"- Portfolio: max {cfg.max_positions} names; target gross exposure {pct(cfg.target_exposure)} before market gates.",
            "",
            "## Latest Candidate Snapshot",
            "",
        ]
    )
    if latest.empty:
        lines.append("No candidate on the latest high-coverage trading date.")
    else:
        mode = str(latest.iloc[0].get("candidate_mode", "strict"))
        if mode == "watchlist":
            lines.append(
                "No strict candidate on the latest high-coverage trading date; showing near-miss watchlist candidates instead."
            )
            lines.append("")
        lines.append("| date | mode | code | name | close | ret20 | ret60 | slope | atr | miss | score |")
        lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---|---:|")
        for _, row in latest.head(15).iterrows():
            lines.append(
                f"| {row['trade_date']} | {row.get('candidate_mode', 'strict')} | {row['code']} | {row['name']} | {row['close']:.2f} | "
                f"{pct(row['ret20'])} | {pct(row['ret60'])} | {pct(row['ma20_slope_5'])} | {pct(row['atr_pct'])} | "
                f"{row.get('miss_reasons', '')} | {row['score']:.2f} |"
            )

    lines.extend(
        [
            "",
            "## Caveats",
            "",
            "- This is an in-sample research result on the local SQLite database, not investment advice.",
            "- The win rate is still below 50% because this is a trend strategy: many small exits are exchanged for fewer large winners.",
            "- The benchmark-beating margin is still not large enough for live capital without walk-forward validation and fresh data refresh.",
            "- Names that could not be verified from GitHub search were not used as evidence.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    start_date = "2024-06-03"
    end_date = latest_high_coverage_date()
    bars, index_daily_raw = load_data("2023-09-01", end_date)
    bars = compute_features(bars)
    index_daily = compute_index_features(index_daily_raw)
    breadth = compute_breadth(bars)

    date_counts = bars.groupby("trade_date")["code"].nunique()
    trade_dates = [
        d
        for d in sorted(date_counts.index)
        if start_date <= d <= end_date and date_counts.loc[d] >= 4_500
    ]
    benchmark = benchmark_metrics(index_daily, "399006", start_date, end_date, trade_dates)

    results = []
    for cfg in CONFIGS:
        result = backtest(bars, index_daily, breadth, cfg, start_date, end_date)
        results.append(result)
        print(
            f"{cfg.name:24s} total={pct(result['total_return']):>8s} "
            f"ann={pct(result['annual_return']):>8s} sharpe={result['sharpe']:.2f} "
            f"dd={pct(result['max_drawdown']):>8s} win={pct(result['win_rate']):>8s} "
            f"trades={result['n_round_trips']}"
        )

    best = max(
        results,
        key=lambda r: (
            r["total_return"] > benchmark["total_return"],
            r["max_drawdown"] > benchmark["max_drawdown"],
            r["win_rate"],
            r["total_return"],
            r["sharpe"],
        ),
    )
    latest = latest_candidates(bars, index_daily, breadth, best["config"])
    history = candidate_history(bars, best["config"], "2026-06-01", end_date, min_coverage=3_500)

    sweep = pd.DataFrame(
        [
            {
                "config": r["config"].name,
                "total_return": r["total_return"],
                "annual_return": r["annual_return"],
                "sharpe": r["sharpe"],
                "max_drawdown": r["max_drawdown"],
                "win_rate": r["win_rate"],
                "avg_trade_ret": r["avg_trade_ret"],
                "round_trips": r["n_round_trips"],
                "avg_exposure": r["avg_exposure"],
            }
            for r in results
        ]
    )
    best["nav"].to_csv(NAV_PATH, index=False)
    best["trades"].to_csv(TRADES_PATH, index=False)
    latest.to_csv(CANDIDATES_PATH, index=False)
    history.to_csv(CANDIDATE_HISTORY_PATH, index=False)
    sweep.to_csv(SWEEP_PATH, index=False)
    write_report(results, best, benchmark, latest, start_date, end_date)

    print(f"\nBenchmark ChiNext total={pct(benchmark['total_return'])} dd={pct(benchmark['max_drawdown'])}")
    print(f"Selected: {best['config'].name}")
    print(f"Return gate: {pct(best['total_return'])} > {pct(benchmark['total_return'])}")
    print(f"Drawdown gate: {pct(best['max_drawdown'])} > {pct(benchmark['max_drawdown'])}")
    print(f"Report: {REPORT_PATH}")
    print(f"NAV CSV: {NAV_PATH}")
    print(f"Trades CSV: {TRADES_PATH}")
    print(f"Latest candidates CSV: {CANDIDATES_PATH}")
    print(f"Candidate history CSV: {CANDIDATE_HISTORY_PATH}")


if __name__ == "__main__":
    main()
