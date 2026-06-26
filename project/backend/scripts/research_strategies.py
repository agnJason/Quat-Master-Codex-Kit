"""
Quantitative Strategy Research
==============================
Research and backtest multiple strategies using historical A-stock data.

Strategies:
1. Auction Gap Strategy (竞价强度策略) - Open gap + volume surge signals
2. Momentum Breakout (动量突破) - Price breaks above N-day high with volume
3. Mean Reversion (均值回归) - Oversold bounce
4. Volume-Price Divergence (量价背离) - Price up but volume declining = sell
5. Multi-Factor Composite (多因子复合) - Combine top signals

Usage:
    cd backend
    source venv/bin/activate
    python -m scripts.research_strategies
"""

import sys
import sqlite3
from pathlib import Path
from datetime import datetime

import pandas as pd
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.config import DATA_DIR


def load_market_data(start_date="2024-06-01", end_date="2026-06-02"):
    """Load all daily bars into a structured format."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    df = pd.read_sql(
        """SELECT code, trade_date, open, high, low, close, volume, pct_chg
           FROM daily_bars
           WHERE trade_date BETWEEN ? AND ?
           ORDER BY trade_date, code""",
        conn, params=[start_date, end_date]
    )
    conn.close()

    # Filter stocks with enough data
    counts = df.groupby("code").size()
    valid_codes = counts[counts >= 100].index
    df = df[df["code"].isin(valid_codes)]

    logger.info(f"Loaded {len(df)} bars, {df['code'].nunique()} stocks, "
                f"{df['trade_date'].nunique()} trading days")
    return df


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """Compute technical features for each stock-day."""
    logger.info("Computing features...")

    # Sort by code and date
    df = df.sort_values(["code", "trade_date"]).reset_index(drop=True)

    # Group by code for rolling calculations
    grouped = df.groupby("code")

    # Previous close (for gap calculation)
    df["prev_close"] = grouped["close"].shift(1)
    df["prev_volume"] = grouped["volume"].shift(1)

    # 1. Auction Gap (开盘跳空) = (open - prev_close) / prev_close
    df["gap_pct"] = (df["open"] - df["prev_close"]) / df["prev_close"] * 100

    # 2. Volume ratio vs 5-day average
    df["vol_ma5"] = grouped["volume"].transform(lambda x: x.rolling(5).mean().shift(1))
    df["vol_ratio"] = df["volume"] / df["vol_ma5"]

    # 3. Open strength: (open - low) / (high - low) -- how strong is the open relative to range
    df["open_strength"] = (df["open"] - df["low"]) / (df["high"] - df["low"] + 1e-10)

    # 4. Close strength: (close - low) / (high - low)
    df["close_strength"] = (df["close"] - df["low"]) / (df["high"] - df["low"] + 1e-10)

    # 5. Intraday return: close vs open
    df["intraday_ret"] = (df["close"] - df["open"]) / df["open"] * 100

    # 6. Moving averages
    df["ma5"] = grouped["close"].transform(lambda x: x.rolling(5).mean())
    df["ma10"] = grouped["close"].transform(lambda x: x.rolling(10).mean())
    df["ma20"] = grouped["close"].transform(lambda x: x.rolling(20).mean())
    df["ma60"] = grouped["close"].transform(lambda x: x.rolling(60).mean())

    # 7. Price vs MA (trend position)
    df["above_ma5"] = (df["close"] > df["ma5"]).astype(int)
    df["above_ma20"] = (df["close"] > df["ma20"]).astype(int)
    df["above_ma60"] = (df["close"] > df["ma60"]).astype(int)

    # 8. N-day momentum
    df["ret_5d"] = grouped["close"].transform(lambda x: x.pct_change(5)) * 100
    df["ret_10d"] = grouped["close"].transform(lambda x: x.pct_change(10)) * 100
    df["ret_20d"] = grouped["close"].transform(lambda x: x.pct_change(20)) * 100

    # 9. Volatility (20-day std of returns)
    df["volatility_20"] = grouped["pct_chg"].transform(lambda x: x.rolling(20).std())

    # 10. N-day high/low
    df["high_20d"] = grouped["high"].transform(lambda x: x.rolling(20).max().shift(1))
    df["low_20d"] = grouped["low"].transform(lambda x: x.rolling(20).min().shift(1))

    # 11. RSI(14)
    def compute_rsi(series, period=14):
        delta = series.diff()
        gain = delta.where(delta > 0, 0).rolling(period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(period).mean()
        rs = gain / (loss + 1e-10)
        return 100 - 100 / (1 + rs)

    df["rsi_14"] = grouped["close"].transform(lambda x: compute_rsi(x, 14))

    # 12. Future returns (labels for evaluation)
    df["fwd_ret_1d"] = grouped["pct_chg"].shift(-1)
    df["fwd_ret_3d"] = grouped["close"].transform(lambda x: x.shift(-3) / x - 1) * 100
    df["fwd_ret_5d"] = grouped["close"].transform(lambda x: x.shift(-5) / x - 1) * 100

    logger.info(f"Features computed. Shape: {df.shape}")
    return df


# =========================================================================
# STRATEGY 1: Auction Gap Strategy (竞价强度策略)
# =========================================================================
def strategy_auction_gap(df: pd.DataFrame) -> dict:
    """
    Logic: Stocks that gap up at open (strong auction) with above-average volume
    tend to continue upward during the day.

    Signal: gap_pct > 1% AND vol_ratio > 1.5 AND above_ma20 == 1
    Hold: 1-3 days
    """
    logger.info("=== Strategy 1: Auction Gap (竞价强度) ===")

    signals = df[
        (df["gap_pct"] > 1.0) &           # Gap up > 1%
        (df["vol_ratio"] > 1.5) &          # Volume 1.5x above 5-day avg
        (df["above_ma20"] == 1) &          # Price above MA20 (trend filter)
        (df["gap_pct"] < 5.0) &            # Not limit-up (avoid chase)
        (df["close"] > 3.0)                # Exclude penny stocks
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Auction Gap", "trades": 0}

    results = {
        "name": "Auction Gap (竞价强度)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }
    return results


# =========================================================================
# STRATEGY 2: Strong Auction + Intraday Confirm (强竞价+日内确认)
# =========================================================================
def strategy_auction_confirm(df: pd.DataFrame) -> dict:
    """
    Enhanced auction strategy: Gap up AND close near high (strong intraday).
    This confirms that the auction buyers are correct.

    Signal: gap > 0.5%, close_strength > 0.7, vol_ratio > 1.3
    """
    logger.info("=== Strategy 2: Auction + Confirm (竞价确认) ===")

    signals = df[
        (df["gap_pct"] > 0.5) &
        (df["gap_pct"] < 5.0) &
        (df["close_strength"] > 0.7) &     # Close near day high
        (df["vol_ratio"] > 1.3) &
        (df["above_ma20"] == 1) &
        (df["intraday_ret"] > 0) &          # Close > Open (positive candle)
        (df["close"] > 3.0)
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Auction + Confirm", "trades": 0}

    return {
        "name": "Auction + Confirm (竞价确认)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }


# =========================================================================
# STRATEGY 3: Momentum Breakout (动量突破)
# =========================================================================
def strategy_momentum_breakout(df: pd.DataFrame) -> dict:
    """
    Buy when price breaks above 20-day high with volume confirmation.

    Signal: close > high_20d AND vol_ratio > 1.5 AND ret_20d > 0
    """
    logger.info("=== Strategy 3: Momentum Breakout (动量突破) ===")

    signals = df[
        (df["close"] > df["high_20d"]) &    # Break 20-day high
        (df["vol_ratio"] > 1.5) &           # Volume surge
        (df["ret_20d"] > 5) &               # Already trending up
        (df["ret_20d"] < 40) &              # Not overextended
        (df["close"] > 5.0)                 # No penny stocks
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Momentum Breakout", "trades": 0}

    return {
        "name": "Momentum Breakout (动量突破)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }


# =========================================================================
# STRATEGY 4: Mean Reversion (均值回归/超跌反弹)
# =========================================================================
def strategy_mean_reversion(df: pd.DataFrame) -> dict:
    """
    Buy oversold stocks near support with volume drying up.

    Signal: RSI < 30 AND close near 20-day low AND vol_ratio < 0.7
    """
    logger.info("=== Strategy 4: Mean Reversion (超跌反弹) ===")

    df["near_low"] = (df["close"] - df["low_20d"]) / (df["high_20d"] - df["low_20d"] + 1e-10)

    signals = df[
        (df["rsi_14"] < 30) &              # Oversold
        (df["near_low"] < 0.2) &           # Near 20-day low
        (df["vol_ratio"] < 0.8) &          # Volume drying (selling exhaustion)
        (df["above_ma60"] == 1) &          # Still above long-term trend (not broken)
        (df["close"] > 3.0)
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        # Relax conditions
        signals = df[
            (df["rsi_14"] < 35) &
            (df["near_low"] < 0.25) &
            (df["ret_10d"] < -8) &          # Down >8% in 10 days
            (df["close"] > 3.0)
        ].copy()
        signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Mean Reversion", "trades": 0}

    return {
        "name": "Mean Reversion (超跌反弹)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }


# =========================================================================
# STRATEGY 5: Volume-Price Divergence (量价背离)
# =========================================================================
def strategy_vol_price_divergence(df: pd.DataFrame) -> dict:
    """
    Bearish: Price making new highs but volume declining (distribution).
    Use as a SELL/short signal.

    Signal: close > high_20d BUT vol_ratio < 0.6 (new high on low volume = fake breakout)
    """
    logger.info("=== Strategy 5: Volume-Price Divergence (量价背离做空) ===")

    signals = df[
        (df["close"] > df["high_20d"]) &   # New 20-day high
        (df["vol_ratio"] < 0.6) &          # But very low volume
        (df["ret_20d"] > 10) &             # Already up a lot
        (df["close"] > 5.0)
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Vol-Price Divergence", "trades": 0}

    # This is a SHORT signal, so negative future returns = good
    return {
        "name": "Vol-Price Divergence SHORT (量价背离)",
        "trades": len(signals),
        "avg_1d_ret": -signals["fwd_ret_1d"].mean(),  # Negate for short
        "avg_3d_ret": -signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": -signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] < 0).mean() * 100,  # Win = price drops
        "win_rate_3d": (signals["fwd_ret_3d"] < 0).mean() * 100,
        "median_1d_ret": -signals["fwd_ret_1d"].median(),
        "sharpe_1d": -signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }


# =========================================================================
# STRATEGY 6: Gap + Volume Burst (开盘放量跳空 - user's idea refined)
# =========================================================================
def strategy_gap_volume_burst(df: pd.DataFrame) -> dict:
    """
    User's idea: Morning auction strength.
    Approximation: Big gap up + volume explosion at open = strong capital inflow.

    Refinement:
    - Gap > 2% (strong auction demand)
    - Volume > 2x average (big money entering)
    - Price above MA5/MA10 (short-term uptrend)
    - Previous day was NOT limit-up (avoid continuation trap)
    """
    logger.info("=== Strategy 6: Gap + Volume Burst (放量跳空 - 用户策略) ===")

    df["prev_pct_chg"] = df.groupby("code")["pct_chg"].shift(1)

    signals = df[
        (df["gap_pct"] > 2.0) &            # Strong gap up
        (df["gap_pct"] < 7.0) &            # But not limit-up itself
        (df["vol_ratio"] > 2.0) &          # Volume burst (2x normal)
        (df["above_ma5"] == 1) &           # Above short-term MA
        (df["prev_pct_chg"] < 8) &         # Previous day NOT limit-up
        (df["close"] > 5.0) &
        (df["intraday_ret"] > -1)          # Didn't completely fade the gap
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Gap + Volume Burst", "trades": 0}

    return {
        "name": "Gap + Volume Burst (放量跳空)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "win_rate_5d": (signals["fwd_ret_5d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "median_3d_ret": signals["fwd_ret_3d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
        "max_loss_1d": signals["fwd_ret_1d"].min(),
        "max_gain_1d": signals["fwd_ret_1d"].max(),
    }


# =========================================================================
# STRATEGY 7: Trend + Pullback Buy (趋势回踩)
# =========================================================================
def strategy_trend_pullback(df: pd.DataFrame) -> dict:
    """
    In an uptrend (above MA60), buy on pullback to MA10/MA20 support.

    Signal: above_ma60 AND close touches MA10 from above AND RSI 40-55
    """
    logger.info("=== Strategy 7: Trend Pullback (趋势回踩) ===")

    signals = df[
        (df["above_ma60"] == 1) &          # Long-term uptrend
        (df["close"] <= df["ma10"] * 1.02) & # Near MA10
        (df["close"] >= df["ma10"] * 0.98) &
        (df["rsi_14"] > 38) &              # Not too oversold (healthy pullback)
        (df["rsi_14"] < 55) &              # Not overbought
        (df["ret_20d"] > 0) &              # 20d trend is up
        (df["close"] > 5.0)
    ].copy()

    signals = signals.dropna(subset=["fwd_ret_1d", "fwd_ret_3d", "fwd_ret_5d"])

    if signals.empty:
        return {"name": "Trend Pullback", "trades": 0}

    return {
        "name": "Trend Pullback (趋势回踩)",
        "trades": len(signals),
        "avg_1d_ret": signals["fwd_ret_1d"].mean(),
        "avg_3d_ret": signals["fwd_ret_3d"].mean(),
        "avg_5d_ret": signals["fwd_ret_5d"].mean(),
        "win_rate_1d": (signals["fwd_ret_1d"] > 0).mean() * 100,
        "win_rate_3d": (signals["fwd_ret_3d"] > 0).mean() * 100,
        "median_1d_ret": signals["fwd_ret_1d"].median(),
        "sharpe_1d": signals["fwd_ret_1d"].mean() / (signals["fwd_ret_1d"].std() + 1e-10) * np.sqrt(252),
    }


def main():
    logger.info("=" * 60)
    logger.info("  QUANTITATIVE STRATEGY RESEARCH")
    logger.info("  Data: A-Stock 2024-06 ~ 2026-06")
    logger.info("=" * 60)

    # Load data
    df = load_market_data(start_date="2024-06-01", end_date="2026-05-28")

    # Compute features
    df = compute_features(df)

    # Run all strategies
    strategies = [
        strategy_auction_gap,
        strategy_auction_confirm,
        strategy_momentum_breakout,
        strategy_mean_reversion,
        strategy_vol_price_divergence,
        strategy_gap_volume_burst,
        strategy_trend_pullback,
    ]

    results = []
    for strat_fn in strategies:
        try:
            result = strat_fn(df)
            results.append(result)
        except Exception as e:
            logger.error(f"Error in {strat_fn.__name__}: {e}")

    # Print results table
    print("\n")
    print("=" * 90)
    print(f"{'Strategy':<35} {'Trades':>7} {'1D Ret%':>8} {'3D Ret%':>8} {'5D Ret%':>8} {'WinR 3D':>8} {'Sharpe':>7}")
    print("-" * 90)
    for r in results:
        if r.get("trades", 0) == 0:
            print(f"{r['name']:<35} {'NO SIGNALS':>7}")
            continue
        print(f"{r['name']:<35} {r['trades']:>7} {r.get('avg_1d_ret',0):>8.3f} "
              f"{r.get('avg_3d_ret',0):>8.3f} {r.get('avg_5d_ret',0):>8.3f} "
              f"{r.get('win_rate_3d',0):>7.1f}% {r.get('sharpe_1d',0):>7.2f}")
    print("=" * 90)

    # Detailed analysis of best strategy
    print("\n\n=== DETAILED: Gap + Volume Burst (User's Strategy) ===")
    best = next((r for r in results if "放量跳空" in r.get("name", "")), None)
    if best and best["trades"] > 0:
        print(f"  Total Signals: {best['trades']}")
        print(f"  Average 1D Return: {best['avg_1d_ret']:.3f}%")
        print(f"  Average 3D Return: {best['avg_3d_ret']:.3f}%")
        print(f"  Average 5D Return: {best['avg_5d_ret']:.3f}%")
        print(f"  Median 1D Return:  {best['median_1d_ret']:.3f}%")
        print(f"  Median 3D Return:  {best['median_3d_ret']:.3f}%")
        print(f"  Win Rate (1D):     {best.get('win_rate_1d',0):.1f}%")
        print(f"  Win Rate (3D):     {best['win_rate_3d']:.1f}%")
        print(f"  Win Rate (5D):     {best.get('win_rate_5d',0):.1f}%")
        print(f"  Max Loss (1D):     {best.get('max_loss_1d',0):.2f}%")
        print(f"  Max Gain (1D):     {best.get('max_gain_1d',0):.2f}%")
        print(f"  Annualized Sharpe: {best['sharpe_1d']:.2f}")


if __name__ == "__main__":
    main()
