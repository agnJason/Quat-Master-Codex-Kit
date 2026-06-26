"""ChiNext-beater intraday preview.

This module creates a 14:30-style preview from Tencent realtime quotes. It is
research-only: it saves preview candidates and status files, and it never sends
live or paper-trading orders.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from loguru import logger

from app.core.config import DATA_DIR
from scripts.simulate_chinext_beater import (
    CONFIGS,
    candidate_pool,
    compute_breadth,
    compute_features,
    compute_index_features,
    market_state,
)


STATUS_PATH = DATA_DIR / "chinext_intraday_preview_status.json"
CANDIDATES_PATH = DATA_DIR / "chinext_intraday_preview_candidates.csv"
DB_PATH = DATA_DIR / "quat_master.db"
SELECTED_CONFIG = "growth_breakout_5_high_win"
MAX_PREVIEW_UNIVERSE = 1200
CANDIDATE_COLUMNS = [
    "preview_date",
    "quote_time",
    "code",
    "name",
    "close",
    "pct_chg",
    "ret20",
    "ret60",
    "ma20_slope_5",
    "close_strength",
    "atr_pct",
    "score",
    "source",
    "note",
]

_preview_lock = threading.Lock()
_running = False


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _file_mtime(path: Path) -> str | None:
    if not path.exists():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def _default_status() -> dict[str, Any]:
    return {
        "running": False,
        "status": "idle",
        "trigger": None,
        "started_at": None,
        "finished_at": None,
        "message": "No ChiNext intraday preview has run in this process.",
        "preview_generated_at": _file_mtime(CANDIDATES_PATH),
        "preview_date": None,
        "source": "tencent_realtime",
        "config": SELECTED_CONFIG,
        "universe_count": 0,
        "quote_count": 0,
        "candidate_count": 0,
        "market_ok": None,
        "advance_ratio": None,
        "exposure_mult": None,
        "data_quality": "not_run",
        "stderr_tail": "",
    }


def _write_status(status: dict[str, Any]) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


def get_intraday_preview_status() -> dict[str, Any]:
    if STATUS_PATH.exists():
        try:
            status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception:
            status = _default_status()
    else:
        status = _default_status()

    status["running"] = bool(_running)
    status["preview_generated_at"] = _file_mtime(CANDIDATES_PATH)
    return status


def get_intraday_preview_candidates(limit: int = 12) -> list[dict[str, Any]]:
    if not CANDIDATES_PATH.exists():
        return []

    try:
        df = pd.read_csv(CANDIDATES_PATH)
    except pd.errors.EmptyDataError:
        return []
    if df.empty:
        return []

    candidates = []
    for _, row in df.head(limit).iterrows():
        candidates.append(
            {
                "preview_date": str(row.get("preview_date", "")),
                "quote_time": str(row.get("quote_time", "")),
                "code": str(row.get("code", "")),
                "name": str(row.get("name", "")),
                "price": round(float(row.get("close", 0)), 2),
                "pct_chg": _safe_number(row.get("pct_chg")),
                "ret20": _safe_number(row.get("ret20")),
                "ret60": _safe_number(row.get("ret60")),
                "close_strength": _safe_number(row.get("close_strength")),
                "score": round(float(row.get("score", 0)), 2),
                "note": str(row.get("note", "")),
            }
        )
    return candidates


def get_intraday_preview(limit: int = 12) -> dict[str, Any]:
    return {
        "status": get_intraday_preview_status(),
        "candidates": get_intraday_preview_candidates(limit=limit),
        "candidates_path": str(CANDIDATES_PATH),
        "description": "14:30 intraday preview based on Tencent realtime quotes; final confirmation still happens after full daily bars are available.",
    }


def _safe_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        out = float(value)
        return out if pd.notna(out) else None
    except (TypeError, ValueError):
        return None


def _safe_number(value: Any) -> float | None:
    parsed = _safe_float(value)
    return round(parsed, 4) if parsed is not None else None


def _tencent_symbol(code: str) -> str:
    return f"sh{code}" if code.startswith(("6", "9")) else f"sz{code}"


def _selected_config():
    for cfg in CONFIGS:
        if cfg.name == SELECTED_CONFIG:
            return cfg
    raise RuntimeError(f"Missing strategy config: {SELECTED_CONFIG}")


def _load_recent_history(lookback_days: int = 180) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    conn = sqlite3.connect(DB_PATH)
    latest = pd.read_sql(
        """
        SELECT trade_date, COUNT(DISTINCT code) AS n
        FROM daily_bars
        GROUP BY trade_date
        HAVING n >= 4500
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        conn,
    )
    if latest.empty:
        conn.close()
        raise RuntimeError("No high-coverage daily_bars date found.")

    latest_date = str(latest.iloc[0]["trade_date"])
    start = pd.read_sql(
        """
        SELECT MIN(trade_date) AS d
        FROM (
            SELECT DISTINCT trade_date
            FROM daily_bars
            WHERE trade_date <= ?
            ORDER BY trade_date DESC
            LIMIT ?
        )
        """,
        conn,
        params=[latest_date, lookback_days],
    ).iloc[0]["d"]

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
        params=[start, latest_date],
    )
    index_daily = pd.read_sql(
        """
        SELECT code, trade_date, open, close
        FROM index_daily
        WHERE trade_date BETWEEN ? AND ?
        ORDER BY code, trade_date
        """,
        conn,
        params=[start, latest_date],
    )
    conn.close()

    bars["trade_date"] = bars["trade_date"].astype(str)
    index_daily["trade_date"] = index_daily["trade_date"].astype(str)
    return bars, index_daily, latest_date


def _prefilter_universe(day: pd.DataFrame, max_universe: int) -> pd.DataFrame:
    cfg = _selected_config()
    clean = day[
        (day["is_st"] == 0)
        & (~day["name"].fillna("").str.contains("ST", case=False, regex=False))
        & (day["close"] >= cfg.min_price * 0.9)
        & (day["liquidity_ma20"] >= cfg.min_liquidity)
        & (day["ma20"] >= day["ma60"] * cfg.ma20_ma60_mult)
        & (day["close"] >= day["ma60"] * max(cfg.close_ma60_mult * 0.95, 0.90))
        & (day["ma20_slope_5"] >= cfg.ma20_slope_min - 0.03)
        & (day["ret20"].between(cfg.ret20_min - 0.10, cfg.ret20_max + 0.10))
        & (day["ret60"].between(cfg.ret60_min - 0.15, cfg.ret60_max + 0.20))
        & (day["atr_pct"].between(max(cfg.atr_min * 0.5, 0.005), cfg.atr_max * 1.5))
        & (day["close_strength"] >= max(cfg.min_close_strength - 0.20, 0.0))
    ].copy()

    if cfg.breakout:
        clean = clean[clean["close"] >= clean["high20"] * 0.90].copy()
    if clean.empty:
        return clean

    clean["preview_score"] = (
        clean["ret60"] * 1.0
        + clean["ret20"] * 0.8
        + clean["ma20_slope_5"] * 4.0
        + clean["close_strength"] * 0.1
        - clean["atr_pct"]
    )
    return clean.sort_values("preview_score", ascending=False).head(max_universe)


def _fetch_tencent_quotes(codes: list[str], sleep_seconds: float = 0.08) -> pd.DataFrame:
    if not codes:
        return pd.DataFrame()

    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    rows = []

    for start in range(0, len(codes), 50):
        batch = codes[start : start + 50]
        symbols = [_tencent_symbol(code) for code in batch]
        try:
            resp = session.get(f"https://qt.gtimg.cn/q={','.join(symbols)}", timeout=8)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning(f"[ChiNextIntraday] realtime quote batch failed: {exc}")
            continue

        for line in resp.text.strip().split("\n"):
            if "~" not in line:
                continue
            parts = line.split("~")
            if len(parts) < 38:
                continue
            code = parts[2]
            price = _safe_float(parts[3])
            prev_close = _safe_float(parts[4])
            open_price = _safe_float(parts[5])
            high = _safe_float(parts[33])
            low = _safe_float(parts[34])
            if not price or price <= 0 or not prev_close or prev_close <= 0:
                continue
            pct_chg = _safe_float(parts[32])
            if pct_chg is None:
                pct_chg = (price / prev_close - 1) * 100
            rows.append(
                {
                    "code": code,
                    "quote_name": parts[1],
                    "close": price,
                    "prev_close": prev_close,
                    "open": open_price or prev_close,
                    "high": max(high or price, price, open_price or price),
                    "low": min(low or price, price, open_price or price),
                    "pct_chg": pct_chg,
                    "volume": _safe_float(parts[6]) or 0,
                    "amount": _safe_float(parts[37]) or 0,
                    "quote_time": parts[30] if len(parts) > 30 else "",
                }
            )
        time.sleep(sleep_seconds)

    return pd.DataFrame(rows)


def _build_intraday_rows(history_day: pd.DataFrame, quotes: pd.DataFrame, preview_date: str) -> pd.DataFrame:
    merged = history_day.merge(quotes, on="code", suffixes=("_hist", ""))
    if merged.empty:
        return merged

    rows = pd.DataFrame(
        {
            "code": merged["code"],
            "name": merged["name"],
            "is_st": merged["is_st"],
            "trade_date": preview_date,
            "open": merged["open"],
            "high": merged["high"],
            "low": merged["low"],
            "close": merged["close"],
            "volume": merged["volume"],
            "amount": merged["amount"],
            "pct_chg": merged["pct_chg"],
            "quote_time": merged["quote_time"],
        }
    )
    rows["amount"] = rows.apply(
        lambda row: row["amount"] if row["amount"] and row["amount"] > 0 else row["close"] * row["volume"],
        axis=1,
    )
    return rows


def _build_intraday_index(index_daily: pd.DataFrame, preview_date: str) -> pd.DataFrame:
    quotes = _fetch_tencent_quotes(["399006"], sleep_seconds=0.0)
    if not quotes.empty:
        quote = quotes.iloc[0]
        row = pd.DataFrame(
            [
                {
                    "code": "399006",
                    "trade_date": preview_date,
                    "open": quote["open"],
                    "close": quote["close"],
                }
            ]
        )
    else:
        latest = index_daily[index_daily["code"] == "399006"].sort_values("trade_date").tail(1).copy()
        if latest.empty:
            return index_daily
        row = latest[["code", "open", "close"]].copy()
        row["trade_date"] = preview_date

    return pd.concat([index_daily, row], ignore_index=True)


def _reserve_preview(trigger: str) -> tuple[bool, dict[str, Any]]:
    global _running

    with _preview_lock:
        if _running:
            status = get_intraday_preview_status()
            status["accepted"] = False
            status["message"] = "ChiNext intraday preview is already running."
            return False, status

        _running = True
        status = {
            **_default_status(),
            "running": True,
            "status": "running",
            "trigger": trigger,
            "started_at": _now(),
            "message": "Fetching Tencent realtime quotes for ChiNext intraday preview.",
        }
        _write_status(status)
        return True, status


def _execute_reserved_preview(status: dict[str, Any]) -> dict[str, Any]:
    global _running

    try:
        cfg = _selected_config()
        preview_date = datetime.now().strftime("%Y-%m-%d")
        bars, index_daily, latest_full_date = _load_recent_history()
        history_features = compute_features(bars)
        latest_day = history_features[history_features["trade_date"] == latest_full_date].copy()
        universe = _prefilter_universe(latest_day, MAX_PREVIEW_UNIVERSE)
        quotes = _fetch_tencent_quotes(universe["code"].astype(str).tolist())

        intraday_rows = _build_intraday_rows(universe, quotes, preview_date)
        if intraday_rows.empty:
            pd.DataFrame(columns=CANDIDATE_COLUMNS).to_csv(CANDIDATES_PATH, index=False)
            status = {
                **status,
                "running": False,
                "status": "no_quotes",
                "finished_at": _now(),
                "message": "No usable Tencent realtime quotes were captured for the preview universe.",
                "preview_date": preview_date,
                "universe_count": int(len(universe)),
                "quote_count": int(len(quotes)),
                "candidate_count": 0,
                "data_quality": "no_realtime_quotes",
            }
            status["accepted"] = True
            return status

        preview_bars = pd.concat([bars, intraday_rows[bars.columns]], ignore_index=True)
        preview_features = compute_features(preview_bars)
        preview_index = compute_index_features(_build_intraday_index(index_daily, preview_date))
        breadth = compute_breadth(history_features)
        preview_breadth = pd.DataFrame(
            [
                {
                    "trade_date": preview_date,
                    "total": int(len(quotes)),
                    "advancers": int((quotes["pct_chg"] > 0).sum()),
                    "avg_chg": float(quotes["pct_chg"].mean()) if not quotes.empty else 0.0,
                    "advance_ratio": float((quotes["pct_chg"] > 0).mean()) if not quotes.empty else 0.0,
                }
            ]
        )
        breadth = pd.concat([breadth, preview_breadth], ignore_index=True)

        index_by_code_date = {(row["code"], row["trade_date"]): row for _, row in preview_index.iterrows()}
        breadth_by_date = {row["trade_date"]: row for _, row in breadth.iterrows()}
        market_ok, exposure_mult, market_details = market_state(
            preview_date,
            index_by_code_date,
            breadth_by_date,
            cfg,
        )

        day = preview_features[preview_features["trade_date"] == preview_date].copy()
        candidates = candidate_pool(day, cfg).head(30)
        if not candidates.empty:
            quote_times = intraday_rows.set_index("code")["quote_time"]
            candidates["quote_time"] = candidates["code"].map(quote_times)
            candidates["preview_date"] = preview_date
            candidates["source"] = "tencent_realtime"
            candidates["note"] = "盘中预选，15:50 收盘后确认"
            candidates = candidates[
                CANDIDATE_COLUMNS
            ]
        else:
            candidates = pd.DataFrame(columns=CANDIDATE_COLUMNS)
        candidates.to_csv(CANDIDATES_PATH, index=False)

        status = {
            **status,
            "running": False,
            "status": "success" if not candidates.empty else "no_candidates",
            "finished_at": _now(),
            "message": (
                f"Captured {len(quotes)} realtime quotes and found {len(candidates)} intraday preview candidates."
            ),
            "preview_generated_at": _file_mtime(CANDIDATES_PATH),
            "preview_date": preview_date,
            "latest_full_date": latest_full_date,
            "source": "tencent_realtime",
            "config": SELECTED_CONFIG,
            "universe_count": int(len(universe)),
            "quote_count": int(len(quotes)),
            "candidate_count": int(len(candidates)),
            "market_ok": bool(market_ok),
            "advance_ratio": round(float(market_details.get("advance_ratio", 0)), 4),
            "exposure_mult": round(float(exposure_mult), 4),
            "data_quality": "preview_universe_realtime_quotes",
            "stderr_tail": "",
        }
        logger.info(f"[ChiNextIntraday] {status['message']}")
    except Exception as exc:
        status = {
            **status,
            "running": False,
            "status": "error",
            "finished_at": _now(),
            "message": f"ChiNext intraday preview error: {exc}",
            "stderr_tail": str(exc),
            "data_quality": "error",
        }
        logger.error(f"[ChiNextIntraday] error: {exc}")
    finally:
        with _preview_lock:
            _running = False
            _write_status(status)

    status["accepted"] = True
    return status


def refresh_intraday_preview(trigger: str = "manual") -> dict[str, Any]:
    accepted, status = _reserve_preview(trigger)
    if not accepted:
        return status
    return _execute_reserved_preview(status)


def start_intraday_preview_background(trigger: str = "manual") -> dict[str, Any]:
    accepted, status = _reserve_preview(trigger)
    if not accepted:
        return status

    thread = threading.Thread(
        target=_execute_reserved_preview,
        args=(status,),
        daemon=True,
    )
    thread.start()
    return {
        **status,
        "accepted": True,
        "message": "ChiNext intraday preview started.",
    }
