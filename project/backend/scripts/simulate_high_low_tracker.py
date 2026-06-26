"""
High-low tracker strategy research.

The strategy is deliberately offline/research-only:
- Generate signals from today's close.
- Execute pending orders at the next trading day's open.
- Respect A-share T+1 by never selling on the same session a buy is executed.
- Include commission, stamp tax, and configurable slippage.

Run:
    python3 backend/scripts/simulate_high_low_tracker.py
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
REPORT_PATH = ROOT_DIR / "data" / "high_low_tracker_report.md"
NAV_PATH = ROOT_DIR / "data" / "high_low_tracker_nav.csv"
TRADES_PATH = ROOT_DIR / "data" / "high_low_tracker_trades.csv"
CANDIDATES_PATH = ROOT_DIR / "data" / "high_low_tracker_latest_candidates.csv"


@dataclass(frozen=True)
class TrackerConfig:
    name: str
    entry_z: float
    exit_z: float
    entry_rsi_max: float
    stop_loss: float
    take_profit: float
    max_hold_days: int
    max_positions: int
    max_position_pct: float
    min_amount: float
    min_market_breadth: float


BASE_CONFIGS = [
    TrackerConfig(
        name="balanced",
        entry_z=-0.65,
        exit_z=0.55,
        entry_rsi_max=58,
        stop_loss=-0.055,
        take_profit=0.070,
        max_hold_days=8,
        max_positions=5,
        max_position_pct=0.10,
        min_amount=2_000_000,
        min_market_breadth=0.42,
    ),
    TrackerConfig(
        name="conservative",
        entry_z=-0.85,
        exit_z=0.45,
        entry_rsi_max=55,
        stop_loss=-0.045,
        take_profit=0.060,
        max_hold_days=7,
        max_positions=4,
        max_position_pct=0.10,
        min_amount=5_000_000,
        min_market_breadth=0.45,
    ),
    TrackerConfig(
        name="active_grid",
        entry_z=-0.50,
        exit_z=0.75,
        entry_rsi_max=60,
        stop_loss=-0.060,
        take_profit=0.085,
        max_hold_days=10,
        max_positions=6,
        max_position_pct=0.09,
        min_amount=1_500_000,
        min_market_breadth=0.40,
    ),
    TrackerConfig(
        name="tight_risk",
        entry_z=-0.45,
        exit_z=0.55,
        entry_rsi_max=60,
        stop_loss=-0.035,
        take_profit=0.060,
        max_hold_days=6,
        max_positions=5,
        max_position_pct=0.08,
        min_amount=2_000_000,
        min_market_breadth=0.46,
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
        SELECT code, trade_date, open, close, pct_chg
        FROM (
            SELECT
                code, trade_date, open, close,
                (close / LAG(close) OVER (PARTITION BY code ORDER BY trade_date) - 1) * 100 AS pct_chg
            FROM index_daily
            WHERE trade_date BETWEEN ? AND ?
        )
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
    bars["ret_1d"] = bars["close"] / prev_close - 1
    bars["intraday_ret"] = bars["close"] / bars["open"] - 1
    bars["close_strength"] = (bars["close"] - bars["low"]) / (bars["high"] - bars["low"] + 1e-10)
    bars["ma10"] = g["close"].transform(lambda x: x.rolling(10, min_periods=8).mean())
    bars["ma20"] = g["close"].transform(lambda x: x.rolling(20, min_periods=15).mean())
    bars["ma60"] = g["close"].transform(lambda x: x.rolling(60, min_periods=45).mean())
    bars["std20"] = g["close"].transform(lambda x: x.rolling(20, min_periods=15).std())
    bars["ma20_slope_5"] = bars["ma20"] / g["ma20"].shift(5) - 1
    bars["ret_20d"] = bars["close"] / g["close"].shift(20) - 1
    bars["ret_60d"] = bars["close"] / g["close"].shift(60) - 1
    bars["high20"] = g["high"].transform(lambda x: x.rolling(20, min_periods=15).max())
    bars["low20"] = g["low"].transform(lambda x: x.rolling(20, min_periods=15).min())
    bars["range20_pct"] = (bars["high20"] - bars["low20"]) / bars["ma20"]

    true_range = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - prev_close).abs(),
            (bars["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    bars["tr"] = true_range
    bars["atr14"] = g["tr"].transform(lambda x: x.rolling(14, min_periods=10).mean())
    bars["atr_pct"] = bars["atr14"] / bars["close"]
    bars["z20"] = (bars["close"] - bars["ma20"]) / bars["std20"].replace(0, np.nan)
    # Some imported Tencent daily bars have amount=0. Use close * volume as a
    # stable liquidity proxy for cross-sectional filtering.
    bars["liquidity_proxy"] = bars["close"] * bars["volume"]
    bars["liquidity_ma5"] = g["liquidity_proxy"].transform(lambda x: x.rolling(5, min_periods=3).mean())

    delta = g["close"].diff()
    gain = delta.where(delta > 0, 0.0)
    loss = (-delta.where(delta < 0, 0.0))
    avg_gain = gain.groupby(bars["code"]).transform(lambda x: x.rolling(14, min_periods=10).mean())
    avg_loss = loss.groupby(bars["code"]).transform(lambda x: x.rolling(14, min_periods=10).mean())
    rs = avg_gain / avg_loss.replace(0, np.nan)
    bars["rsi14"] = 100 - 100 / (1 + rs)
    bars["rsi14"] = bars["rsi14"].fillna(50)

    return bars


def market_filters(bars: pd.DataFrame, index_daily: pd.DataFrame) -> pd.DataFrame:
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

    sh = index_daily[index_daily["code"] == "000001"].copy()
    sh = sh.sort_values("trade_date")
    sh["idx_ma20"] = sh["close"].rolling(20, min_periods=15).mean()
    sh["index_ok"] = (sh["close"] >= sh["idx_ma20"] * 0.99) & (sh["pct_chg"].fillna(0) > -1.5)
    sh = sh[["trade_date", "index_ok"]]

    out = breadth.merge(sh, on="trade_date", how="left")
    out["index_ok"] = out["index_ok"].where(out["index_ok"].notna(), True).astype(bool)
    return out


def candidate_pool(day: pd.DataFrame, cfg: TrackerConfig, mkt_row: pd.Series) -> pd.DataFrame:
    if mkt_row["advance_ratio"] < cfg.min_market_breadth or not bool(mkt_row["index_ok"]):
        return pd.DataFrame()

    clean = day[
        (day["is_st"] == 0)
        & (~day["name"].fillna("").str.contains("ST", case=False, regex=False))
        & (day["close"] > 5)
        & (day["liquidity_ma5"] >= cfg.min_amount)
        & (day["z20"] <= cfg.entry_z)
        & (day["rsi14"] <= cfg.entry_rsi_max)
        & (day["rsi14"] >= 34)
        & (day["close"] >= day["ma60"] * 1.01)
        & (day["ma20"] >= day["ma60"] * 1.015)
        & (day["ma20_slope_5"] >= 0.0)
        & (day["ret_20d"].between(0.04, 0.25))
        & (day["range20_pct"].between(0.06, 0.30))
        & (day["atr_pct"].between(0.012, 0.055))
        & (day["pct_chg"].between(-1.0, 3.0))
        & (day["intraday_ret"] > 0)
        & (day["close_strength"] >= 0.60)
    ].copy()

    if clean.empty:
        return clean

    clean["score"] = (
        (-clean["z20"]) * 1.35
        + ((cfg.entry_rsi_max - clean["rsi14"]) / 40).clip(lower=0)
        + (clean["ma20_slope_5"] * 18).clip(lower=-0.6, upper=0.8)
        + (clean["liquidity_ma5"] / 25_000_000).clip(upper=1.0) * 0.25
        + clean["close_strength"] * 0.35
        - clean["atr_pct"].clip(upper=0.12) * 2.0
    )
    return clean.sort_values("score", ascending=False)


def should_sell(pos: Dict, row: pd.Series, cfg: TrackerConfig, current_idx: int) -> Tuple[bool, str]:
    hold_days = current_idx - pos["buy_idx"]
    gross_ret = row["close"] / pos["avg_cost"] - 1
    upper_band_hit = row["z20"] >= cfg.exit_z
    atr_take_profit = row["close"] >= max(row["ma20"] + 0.85 * row["atr14"], pos["avg_cost"] * (1 + cfg.take_profit))
    trend_break = row["close"] < row["ma60"] * 0.95 or row["ma20_slope_5"] < -0.055

    if gross_ret <= cfg.stop_loss:
        return True, "stop_loss"
    if trend_break:
        return True, "trend_break"
    if gross_ret >= cfg.take_profit:
        return True, "take_profit"
    if upper_band_hit or atr_take_profit:
        return True, "high_band"
    if hold_days >= cfg.max_hold_days:
        return True, "time_exit"
    return False, ""


def backtest(
    bars: pd.DataFrame,
    market: pd.DataFrame,
    cfg: TrackerConfig,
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
    market_by_date = market.set_index("trade_date")
    grouped = bars[bars["trade_date"].isin(trade_dates)].groupby("trade_date", sort=True)

    cash = float(initial_cash)
    positions: Dict[str, Dict] = {}
    pending_orders: List[Dict] = []
    nav_records: List[Dict] = []
    trades: List[Dict] = []
    slip = slippage_bps / 10_000

    def mark_to_market(day_idx: pd.DataFrame) -> float:
        value = cash
        for code, pos in positions.items():
            if code in day_idx.index:
                value += float(day_idx.loc[code, "close"]) * pos["shares"]
            else:
                value += pos["avg_cost"] * pos["shares"]
        return value

    for date_idx, trade_date in enumerate(trade_dates):
        day = grouped.get_group(trade_date).set_index("code")

        # Execute yesterday's sell orders first, then buy orders.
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
            alloc = min(order["alloc"], cash * 0.98)
            shares = int(alloc / price / 100) * 100
            if shares < 100:
                continue
            amount = price * shares
            commission = max(amount * 0.0003, 5.0)
            total_cost = amount + commission
            if total_cost > cash:
                continue
            cash -= total_cost
            positions[code] = {
                "name": str(day.loc[code, "name"]),
                "shares": shares,
                "avg_cost": price,
                "buy_idx": date_idx,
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
        nav = mark_to_market(day)
        nav_records.append(
            {
                "date": trade_date,
                "nav": nav,
                "cash": cash,
                "positions": len(positions),
                "exposure": (nav - cash) / nav if nav > 0 else 0,
            }
        )

        sell_orders = []
        for code, pos in list(positions.items()):
            if code not in day.index:
                continue
            sell, reason = should_sell(pos, day.loc[code], cfg, date_idx)
            if sell:
                sell_orders.append({"side": "sell", "code": code, "reason": reason})

        mkt_row = market_by_date.loc[trade_date] if trade_date in market_by_date.index else pd.Series(
            {"advance_ratio": 0.5, "index_ok": True}
        )
        slots_after_sells = cfg.max_positions - (len(positions) - len(sell_orders))
        buy_orders = []
        if slots_after_sells > 0:
            candidates = candidate_pool(day.reset_index(), cfg, mkt_row)
            if not candidates.empty:
                held_or_selling = set(positions.keys())
                budget_nav = nav
                cash_next = cash
                for order in sell_orders:
                    code = order["code"]
                    if code in positions and code in day.index:
                        cash_next += float(day.loc[code, "close"]) * positions[code]["shares"] * 0.995
                        held_or_selling.discard(code)

                per_trade_cap = budget_nav * cfg.max_position_pct
                for _, row in candidates.iterrows():
                    code = row["code"]
                    if code in held_or_selling:
                        continue
                    alloc = min(per_trade_cap, cash_next / max(slots_after_sells - len(buy_orders), 1))
                    if alloc < 8_000:
                        continue
                    buy_orders.append({"side": "buy", "code": code, "alloc": alloc, "reason": "low_band"})
                    held_or_selling.add(code)
                    cash_next -= alloc
                    if len(buy_orders) >= slots_after_sells:
                        break

        pending_orders = sell_orders + buy_orders

    nav_df = pd.DataFrame(nav_records)
    trades_df = pd.DataFrame(trades)
    metrics = compute_metrics(nav_df, trades_df, initial_cash)
    metrics.update({"config": cfg, "nav": nav_df, "trades": trades_df})
    return metrics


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
    avg_hold = sells["hold_days"].mean() if not sells.empty else 0.0
    return {
        "total_return": total_return,
        "annual_return": annual_return,
        "sharpe": sharpe,
        "max_drawdown": drawdown.min(),
        "n_trades": int(len(trades)),
        "n_round_trips": int(len(sells)),
        "win_rate": win_rate,
        "avg_trade_ret": avg_trade,
        "avg_hold_days": avg_hold,
        "avg_exposure": nav["exposure"].mean(),
        "final_nav": nav["nav"].iloc[-1],
    }


def benchmark_returns(index_daily: pd.DataFrame, start_date: str, end_date: str) -> Dict[str, float]:
    out = {}
    names = {"000001": "SSE", "399006": "ChiNext", "000300": "CSI300"}
    for code, name in names.items():
        df = index_daily[
            (index_daily["code"] == code)
            & (index_daily["trade_date"] >= start_date)
            & (index_daily["trade_date"] <= end_date)
        ].sort_values("trade_date")
        if len(df) >= 2:
            out[name] = df["close"].iloc[-1] / df["close"].iloc[0] - 1
    return out


def latest_candidates(bars: pd.DataFrame, market: pd.DataFrame, cfg: TrackerConfig) -> pd.DataFrame:
    counts = bars.groupby("trade_date")["code"].nunique()
    latest = counts[counts >= 4_500].index.max()
    day = bars[bars["trade_date"] == latest].copy()
    mkt = market[market["trade_date"] == latest]
    mkt_row = mkt.iloc[0] if not mkt.empty else pd.Series({"advance_ratio": 0.5, "index_ok": True})
    cands = candidate_pool(day, cfg, mkt_row)
    if cands.empty:
        return cands
    cols = [
        "trade_date",
        "code",
        "name",
        "close",
        "ma20",
        "ma60",
        "z20",
        "rsi14",
        "atr_pct",
        "ma20_slope_5",
        "liquidity_ma5",
        "score",
    ]
    return cands[cols].head(30)


def format_pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def write_report(
    results: List[Dict],
    benchmarks: Dict[str, float],
    latest: pd.DataFrame,
    start_date: str,
    end_date: str,
) -> None:
    best = max(results, key=lambda x: x["sharpe"])
    lines = [
        "# High-Low Tracker Strategy Report",
        "",
        f"Period: {start_date} to {end_date}",
        "Execution: close signal, next-open fill, T+1, commission 3bp/min 5, sell stamp 5bp, slippage 10bp each side.",
        "",
        "## Parameter Sweep",
        "",
        "| config | total | annual | sharpe | maxDD | win | avg trade | avg hold | round trips | exposure |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            "| {name} | {total} | {annual} | {sharpe:.2f} | {dd} | {win} | {avg} | {hold:.1f} | {trips} | {exposure} |".format(
                name=r["config"].name,
                total=format_pct(r["total_return"]),
                annual=format_pct(r["annual_return"]),
                sharpe=r["sharpe"],
                dd=format_pct(r["max_drawdown"]),
                win=format_pct(r["win_rate"]),
                avg=format_pct(r["avg_trade_ret"]),
                hold=r["avg_hold_days"],
                trips=r["n_round_trips"],
                exposure=format_pct(r["avg_exposure"]),
            )
        )
    lines.extend(["", "## Benchmarks", ""])
    for name, ret in benchmarks.items():
        lines.append(f"- {name}: {format_pct(ret)}")

    cfg = best["config"]
    lines.extend(
        [
            "",
            "## Selected Design",
            "",
            f"Selected config: `{cfg.name}` by highest Sharpe in this sweep.",
            "",
            "Rules:",
            f"- Buy low: close z-score <= {cfg.entry_z}, 34 <= RSI <= {cfg.entry_rsi_max}, intraday close strength >= 0.60.",
            "- Trend gate: close >= 1.01 * MA60, MA20 >= 1.015 * MA60, MA20 5-day slope >= 0, 20-day return between +4% and +25%.",
            f"- Sell high: z-score >= {cfg.exit_z}, or price reaches MA20 + 0.85 ATR / profit target.",
            f"- Risk exits: stop {format_pct(cfg.stop_loss)}, trend break below 0.95 * MA60, or max hold {cfg.max_hold_days} trading days.",
            f"- Portfolio: max {cfg.max_positions} names, max {format_pct(cfg.max_position_pct)} NAV per name, market breadth floor {format_pct(cfg.min_market_breadth)}.",
            "",
            "## Latest Candidate Snapshot",
            "",
        ]
    )
    if latest.empty:
        lines.append("No candidate on latest high-coverage trading date.")
    else:
        lines.append("| date | code | name | close | z20 | rsi | ma20 slope | score |")
        lines.append("|---|---|---|---:|---:|---:|---:|---:|")
        for _, row in latest.head(15).iterrows():
            lines.append(
                f"| {row['trade_date']} | {row['code']} | {row['name']} | {row['close']:.2f} | "
                f"{row['z20']:.2f} | {row['rsi14']:.1f} | {row['ma20_slope_5'] * 100:+.2f}% | {row['score']:.2f} |"
            )
    lines.extend(
        [
            "",
            "## Caveats",
            "",
            "- Daily bars cannot prove true intraday high-sell-low-buy fills; this is a conservative daily tracker approximation.",
            "- A few historical dates have partial coverage; dates below 4500 stocks are skipped.",
            "- This is research infrastructure, not investment advice.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    start_date = "2024-06-03"
    end_date = "2026-06-11"
    bars, index_daily = load_data("2024-01-02", end_date)
    bars = compute_features(bars)
    market = market_filters(bars, index_daily)

    results = []
    for cfg in BASE_CONFIGS:
        result = backtest(bars, market, cfg, start_date, end_date)
        results.append(result)
        print(
            f"{cfg.name:12s} total={format_pct(result['total_return']):>8s} "
            f"ann={format_pct(result['annual_return']):>8s} "
            f"sharpe={result['sharpe']:.2f} dd={format_pct(result['max_drawdown']):>8s} "
            f"win={format_pct(result['win_rate']):>8s} trades={result['n_round_trips']}"
        )

    best = max(results, key=lambda x: x["sharpe"])
    latest = latest_candidates(bars, market, best["config"])
    benchmarks = benchmark_returns(index_daily, start_date, end_date)

    best["nav"].to_csv(NAV_PATH, index=False)
    best["trades"].to_csv(TRADES_PATH, index=False)
    latest.to_csv(CANDIDATES_PATH, index=False)
    write_report(results, benchmarks, latest, start_date, end_date)

    print(f"\nSelected: {best['config'].name}")
    print(f"Report: {REPORT_PATH}")
    print(f"NAV CSV: {NAV_PATH}")
    print(f"Trades CSV: {TRADES_PATH}")
    print(f"Latest candidates CSV: {CANDIDATES_PATH}")


if __name__ == "__main__":
    main()
