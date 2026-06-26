"""
Fast signal-level win-rate exploration.

This is not a portfolio backtest. It answers a narrower question first:
for a small set of economically meaningful entry filters, if we generate a
close signal, buy next open, and sell after a fixed number of sessions, which
filters improve single-trade win rate after rough transaction costs?

Run:
    python3 backend/scripts/explore_win_rate_filters.py
"""

from __future__ import annotations

import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd


ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "data" / "quat_master.db"
CSV_PATH = ROOT_DIR / "data" / "win_rate_filter_exploration.csv"
REPORT_PATH = ROOT_DIR / "data" / "win_rate_filter_exploration.md"


@dataclass(frozen=True)
class RuleSpec:
    name: str
    family: str
    note: str
    mask_fn: Callable[[pd.DataFrame], pd.Series]


def load_data(load_start: str, end_date: str) -> pd.DataFrame:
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
    conn.close()
    bars["trade_date"] = bars["trade_date"].astype(str)
    for col in ["open", "high", "low", "close", "volume", "amount", "pct_chg"]:
        bars[col] = pd.to_numeric(bars[col], errors="coerce", downcast="float")
    bars["is_st"] = pd.to_numeric(bars["is_st"], errors="coerce").fillna(0).astype("int8")
    return bars


def compute_features(bars: pd.DataFrame) -> pd.DataFrame:
    bars = bars.sort_values(["code", "trade_date"]).reset_index(drop=True).copy()
    g = bars.groupby("code", group_keys=False)

    prev_close = g["close"].shift(1)
    for window in [5, 10, 20, 60]:
        min_periods = max(3, int(window * 0.75))
        bars[f"ma{window}"] = (
            bars.groupby("code")["close"]
            .rolling(window, min_periods=min_periods)
            .mean()
            .reset_index(level=0, drop=True)
        )
        bars[f"ret{window}"] = g["close"].pct_change(window)

    bars["ma20_slope_5"] = bars["ma20"] / g["ma20"].shift(5) - 1
    bars["std20"] = (
        bars.groupby("code")["close"]
        .rolling(20, min_periods=15)
        .std()
        .reset_index(level=0, drop=True)
    )
    bars["z20"] = (bars["close"] - bars["ma20"]) / bars["std20"].replace(0, np.nan)
    bars["high20"] = (
        bars.groupby("code")["high"]
        .rolling(20, min_periods=15)
        .max()
        .reset_index(level=0, drop=True)
    )
    bars["low20"] = (
        bars.groupby("code")["low"]
        .rolling(20, min_periods=15)
        .min()
        .reset_index(level=0, drop=True)
    )
    bars["close_strength"] = (bars["close"] - bars["low"]) / (bars["high"] - bars["low"] + 1e-10)
    bars["intraday_ret"] = bars["close"] / bars["open"] - 1
    bars["liquidity_proxy"] = bars["close"] * bars["volume"]
    bars["liquidity_ma20"] = (
        bars.groupby("code")["liquidity_proxy"]
        .rolling(20, min_periods=10)
        .mean()
        .reset_index(level=0, drop=True)
    )

    true_range = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - prev_close).abs(),
            (bars["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    bars["atr20"] = (
        true_range.groupby(bars["code"])
        .rolling(20, min_periods=10)
        .mean()
        .reset_index(level=0, drop=True)
    )
    bars["atr_pct"] = bars["atr20"] / bars["close"]

    delta = g["close"].diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = (
        gain.groupby(bars["code"])
        .rolling(14, min_periods=10)
        .mean()
        .reset_index(level=0, drop=True)
    )
    avg_loss = (
        loss.groupby(bars["code"])
        .rolling(14, min_periods=10)
        .mean()
        .reset_index(level=0, drop=True)
    )
    rs = avg_gain / avg_loss.replace(0, np.nan)
    bars["rsi14"] = (100 - 100 / (1 + rs)).fillna(50)

    bars["buy_open"] = g["open"].shift(-1)
    for hold_days in [2, 3, 5, 8, 10, 15, 20]:
        bars[f"sell_open_{hold_days}"] = g["open"].shift(-(1 + hold_days))
        # Approximate 10bp buy slip, 10bp sell slip, commissions, and sell stamp.
        bars[f"fret_{hold_days}"] = bars[f"sell_open_{hold_days}"] / bars["buy_open"] - 1 - 0.0028
    return bars


def valid_base(bars: pd.DataFrame, start_date: str, end_date: str) -> pd.Series:
    date_counts = bars.groupby("trade_date")["code"].nunique()
    valid_dates = set(date_counts[(date_counts >= 4_500) & (date_counts.index >= start_date) & (date_counts.index <= end_date)].index)
    return (
        bars["trade_date"].isin(valid_dates)
        & (bars["is_st"] == 0)
        & (~bars["name"].fillna("").str.contains("ST", case=False, regex=False))
        & (bars["close"] >= 5)
        & (bars["liquidity_ma20"] >= 2_000_000)
        & bars["buy_open"].notna()
    )


def build_rules(base: pd.Series) -> list[RuleSpec]:
    rules: list[RuleSpec] = []

    def add(name: str, family: str, note: str, fn: Callable[[pd.DataFrame], pd.Series]) -> None:
        rules.append(RuleSpec(name=name, family=family, note=note, mask_fn=lambda df, inner=fn: base & inner(df)))

    for slope in [0.0, 0.02, 0.04]:
        for strength in [0.55, 0.70, 0.82]:
            add(
                f"breakout_quality_s{slope:.2f}_c{strength:.2f}",
                "breakout",
                "20-day high breakout with stronger close location and MA20 slope.",
                lambda d, slope=slope, strength=strength: (
                    (d["ma20"] >= d["ma60"])
                    & (d["close"] >= d["ma60"])
                    & (d["ma20_slope_5"] >= slope)
                    & d["ret20"].between(0.06, 0.45)
                    & d["ret60"].between(0.12, 1.20)
                    & d["atr_pct"].between(0.012, 0.065)
                    & d["pct_chg"].between(-1.0, 7.0)
                    & (d["close"] >= d["high20"] * 0.98)
                    & (d["close_strength"] >= strength)
                ),
            )

    for zmax in [-0.8, -0.5, -0.2, 0.1]:
        for rsi_max in [45, 50, 55]:
            add(
                f"trend_pullback_z{zmax:.1f}_rsi{rsi_max}",
                "pullback",
                "Buy pullbacks inside an existing uptrend, avoiding weak MA60 structures.",
                lambda d, zmax=zmax, rsi_max=rsi_max: (
                    (d["ma20"] >= d["ma60"] * 1.01)
                    & (d["close"] >= d["ma60"] * 0.99)
                    & (d["ma20_slope_5"] >= 0.0)
                    & (d["z20"] <= zmax)
                    & (d["rsi14"].between(34, rsi_max))
                    & d["ret20"].between(-0.03, 0.30)
                    & d["ret60"].between(0.08, 0.90)
                    & d["atr_pct"].between(0.012, 0.055)
                    & d["pct_chg"].between(-5.0, 2.0)
                    & (d["close_strength"] >= 0.35)
                ),
            )

    for rsi_min, strength in [(45, 0.55), (50, 0.60), (55, 0.65)]:
        add(
            f"pullback_reclaim_rsi{rsi_min}_c{strength:.2f}",
            "reclaim",
            "Pullback has already reclaimed intraday strength, looking for short rebound.",
            lambda d, rsi_min=rsi_min, strength=strength: (
                (d["ma20"] >= d["ma60"] * 1.005)
                & (d["close"] >= d["ma20"] * 0.985)
                & (d["close"] <= d["ma20"] * 1.04)
                & (d["ma20_slope_5"] >= -0.005)
                & d["ret20"].between(0.00, 0.35)
                & d["ret60"].between(0.06, 0.90)
                & d["rsi14"].between(rsi_min, 68)
                & d["atr_pct"].between(0.012, 0.055)
                & d["pct_chg"].between(0.0, 5.0)
                & (d["intraday_ret"] > 0)
                & (d["close_strength"] >= strength)
            ),
        )

    return rules


def evaluate_rules(bars: pd.DataFrame, rules: list[RuleSpec]) -> pd.DataFrame:
    rows = []
    for rule in rules:
        mask = rule.mask_fn(bars)
        signal_count = int(mask.sum())
        if signal_count < 50:
            continue
        subset = bars.loc[mask]
        for hold_days in [2, 3, 5, 8, 10, 15, 20]:
            returns = subset[f"fret_{hold_days}"].dropna()
            if len(returns) < 50:
                continue
            rows.append(
                {
                    "rule": rule.name,
                    "family": rule.family,
                    "hold_days": hold_days,
                    "signals": int(len(returns)),
                    "win_rate": float((returns > 0).mean()),
                    "mean_return": float(returns.mean()),
                    "median_return": float(returns.median()),
                    "q10_return": float(returns.quantile(0.10)),
                    "q90_return": float(returns.quantile(0.90)),
                    "note": rule.note,
                }
            )
    return pd.DataFrame(rows).sort_values(["win_rate", "mean_return", "signals"], ascending=[False, False, False])


def pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def write_report(results: pd.DataFrame, start_date: str, end_date: str) -> None:
    lines = [
        "# Win-Rate Filter Exploration",
        "",
        f"Period: {start_date} to {end_date}",
        "Method: close signal, buy next open, fixed hold, rough transaction cost/slippage of 28bp.",
        "",
        "## Top Rules By Win Rate",
        "",
        "| rule | family | hold | signals | win | mean | median | q10 | q90 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for _, row in results.head(25).iterrows():
        lines.append(
            f"| {row['rule']} | {row['family']} | {int(row['hold_days'])} | {int(row['signals'])} | "
            f"{pct(row['win_rate'])} | {pct(row['mean_return'])} | {pct(row['median_return'])} | "
            f"{pct(row['q10_return'])} | {pct(row['q90_return'])} |"
        )

    lines.extend(
        [
            "",
            "## Top Rules By Mean Return",
            "",
            "| rule | family | hold | signals | win | mean | median | q10 | q90 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    mean_ranked = results[results["signals"] >= 100].sort_values(["mean_return", "win_rate"], ascending=[False, False]).head(25)
    for _, row in mean_ranked.iterrows():
        lines.append(
            f"| {row['rule']} | {row['family']} | {int(row['hold_days'])} | {int(row['signals'])} | "
            f"{pct(row['win_rate'])} | {pct(row['mean_return'])} | {pct(row['median_return'])} | "
            f"{pct(row['q10_return'])} | {pct(row['q90_return'])} |"
        )

    lines.extend(
        [
            "",
            "## Caveats",
            "",
            "- This is a signal distribution test, not a capital-constrained portfolio simulation.",
            "- Fixed-hold exits are only used to identify promising filters; final validation still needs the full T+1 portfolio backtest.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    start_date = "2025-06-02"
    end_date = "2026-06-11"
    print("loading bars...", file=sys.stderr, flush=True)
    bars = load_data("2025-01-02", end_date)
    print(f"loaded rows: {len(bars)}", file=sys.stderr, flush=True)
    print("computing features...", file=sys.stderr, flush=True)
    bars = compute_features(bars)
    print("building rules...", file=sys.stderr, flush=True)
    base = valid_base(bars, start_date, end_date)
    rules = build_rules(base)
    print(f"evaluating {len(rules)} rules...", file=sys.stderr, flush=True)
    results = evaluate_rules(bars, rules)
    results.to_csv(CSV_PATH, index=False)
    write_report(results, start_date, end_date)

    print(results.head(20).to_string(index=False))
    print(f"\nCSV: {CSV_PATH}")
    print(f"Report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
