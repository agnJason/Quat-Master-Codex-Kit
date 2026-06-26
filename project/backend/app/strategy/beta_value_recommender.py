"""Beta Value after-close recommendation engine.

This module turns the old Agent Beta idea into a deterministic daily scanner:
MA20 support, controlled volatility, sector confirmation, and explicit
buy/sell planning. It produces recommendations only; it never places orders.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
import sqlite3

from app.core.config import DATA_DIR

RECOMMENDATION_PATH = DATA_DIR / "beta_value_recommendations.json"
CANDIDATES_PATH = DATA_DIR / "beta_value_latest_candidates.csv"
STATUS_PATH = DATA_DIR / "beta_value_recommendation_status.json"

_refresh_lock = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _status_template() -> dict[str, Any]:
    return {
        "running": False,
        "status": "not_run",
        "trigger": None,
        "started_at": None,
        "finished_at": None,
        "message": "Beta Value recommendations have not been generated yet.",
        "recommendation_generated_at": None,
        "candidate_count": 0,
    }


def get_beta_value_status() -> dict[str, Any]:
    status = _read_json(STATUS_PATH, _status_template())
    if RECOMMENDATION_PATH.exists():
        status["recommendation_generated_at"] = datetime.fromtimestamp(
            RECOMMENDATION_PATH.stat().st_mtime
        ).isoformat(timespec="seconds")
    return status


def get_beta_value_recommendations() -> dict[str, Any]:
    if RECOMMENDATION_PATH.exists():
        return _read_json(RECOMMENDATION_PATH, {})
    status = get_beta_value_status()
    return {
        "enabled": False,
        "status": status,
        "message": "Run Beta Value refresh first.",
        "recommendations": [],
        "sectors": [],
    }


def _latest_dates(conn: sqlite3.Connection, limit: int = 180) -> list[str]:
    df = pd.read_sql(
        """
        SELECT trade_date, COUNT(DISTINCT code) AS n
        FROM daily_bars
        GROUP BY trade_date
        HAVING COUNT(DISTINCT code) >= 3000
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        conn,
        params=[limit],
    )
    return [str(item) for item in df["trade_date"].tolist()][::-1]


def _load_frames(conn: sqlite3.Connection, dates: list[str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    if not dates:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    start_date = dates[0]
    bars = pd.read_sql(
        """
        SELECT code, trade_date, open, high, low, close, volume, amount, pct_chg, turnover, amplitude
        FROM daily_bars
        WHERE trade_date >= ?
        ORDER BY code, trade_date
        """,
        conn,
        params=[start_date],
    )
    bars["code"] = bars["code"].astype(str).str.zfill(6)

    stocks = pd.read_sql(
        """
        SELECT s.code, s.name, s.market, s.is_st, s.is_active,
               COALESCE(NULLIF(sc.major_category, ''), NULLIF(sc.sw_industry, ''), NULLIF(ss.sector, ''), '未分类') AS sector,
               COALESCE(NULLIF(sc.minor_category, ''), NULLIF(ss.concept, ''), '') AS subsector
        FROM stocks s
        LEFT JOIN stock_classification sc ON s.code = sc.code
        LEFT JOIN stock_sectors ss ON s.code = ss.code
        """,
        conn,
    )
    stocks["code"] = stocks["code"].astype(str).str.zfill(6)
    stocks = stocks.drop_duplicates("code", keep="first")

    valuation = pd.read_sql(
        """
        SELECT db.code, db.pe_ttm, db.pb, db.total_mv, db.circ_mv, db.turnover_rate
        FROM daily_basic db
        JOIN (
            SELECT code, MAX(trade_date) AS trade_date
            FROM daily_basic
            GROUP BY code
        ) latest
        ON db.code = latest.code AND db.trade_date = latest.trade_date
        """,
        conn,
    )
    if not valuation.empty:
        valuation["code"] = valuation["code"].astype(str).str.zfill(6)
    return bars, stocks, valuation


def _compute_features(bars: pd.DataFrame, stocks: pd.DataFrame, valuation: pd.DataFrame) -> pd.DataFrame:
    if bars.empty:
        return pd.DataFrame()
    df = bars.copy()
    for col in ["open", "high", "low", "close", "volume", "amount", "pct_chg", "turnover", "amplitude"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.sort_values(["code", "trade_date"]).reset_index(drop=True)
    grouped = df.groupby("code", group_keys=False)

    for window in [5, 10, 20, 60]:
        df[f"ma{window}"] = grouped["close"].transform(lambda x: x.rolling(window, min_periods=window).mean())
        df[f"vol_ma{window}"] = grouped["volume"].transform(lambda x: x.rolling(window, min_periods=window).mean())

    prev_close = grouped["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr14"] = tr.groupby(df["code"]).transform(lambda x: x.rolling(14, min_periods=10).mean())
    df["volatility20"] = grouped["pct_chg"].transform(lambda x: x.rolling(20, min_periods=15).std())
    df["high20"] = grouped["high"].transform(lambda x: x.rolling(20, min_periods=20).max())
    df["low20"] = grouped["low"].transform(lambda x: x.rolling(20, min_periods=20).min())
    df["ret5"] = grouped["close"].pct_change(5)
    df["ret10"] = grouped["close"].pct_change(10)
    df["ret20"] = grouped["close"].pct_change(20)
    df["ret60"] = grouped["close"].pct_change(60)
    df["ma20_slope5"] = df["ma20"] / grouped["ma20"].shift(5) - 1
    df["ma60_slope10"] = df["ma60"] / grouped["ma60"].shift(10) - 1
    df["vol_ratio"] = df["volume"] / df["vol_ma20"]
    df["ma20_dist_pct"] = (df["close"] / df["ma20"] - 1) * 100
    df["abs_ma20_dist_pct"] = df["ma20_dist_pct"].abs()
    df["close_strength20"] = (df["close"] - df["low20"]) / (df["high20"] - df["low20"])
    df["day_close_strength"] = (df["close"] - df["low"]) / (df["high"] - df["low"] + 1e-10)
    df["intraday_ret"] = df["close"] / df["open"] - 1
    df["atr_pct"] = df["atr14"] / df["close"]
    df["amount_proxy"] = df["amount"]
    zero_amount = df["amount_proxy"].fillna(0).abs() < 1e-9
    df.loc[zero_amount, "amount_proxy"] = df.loc[zero_amount, "close"] * df.loc[zero_amount, "volume"]
    amount_grouped = df.groupby("code", group_keys=False)
    df["liquidity_ma20"] = amount_grouped["amount_proxy"].transform(lambda x: x.rolling(20, min_periods=10).mean())

    df = df.merge(stocks, on="code", how="left")
    if not valuation.empty:
        df = df.merge(valuation, on="code", how="left")
    else:
        df["pe_ttm"] = np.nan
        df["pb"] = np.nan
        df["total_mv"] = np.nan
        df["circ_mv"] = np.nan
        df["turnover_rate"] = np.nan

    df["sector"] = df["sector"].fillna("未分类")
    df["name"] = df["name"].fillna(df["code"])
    df["is_st"] = df["is_st"].fillna(0)
    df["is_active"] = df["is_active"].fillna(1)
    return df


def _attach_sector_stats(features: pd.DataFrame) -> pd.DataFrame:
    if features.empty:
        return features
    base = features.copy()
    eligible = base[(base["sector"].notna()) & (base["sector"] != "未分类")]
    sector = (
        eligible.groupby(["trade_date", "sector"], as_index=False)
        .agg(
            sector_stock_count=("code", "nunique"),
            sector_avg_chg=("pct_chg", "mean"),
            sector_ret5=("ret5", "mean"),
            sector_ret20=("ret20", "mean"),
            sector_advance_ratio=("pct_chg", lambda x: float((x > 0).mean())),
            sector_active_count=("pct_chg", lambda x: int((x >= 3).sum())),
            sector_liquidity=("amount_proxy", "sum"),
        )
    )
    if sector.empty:
        base["sector_score"] = 0.0
        return base

    sector["sector_score"] = np.clip(
        sector["sector_avg_chg"].fillna(0).clip(lower=-3, upper=6) * 5
        + sector["sector_advance_ratio"].fillna(0) * 25
        + sector["sector_ret5"].fillna(0).clip(lower=-0.08, upper=0.18) * 140
        + sector["sector_ret20"].fillna(0).clip(lower=-0.15, upper=0.45) * 55
        + sector["sector_active_count"].fillna(0) / np.sqrt(sector["sector_stock_count"].clip(lower=1)) * 5,
        0,
        100,
    )
    return base.merge(sector, on=["trade_date", "sector"], how="left")


def _market_regime(features: pd.DataFrame, trade_date: str, conn: sqlite3.Connection) -> dict[str, Any]:
    day = features[features["trade_date"] == trade_date]
    if day.empty:
        return {"score": 0, "level": "unknown", "message": "No market data for regime check."}
    active_day = day[(day["close"] > 3) & (day["is_active"] == 1)]
    advance_ratio = float((active_day["pct_chg"] > 0).mean()) if not active_day.empty else 0.0
    avg_chg = float(active_day["pct_chg"].mean()) if not active_day.empty else 0.0

    index_score = 0.0
    index_details = []
    try:
        idx = pd.read_sql(
            """
            SELECT code, trade_date, close
            FROM index_daily
            WHERE code IN ('000001','399001','399006')
            ORDER BY code, trade_date
            """,
            conn,
        )
        for code, group in idx.groupby("code"):
            group = group[group["trade_date"] <= trade_date].tail(60).copy()
            if len(group) < 20:
                continue
            close = float(group.iloc[-1]["close"])
            ma20 = float(group["close"].tail(20).mean())
            ma60 = float(group["close"].tail(60).mean()) if len(group) >= 60 else ma20
            above20 = close >= ma20
            above60 = close >= ma60
            index_score += (7 if above20 else -4) + (5 if above60 else -3)
            index_details.append({"code": code, "close": round(close, 2), "ma20": round(ma20, 2), "ma60": round(ma60, 2)})
    except Exception:
        index_details = []

    score = 50 + (advance_ratio - 0.5) * 45 + np.clip(avg_chg, -3, 3) * 4 + index_score
    score = float(np.clip(score, 0, 100))
    if score >= 62:
        level = "risk_on"
        max_positions = 5
    elif score >= 48:
        level = "neutral"
        max_positions = 4
    else:
        level = "defensive"
        max_positions = 2
    if level == "risk_on" and advance_ratio < 0.30:
        level = "neutral"
        max_positions = 4
    return {
        "trade_date": trade_date,
        "score": round(score, 2),
        "level": level,
        "max_positions": max_positions,
        "advance_ratio": round(advance_ratio, 4),
        "avg_chg": round(avg_chg, 2),
        "index_details": index_details,
        "message": (
            "Index trend is supportive, but weak breadth downgrades exposure."
            if advance_ratio < 0.30 and score >= 62
            else "Market filter reduces candidate count when breadth or index trend is weak."
        ),
    }


def _rule_checks(row: pd.Series, market: dict[str, Any]) -> tuple[dict[str, bool], list[str]]:
    name = str(row.get("name", ""))
    rules = {
        "active_non_st": bool(row.get("is_active", 1) == 1 and row.get("is_st", 0) == 0 and "ST" not in name.upper()),
        "price_liquid": bool(row["close"] >= 8 and row["volume"] >= 200000 and row["amount_proxy"] >= 20_000_000),
        "near_ma20": bool(0 <= row["ma20_dist_pct"] <= 3.0),
        "trend_intact": bool(row["ma20_slope5"] >= -0.004 and row["close"] >= row["ma60"] * 0.98 and row["ma20"] >= row["ma60"] * 0.96),
        "not_overheated": bool(-3.0 <= row["pct_chg"] <= 3.5 and -0.12 <= row["ret20"] <= 0.32),
        "stable_volume": bool(0.45 <= row["vol_ratio"] <= 1.8),
        "low_volatility": bool(row["volatility20"] <= 5.8),
        "sector_confirmed": bool(row.get("sector_score", 0) >= 38 or row.get("sector_ret5", 0) > 0.015 or row.get("sector_advance_ratio", 0) >= 0.55),
        "valuation_reasonable": bool(
            pd.isna(row.get("pb"))
            or (
                row.get("pb") > 0
                and row.get("pb") <= 12
                and (pd.isna(row.get("pe_ttm")) or row.get("pe_ttm") <= 130 or row.get("pe_ttm") <= 0)
            )
        ),
    }
    if market.get("level") == "defensive":
        rules["defensive_quality"] = bool(row.get("sector_score", 0) >= 45 and row["volatility20"] <= 4.8)
    miss_reasons = [key for key, ok in rules.items() if not ok]
    return rules, miss_reasons


def _high_win_breakout_checks(row: pd.Series, market: dict[str, Any]) -> tuple[dict[str, bool], list[str]]:
    """Broad breakout overlay learned from the full filter sweep."""
    name = str(row.get("name", ""))
    rules = {
        "active_non_st": bool(row.get("is_active", 1) == 1 and row.get("is_st", 0) == 0 and "ST" not in name.upper()),
        "price_liquid": bool(
            row["close"] >= 5
            and row["volume"] >= 200000
            and row.get("liquidity_ma20", 0) >= 2_000_000
        ),
        "trend_stack": bool(row["ma20"] >= row["ma60"] and row["close"] >= row["ma20"] and row["close"] >= row["ma60"]),
        "breakout_quality": bool(row["close"] >= row["high20"] * 0.98 and row["day_close_strength"] >= 0.55),
        "strong_ma20_slope": bool(row["ma20_slope5"] >= 0.04),
        "momentum_window": bool(0.06 <= row["ret20"] <= 0.45 and 0.12 <= row["ret60"] <= 1.20),
        "not_exhausted_today": bool(-1.0 <= row["pct_chg"] <= 7.0),
        "controlled_atr": bool(0.012 <= row["atr_pct"] <= 0.065 and row["volatility20"] <= 7.8),
        "volume_not_blowoff": bool(0.55 <= row["vol_ratio"] <= 3.2),
        "sector_confirmed": bool(
            row.get("sector_score", 0) >= 30
            or row.get("sector_ret20", 0) >= 0.06
            or row.get("sector_advance_ratio", 0) >= 0.52
        ),
        "market_not_defensive": bool(market.get("level") != "defensive"),
    }
    miss_reasons = [key for key, ok in rules.items() if not ok]
    return rules, miss_reasons


def _high_confidence_breakout_checks(row: pd.Series, market: dict[str, Any]) -> tuple[dict[str, bool], list[str]]:
    """Recent-window stricter breakout filter used for actual strict recommendations."""
    name = str(row.get("name", ""))
    rules = {
        "active_non_st": bool(row.get("is_active", 1) == 1 and row.get("is_st", 0) == 0 and "ST" not in name.upper()),
        "price_liquid": bool(row["close"] >= 5 and row["volume"] >= 200000 and row.get("liquidity_ma20", 0) >= 2_000_000),
        "trend_stack": bool(row["ma20"] >= row["ma60"] and row["close"] >= row["ma60"] and row["close"] >= row["high20"] * 0.98),
        "strong_ma20_slope": bool(row["ma20_slope5"] >= 0.07),
        "strong_momentum_window": bool(0.06 <= row["ret20"] <= 0.65 and 0.25 <= row["ret60"] <= 1.00),
        "strong_close": bool(row["day_close_strength"] >= 0.55),
        "controlled_atr": bool(0.012 <= row["atr_pct"] <= 0.065),
        "not_exhausted_today": bool(-1.0 <= row["pct_chg"] <= 9.5),
        "volume_not_blowoff": bool(0.55 <= row["vol_ratio"] <= 3.2),
        "hot_sector_confirmed": bool(row.get("sector_score", 0) >= 70),
        "market_not_defensive": bool(market.get("level") != "defensive"),
    }
    miss_reasons = [key for key, ok in rules.items() if not ok]
    return rules, miss_reasons


def _high_win_breakout_mask(df: pd.DataFrame) -> pd.Series:
    """Vectorized high-confidence filter used for historical validation."""
    name = df["name"].fillna("").astype(str).str.upper() if "name" in df.columns else pd.Series("", index=df.index)
    return (
        (df["is_active"].fillna(1) == 1)
        & (df["is_st"].fillna(0) == 0)
        & (~name.str.contains("ST", regex=False))
        & (df["close"] >= 5)
        & (df["volume"] >= 200000)
        & (df["liquidity_ma20"] >= 2_000_000)
        & (df["ma20"] >= df["ma60"])
        & (df["close"] >= df["ma60"])
        & (df["close"] >= df["high20"] * 0.98)
        & (df["day_close_strength"] >= 0.55)
        & (df["ma20_slope5"] >= 0.07)
        & (df["ret20"].between(0.06, 0.65))
        & (df["ret60"].between(0.25, 1.00))
        & (df["pct_chg"].between(-1.0, 9.5))
        & (df["atr_pct"].between(0.012, 0.065))
        & (df["vol_ratio"].between(0.55, 3.2))
        & (df["sector_score"].fillna(0) >= 70)
    )


def _score_row(row: pd.Series) -> float:
    support_score = np.clip((3.0 - row["abs_ma20_dist_pct"]) / 3.0 * 26, 0, 26)
    trend_score = np.clip(row["ma20_slope5"] * 900 + row["ret20"] * 45 + 8, 0, 18)
    volume_score = np.clip(15 - abs(row["vol_ratio"] - 1.0) * 10, 0, 15)
    risk_score = np.clip(16 - row["volatility20"] * 2.0, 0, 16)
    sector_score = np.clip(row.get("sector_score", 0) / 100 * 18, 0, 18)
    valuation_score = 7
    pb = row.get("pb")
    pe = row.get("pe_ttm")
    if pd.notna(pb) and pb > 0:
        valuation_score += np.clip((8 - pb) / 8 * 4, -2, 4)
    if pd.notna(pe) and pe > 0:
        valuation_score += np.clip((80 - pe) / 80 * 3, -2, 3)
    return float(np.clip(support_score + trend_score + volume_score + risk_score + sector_score + valuation_score, 0, 100))


def _score_breakout_row(row: pd.Series) -> float:
    base = _score_row(row) * 0.30
    momentum_score = np.clip(row["ret20"] * 80 + row["ret60"] * 20, 0, 32)
    slope_score = np.clip(row["ma20_slope5"] * 250, 0, 18)
    close_quality = np.clip(row["close_strength20"] * 12 + row["day_close_strength"] * 6, 0, 18)
    sector_score = np.clip(row.get("sector_score", 0) / 100 * 16, 0, 16)
    risk_penalty = np.clip((row["atr_pct"] - 0.045) * 160, 0, 8)
    return float(np.clip(base + momentum_score + slope_score + close_quality + sector_score + 18 - risk_penalty, 0, 100))


def _format_recommendation(row: pd.Series, rank: int, mode: str, miss_reasons: list[str]) -> dict[str, Any]:
    close = float(row["close"])
    ma20 = float(row["ma20"])
    ma10 = float(row["ma10"]) if pd.notna(row.get("ma10")) and row.get("ma10") > 0 else ma20
    atr = float(row["atr14"]) if pd.notna(row["atr14"]) and row["atr14"] > 0 else close * 0.035
    setup = str(row.get("setup", "beta_support"))
    is_breakout = setup in {"high_confidence_breakout", "broad_breakout_watch", "high_win_near_miss", "high_confidence_near_miss"}

    if is_breakout:
        entry_low = max(ma10 * 0.995, close - atr * 0.55)
        entry_high = min(close * 1.018, close + atr * 0.28)
        if entry_low > entry_high:
            entry_low = close - atr * 0.35
            entry_high = close * 1.012
        stop_candidates = [entry_low * 0.93, ma10 * 0.965, close - atr * 1.25]
        valid_stops = [price for price in stop_candidates if price < entry_low]
        stop_price = max(valid_stops) if valid_stops else entry_low * 0.93
        target_price = max(close + atr * 1.85, entry_high * 1.085)
        stretch_target = max(close + atr * 3.0, entry_high * 1.16)
    else:
        entry_low = max(ma20 * 0.995, close - atr * 0.35)
        entry_high = min(close * 1.015, ma20 * 1.028)
        if entry_low > entry_high:
            entry_low, entry_high = min(entry_low, entry_high), max(entry_low, entry_high)
        stop_price = min(entry_low * 0.955, ma20 * 0.972, close - atr * 1.15)
        target_price = max(close + atr * 2.0, entry_high * 1.075)
        stretch_target = max(close + atr * 3.2, entry_high * 1.13)

    risk_pct = (entry_high / stop_price - 1) * 100 if stop_price > 0 else None
    reward_pct = (target_price / entry_high - 1) * 100 if entry_high > 0 else None
    rr = reward_pct / risk_pct if risk_pct and risk_pct > 0 else None

    if is_breakout:
        reasons = [
            f"通过高置信突破过滤：20日收益 {row['ret20'] * 100:+.2f}%，60日收益 {row['ret60'] * 100:+.2f}%",
            f"MA20 5日斜率 {row['ma20_slope5'] * 100:+.2f}%，趋势强度优于老 Beta 贴线筛选",
            f"收盘接近20日高点，当日收盘强度 {row['day_close_strength'] * 100:.1f}%，ATR仍受控",
            f"只在 {entry_low:.2f}-{entry_high:.2f} 回踩买区内布局，超过买区不追",
        ]
    else:
        reasons = [
            f"距离MA20 {row['ma20_dist_pct']:+.2f}%，贴近支撑且仍站上均线",
            f"20日量比 {row['vol_ratio']:.2f}，未明显过热",
            f"20日波动 {row['volatility20']:.2f}，适合低吸而不是追涨",
        ]
    sector = str(row.get("sector", "未分类"))
    if sector != "未分类":
        reasons.append(f"{sector} 板块确认分 {row.get('sector_score', 0):.1f}")
    if pd.notna(row.get("pb")) or pd.notna(row.get("pe_ttm")):
        reasons.append(f"估值参考 PE {row.get('pe_ttm') if pd.notna(row.get('pe_ttm')) else 'N/A'} / PB {row.get('pb') if pd.notna(row.get('pb')) else 'N/A'}")

    return {
        "rank": rank,
        "trade_date": str(row["trade_date"]),
        "code": str(row["code"]).zfill(6),
        "name": str(row["name"]),
        "sector": sector,
        "subsector": str(row.get("subsector", "") or ""),
        "mode": mode,
        "setup": setup,
        "score": round(float(row["score"]), 2),
        "close": round(close, 2),
        "ma20": round(ma20, 2),
        "ma10": round(ma10, 2),
        "ma20_dist_pct": round(float(row["ma20_dist_pct"]), 2),
        "ret5": round(float(row["ret5"]) * 100, 2) if pd.notna(row.get("ret5")) else None,
        "ret20": round(float(row["ret20"]) * 100, 2) if pd.notna(row.get("ret20")) else None,
        "ret60": round(float(row["ret60"]) * 100, 2) if pd.notna(row.get("ret60")) else None,
        "ma20_slope5": round(float(row["ma20_slope5"]) * 100, 2) if pd.notna(row.get("ma20_slope5")) else None,
        "close_strength20": round(float(row["close_strength20"]) * 100, 2) if pd.notna(row.get("close_strength20")) else None,
        "day_close_strength": round(float(row["day_close_strength"]) * 100, 2) if pd.notna(row.get("day_close_strength")) else None,
        "vol_ratio": round(float(row["vol_ratio"]), 2),
        "volatility20": round(float(row["volatility20"]), 2),
        "buy_low": round(entry_low, 2),
        "buy_high": round(entry_high, 2),
        "stop_price": round(stop_price, 2),
        "target_price": round(target_price, 2),
        "stretch_target": round(stretch_target, 2),
        "risk_reward": round(float(rr), 2) if rr is not None else None,
        "action": "buy_pullback" if mode == "strict" and is_breakout else "watch_only",
        "position_size": "8%-12%" if mode == "strict" and is_breakout else "观察，不主动建仓",
        "sell_plan": (
            f"跌破 {stop_price:.2f} 卖出；到 {target_price:.2f} 先减 1/3，"
            f"若突破 {stretch_target:.2f} 后改用MA10/4%回撤移动止盈。"
            if is_breakout
            else (
                f"跌破 {stop_price:.2f} 或有效跌破MA20卖出；到 {target_price:.2f} 可减仓，"
                f"若突破 {stretch_target:.2f} 后改用MA10/4%回撤移动止盈。"
            )
        ),
        "reasons": reasons,
        "miss_reasons": miss_reasons,
    }


def _select_candidates(features: pd.DataFrame, trade_date: str, market: dict[str, Any], limit: int = 8) -> tuple[pd.DataFrame, pd.DataFrame]:
    day = features[features["trade_date"] == trade_date].copy()
    if day.empty:
        return pd.DataFrame(), pd.DataFrame()
    required = [
        "ma10",
        "ma20",
        "ma60",
        "atr14",
        "vol_ma20",
        "ret20",
        "ret60",
        "ma20_slope5",
        "vol_ratio",
        "volatility20",
        "high20",
        "close_strength20",
        "day_close_strength",
        "atr_pct",
        "liquidity_ma20",
    ]
    day = day.dropna(subset=required)
    day = day[(day["close"] > 0) & (day["volume"] > 0)].copy()
    if day.empty:
        return pd.DataFrame(), pd.DataFrame()

    rows = []
    for _, row in day.iterrows():
        beta_rules, beta_misses = _rule_checks(row, market)
        breakout_rules, breakout_misses = _high_win_breakout_checks(row, market)
        high_conf_rules, high_conf_misses = _high_confidence_breakout_checks(row, market)
        beta_score = _score_row(row)
        breakout_score = _score_breakout_row(row)
        if not high_conf_misses:
            setup = "high_confidence_breakout"
            score = min(100.0, breakout_score + 8)
            misses = high_conf_misses
            miss_count = 0
        elif not breakout_misses:
            setup = "broad_breakout_watch"
            score = breakout_score
            misses = ["high_confidence_filter"]
            miss_count = 1
        elif not beta_misses:
            setup = "beta_support"
            score = beta_score
            misses = beta_misses
            miss_count = 0
        elif len(high_conf_misses) <= len(breakout_misses) and len(high_conf_misses) <= len(beta_misses):
            setup = "high_confidence_near_miss"
            score = min(100.0, breakout_score + 4)
            misses = high_conf_misses
            miss_count = len(high_conf_misses)
        elif len(breakout_misses) <= len(beta_misses):
            setup = "high_win_near_miss"
            score = breakout_score
            misses = breakout_misses
            miss_count = len(breakout_misses)
        else:
            setup = "beta_near_miss"
            score = beta_score
            misses = beta_misses
            miss_count = len(beta_misses)
        rows.append(
            {
                **row.to_dict(),
                "setup": setup,
                "score": score,
                "beta_score": beta_score,
                "breakout_score": breakout_score,
                "high_confidence_miss_count": len(high_conf_misses),
                "beta_miss_count": len(beta_misses),
                "breakout_miss_count": len(breakout_misses),
                "miss_count": miss_count,
                "miss_reasons": ",".join(misses),
                "beta_rule_passed": int(not beta_misses),
                "breakout_rule_passed": int(not breakout_misses),
                "high_confidence_rule_passed": int(not high_conf_misses),
            }
        )
    scored = pd.DataFrame(rows)
    if scored.empty:
        return pd.DataFrame(), pd.DataFrame()

    strict = scored[(scored["setup"] == "high_confidence_breakout") & (scored["score"] >= 70)].copy()
    strict = strict.sort_values(["score", "sector_score", "liquidity_ma20"], ascending=False).head(limit)

    watch = scored[
        (scored["setup"] != "high_confidence_breakout")
        & (
            ((scored["setup"] == "broad_breakout_watch") & (scored["score"] >= 62))
            | ((scored["setup"] == "beta_support") & (scored["score"] >= 58))
            | ((scored["high_confidence_miss_count"] <= 2) & (scored["breakout_score"] >= 62))
            | ((scored["breakout_miss_count"] <= 2) & (scored["breakout_score"] >= 58))
            | ((scored["beta_miss_count"] <= 2) & (scored["beta_score"] >= 52))
        )
    ].copy()
    if not strict.empty:
        watch = watch[~watch["code"].isin(strict["code"])]
    watch = watch.sort_values(
        ["breakout_miss_count", "miss_count", "score", "sector_score"],
        ascending=[True, True, False, False],
    ).head(max(limit, 12))
    return strict, watch


def _sector_recommendations(features: pd.DataFrame, trade_date: str, recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    day = features[features["trade_date"] == trade_date].copy()
    if day.empty:
        return []
    sectors = (
        day[(day["sector"].notna()) & (day["sector"] != "未分类")]
        .drop_duplicates(["sector"])
        .sort_values("sector_score", ascending=False)
        .head(8)
    )
    candidate_counts: dict[str, int] = {}
    for rec in recs:
        candidate_counts[rec["sector"]] = candidate_counts.get(rec["sector"], 0) + 1
    output = []
    for _, row in sectors.iterrows():
        output.append(
            {
                "sector": str(row["sector"]),
                "score": round(float(row.get("sector_score", 0)), 2),
                "avg_chg": round(float(row.get("sector_avg_chg", 0)), 2),
                "ret5": round(float(row.get("sector_ret5", 0)) * 100, 2) if pd.notna(row.get("sector_ret5")) else None,
                "ret20": round(float(row.get("sector_ret20", 0)) * 100, 2) if pd.notna(row.get("sector_ret20")) else None,
                "advance_ratio": round(float(row.get("sector_advance_ratio", 0)) * 100, 2),
                "candidate_count": candidate_counts.get(str(row["sector"]), 0),
                "view": "优先关注" if candidate_counts.get(str(row["sector"]), 0) else "只作板块温度参考",
            }
        )
    return output


def _estimate_high_win_breakout_validation(
    features: pd.DataFrame,
    trade_date: str,
    hold_days: int = 20,
    sample_dates: int = 180,
) -> dict[str, Any]:
    required = [
        "open",
        "close",
        "ma20",
        "ma60",
        "high20",
        "ret20",
        "ret60",
        "ma20_slope5",
        "close_strength20",
        "day_close_strength",
        "atr_pct",
        "volatility20",
        "vol_ratio",
        "amount_proxy",
        "liquidity_ma20",
    ]
    if features.empty or any(col not in features.columns for col in required):
        return {"trade_count": 0, "win_rate": None, "message": "Not enough data to validate the breakout filter."}

    dates = sorted(features["trade_date"].dropna().astype(str).unique().tolist())
    if trade_date not in dates:
        return {"trade_count": 0, "win_rate": None, "message": "Trade date is not in the feature window."}

    end_idx = dates.index(trade_date)
    start_idx = max(0, end_idx - sample_dates)
    valid_dates = set(dates[start_idx : max(start_idx, end_idx - hold_days - 1)])
    if not valid_dates:
        return {"trade_count": 0, "win_rate": None, "message": "Not enough forward data to estimate 20-session returns."}

    work = features.sort_values(["code", "trade_date"]).copy()
    grouped = work.groupby("code", group_keys=False)
    work["entry_open"] = grouped["open"].shift(-1)
    work["exit_open"] = grouped["open"].shift(-(hold_days + 1))
    mask = _high_win_breakout_mask(work) & work["trade_date"].astype(str).isin(valid_dates)
    signals = work[mask & work["entry_open"].notna() & work["exit_open"].notna()].copy()
    if signals.empty:
        return {"trade_count": 0, "win_rate": None, "message": "No historical breakout signals in the validation window."}

    signals["ret"] = signals["exit_open"] / signals["entry_open"] - 1 - 0.0028
    returns = signals["ret"].replace([np.inf, -np.inf], np.nan).dropna().to_numpy(dtype=float)
    if len(returns) == 0:
        return {"trade_count": 0, "win_rate": None, "message": "Historical signals had no valid forward prices."}

    date_counts = signals.groupby("trade_date")["code"].nunique()
    return {
        "filter": "high_confidence_breakout_recent_slope0.07_sector70",
        "sample_start": min(valid_dates),
        "sample_end": max(valid_dates),
        "hold_days": hold_days,
        "trade_count": int(len(returns)),
        "signal_days": int(date_counts.shape[0]),
        "avg_signals_per_day": round(float(date_counts.mean()), 2),
        "win_rate": round(float((returns > 0).mean()) * 100, 2),
        "avg_return": round(float(returns.mean()) * 100, 2),
        "median_return": round(float(np.median(returns)) * 100, 2),
        "q10_return": round(float(np.quantile(returns, 0.10)) * 100, 2),
        "q90_return": round(float(np.quantile(returns, 0.90)) * 100, 2),
        "message": "Recent-window strict breakout validation using next-open entry and next-open exit after 20 sessions, including estimated costs.",
    }


def _estimate_validation(features: pd.DataFrame, trade_date: str, market: dict[str, Any], hold_days: int = 5, sample_dates: int = 70) -> dict[str, Any]:
    dates = sorted(features["trade_date"].dropna().astype(str).unique().tolist())
    if trade_date not in dates:
        return {"trade_count": 0, "win_rate": None, "message": "Not enough data to estimate win rate."}
    end_idx = dates.index(trade_date)
    start_idx = max(0, end_idx - sample_dates)
    test_dates = dates[start_idx : max(start_idx, end_idx - hold_days - 1)]
    if not test_dates:
        return {"trade_count": 0, "win_rate": None, "message": "Not enough forward data to estimate win rate."}

    trades = []
    date_to_idx = {d: i for i, d in enumerate(dates)}
    for d in test_dates:
        local_market = {"level": market.get("level", "neutral")}
        strict, _ = _select_candidates(features, d, local_market, limit=5)
        if strict.empty:
            continue
        current_idx = date_to_idx[d]
        if current_idx + hold_days + 1 >= len(dates):
            continue
        entry_date = dates[current_idx + 1]
        exit_window_dates = dates[current_idx + 1 : current_idx + hold_days + 1]
        for _, sig in strict.head(5).iterrows():
            future = features[(features["code"] == sig["code"]) & (features["trade_date"].isin(exit_window_dates))].sort_values("trade_date")
            if future.empty:
                continue
            entry_row = future[future["trade_date"] == entry_date]
            if entry_row.empty:
                continue
            entry = float(entry_row.iloc[0]["open"] or entry_row.iloc[0]["close"])
            if entry <= 0:
                continue
            stop = min(float(sig["close"]) * 0.94, float(sig["ma20"]) * 0.972)
            target = max(float(sig["close"]) + float(sig["atr14"]) * 2.0, entry * 1.075)
            exit_price = float(future.iloc[-1]["close"])
            exit_reason = "time"
            for _, row in future.iterrows():
                close = float(row["close"])
                if close <= stop:
                    exit_price = close
                    exit_reason = "stop"
                    break
                if close >= target:
                    exit_price = close
                    exit_reason = "target"
                    break
            ret = exit_price / entry - 1 - 0.002
            trades.append({"date": d, "code": sig["code"], "ret": ret, "exit_reason": exit_reason})

    if not trades:
        return {"trade_count": 0, "win_rate": None, "message": "No historical strict candidates in the validation window."}

    returns = np.array([item["ret"] for item in trades], dtype=float)
    return {
        "sample_start": test_dates[0],
        "sample_end": test_dates[-1],
        "hold_days": hold_days,
        "trade_count": int(len(trades)),
        "win_rate": round(float((returns > 0).mean()) * 100, 2),
        "avg_return": round(float(returns.mean()) * 100, 2),
        "median_return": round(float(np.median(returns)) * 100, 2),
        "target_hit_rate": round(float(np.mean([item["exit_reason"] == "target" for item in trades])) * 100, 2),
        "stop_hit_rate": round(float(np.mean([item["exit_reason"] == "stop" for item in trades])) * 100, 2),
        "message": "Recent rolling estimate using next-open entry and 5-session close/stop/target exit. It is a filter quality check, not a guarantee.",
    }


def refresh_beta_value_recommendations(trigger: str = "manual") -> dict[str, Any]:
    if not _refresh_lock.acquire(blocking=False):
        status = get_beta_value_status()
        status.update({"accepted": False, "running": True, "message": "Beta Value refresh already running."})
        return status

    started_at = _now()
    status = _status_template()
    status.update({"running": True, "status": "running", "trigger": trigger, "started_at": started_at, "message": "Generating Beta Value recommendations."})
    _write_json(STATUS_PATH, status)

    try:
        conn = sqlite3.connect(DATA_DIR / "quat_master.db")
        dates = _latest_dates(conn, 260)
        if not dates:
            raise RuntimeError("No high-coverage daily bars available.")
        trade_date = dates[-1]
        bars, stocks, valuation = _load_frames(conn, dates)
        features = _attach_sector_stats(_compute_features(bars, stocks, valuation))
        market = _market_regime(features, trade_date, conn)
        strict, watch = _select_candidates(features, trade_date, market, limit=12)

        max_positions = int(market.get("max_positions", 4))
        recs: list[dict[str, Any]] = []
        for idx, (_, row) in enumerate(strict.head(max_positions).iterrows(), start=1):
            recs.append(_format_recommendation(row, idx, "strict", []))
        if len(recs) < max_positions:
            for _, row in watch.head(max_positions - len(recs)).iterrows():
                misses = [item for item in str(row.get("miss_reasons", "")).split(",") if item]
                recs.append(_format_recommendation(row, len(recs) + 1, "watchlist", misses))

        sectors = _sector_recommendations(features, trade_date, recs)
        validation = {
            "primary_filter": _estimate_high_win_breakout_validation(features, trade_date),
            "tactical_plan": _estimate_validation(features, trade_date, market),
        }
        payload = {
            "enabled": True,
            "strategy_id": "beta_value_after_close",
            "strategy_name": "Beta Value 收盘布局",
            "generated_at": _now(),
            "trade_date": trade_date,
            "data_window_start": dates[0],
            "source": "local_daily_bars_daily_basic_stock_classification",
            "market": market,
            "validation": validation,
            "recommendations": recs,
            "sectors": sectors,
            "rules": {
                "entry": [
                    "strict 推荐必须先通过 high_confidence_breakout：MA20 5日斜率至少 7%，60日收益 25%-100%，强板块确认分不低于 70。",
                    "宽突破和老 Beta 的 MA20 支撑逻辑只作为买入区间纪律和观察池，不再单独升级为强推荐。",
                    "市场宽度弱时即使指数趋势好，也会降低最大持仓数。",
                    "优先选择板块确认分高、流动性足、非 ST 且没有明显当日衰竭的标的。",
                ],
                "execution": [
                    "收盘后生成，次日只在买入区间内低吸，不追高。",
                    "strict 单票建议 8%-12% 仓位；watchlist 只观察，不主动建仓。",
                    "第一目标先减 1/3，强势突破延展目标后改用 MA10 或 4% 回撤移动止盈，避免过早卖飞。",
                    "跌破止损价执行退出；当天新买仍遵守 T+1。",
                ],
            },
            "manual_commands": ["PYTHONPATH=backend backend/venv/bin/python -m scripts.generate_beta_value_recommendations"],
        }
        _write_json(RECOMMENDATION_PATH, payload)
        if recs:
            pd.DataFrame(recs).to_csv(CANDIDATES_PATH, index=False)
        else:
            pd.DataFrame(columns=["rank", "trade_date", "code", "name", "sector", "score"]).to_csv(CANDIDATES_PATH, index=False)
        conn.close()

        status.update(
            {
                "running": False,
                "status": "success",
                "finished_at": _now(),
                "message": f"Generated {len(recs)} Beta Value recommendations for {trade_date}.",
                "recommendation_generated_at": payload["generated_at"],
                "candidate_count": len(recs),
                "accepted": True,
            }
        )
        _write_json(STATUS_PATH, status)
        return status
    except Exception as exc:
        status.update(
            {
                "running": False,
                "status": "error",
                "finished_at": _now(),
                "message": str(exc),
                "accepted": True,
            }
        )
        _write_json(STATUS_PATH, status)
        return status
    finally:
        _refresh_lock.release()


def start_beta_value_refresh_background(trigger: str = "manual") -> dict[str, Any]:
    if _refresh_lock.locked():
        status = get_beta_value_status()
        status.update({"accepted": False, "running": True, "message": "Beta Value refresh already running."})
        return status

    def _run() -> None:
        refresh_beta_value_recommendations(trigger=trigger)

    threading.Thread(target=_run, daemon=True).start()
    status = get_beta_value_status()
    status.update({"accepted": True, "running": True, "status": "running", "trigger": trigger, "message": "Beta Value refresh started."})
    _write_json(STATUS_PATH, status)
    return status
