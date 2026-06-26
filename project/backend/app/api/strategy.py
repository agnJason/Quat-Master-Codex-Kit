"""Strategy API endpoints."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Query
import sqlite3
import pandas as pd
import numpy as np
import re

from app.core.config import DATA_DIR
from app.strategy.chinext_refresh import (
    get_chinext_refresh_status,
    start_chinext_refresh_background,
)
from app.strategy.chinext_intraday_preview import (
    get_intraday_preview,
    get_intraday_preview_status,
    start_intraday_preview_background,
)
from app.strategy.beta_value_recommender import (
    get_beta_value_recommendations,
    get_beta_value_status,
    start_beta_value_refresh_background,
)

router = APIRouter(prefix="/api/strategy", tags=["strategy"])


def _get_conn():
    return sqlite3.connect(DATA_DIR / "quat_master.db")


CHINEXT_SWEEP_PATH = DATA_DIR / "chinext_beater_sweep.csv"
CHINEXT_CANDIDATES_PATH = DATA_DIR / "chinext_beater_latest_candidates.csv"
CHINEXT_CANDIDATE_HISTORY_PATH = DATA_DIR / "chinext_beater_candidate_history.csv"
CHINEXT_REPORT_PATH = DATA_DIR / "chinext_beater_report.md"


CHINEXT_STRATEGY_DESIGNS = {
    "growth_breakout_5_high_win": {
        "display_name": "高胜率 5 仓突破",
        "role": "selected",
        "risk_profile": "更高胜率、低仓位、更少交易",
        "description": "用更强 20/60 日动量、较高流动性、创业板趋势和市场宽度过滤，最多持有 5 只。",
        "entry_rules": [
            "20 日收益 15% 至 65%，60 日收益 30% 至 130%。",
            "收盘价接近 20 日高点，MA20 高于 MA60，MA20 5 日斜率不低于 2%。",
            "ATR 约 1.2% 至 5.5%，当日涨跌幅在 -2% 至 +5%。",
            "20 日流动性代理不低于 1000 万，剔除 ST 和低价股。",
            "创业板处在趋势过滤允许区间；市场宽度过弱时降低暴露。",
        ],
        "exit_rules": [
            "次日开盘成交，卖单先于买单处理。",
            "止损约 -7%，跌破 MA20 的 0.98 倍或 MA60 的 0.97 倍时退出。",
            "创业板趋势门槛失效且持仓收益不足 2% 时触发市场风险退出。",
            "遵守 T+1，新买入股票最早下一交易日才能卖出。",
        ],
    },
    "growth_breakout_8_strict_market": {
        "display_name": "严格市场 8 仓突破",
        "role": "aggressive_alternative",
        "risk_profile": "收益优先、市场过滤更严格、回测表现更强",
        "description": "用更严格的创业板趋势过滤，只在指数强于 MA20/MA60 且 20 日涨幅为正时进攻，最多持有 8 只。",
        "entry_rules": [
            "20 日收益 4% 至 65%，60 日收益 8% 至 130%。",
            "收盘价接近 20 日高点，MA20 5 日斜率不低于 4%。",
            "当日涨跌幅不超过 +5%，避免过热追高。",
            "创业板必须站上 MA20 和 MA60，且 20 日指数收益超过 3%。",
        ],
        "exit_rules": [
            "次日开盘成交，卖单先于买单处理。",
            "止损约 -7%，跌破 MA20 的 0.94 倍或 MA60 时退出。",
            "市场过滤失效时，只保留已有安全垫的仓位。",
            "遵守 T+1，新买入股票最早下一交易日才能卖出。",
        ],
    },
}


def _pct(value: Optional[float]) -> Optional[str]:
    if value is None or pd.isna(value):
        return None
    return f"{value * 100:+.2f}%"


def _file_mtime(path):
    if not path.exists():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def _parse_benchmark_from_report() -> dict:
    if not CHINEXT_REPORT_PATH.exists():
        return {"code": "399006", "name": "ChiNext"}
    text = CHINEXT_REPORT_PATH.read_text(encoding="utf-8")
    total_match = re.search(r"\| total return \| ([+-]?\d+\.\d+%) \| ([+-]?\d+\.\d+%) \|", text)
    dd_match = re.search(r"\| max drawdown \| ([+-]?\d+\.\d+%) \| ([+-]?\d+\.\d+%) \|", text)
    sharpe_match = re.search(r"\| Sharpe \| ([\d.]+) \| ([\d.]+) \|", text)
    return {
        "code": "399006",
        "name": "ChiNext",
        "total_return": total_match.group(2) if total_match else None,
        "max_drawdown": dd_match.group(2) if dd_match else None,
        "sharpe": sharpe_match.group(2) if sharpe_match else None,
    }


def _parse_selected_config_from_report() -> Optional[str]:
    if not CHINEXT_REPORT_PATH.exists():
        return None
    text = CHINEXT_REPORT_PATH.read_text(encoding="utf-8")
    match = re.search(r"Selected config: `([^`]+)`", text)
    return match.group(1) if match else None


def _strategy_row(row: pd.Series, selected_config: Optional[str] = None) -> dict:
    config = str(row["config"])
    design = CHINEXT_STRATEGY_DESIGNS.get(config, {})
    return {
        "config": config,
        "display_name": design.get("display_name", config),
        "role": "selected" if config == selected_config else "alternative",
        "risk_profile": design.get("risk_profile", ""),
        "description": design.get("description", ""),
        "entry_rules": design.get("entry_rules", []),
        "exit_rules": design.get("exit_rules", []),
        "metrics": {
            "total_return": _pct(row.get("total_return")),
            "annual_return": _pct(row.get("annual_return")),
            "max_drawdown": _pct(row.get("max_drawdown")),
            "win_rate": _pct(row.get("win_rate")),
            "avg_trade_ret": _pct(row.get("avg_trade_ret")),
            "sharpe": round(float(row.get("sharpe", 0)), 2),
            "round_trips": int(row.get("round_trips", 0)),
            "avg_exposure": _pct(row.get("avg_exposure")),
        },
    }


def _stock_code(value) -> str:
    code = "" if pd.isna(value) else str(value).strip()
    if code.endswith(".0"):
        code = code[:-2]
    return code.zfill(6) if code.isdigit() else code


def _candidate_row(row: pd.Series) -> dict:
    return {
        "trade_date": str(row.get("trade_date", "")),
        "code": _stock_code(row.get("code", "")),
        "name": str(row.get("name", "")),
        "close": round(float(row.get("close", 0)), 2),
        "ret20": _pct(row.get("ret20")),
        "ret60": _pct(row.get("ret60")),
        "score": round(float(row.get("score", 0)), 2),
        "candidate_mode": str(row.get("candidate_mode", "strict")),
        "miss_count": int(row.get("miss_count", 0)) if not pd.isna(row.get("miss_count", 0)) else 0,
        "miss_reasons": "" if pd.isna(row.get("miss_reasons", "")) else str(row.get("miss_reasons", "")),
    }


def _load_candidate_history() -> pd.DataFrame:
    path = CHINEXT_CANDIDATE_HISTORY_PATH if CHINEXT_CANDIDATE_HISTORY_PATH.exists() else CHINEXT_CANDIDATES_PATH
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, dtype={"code": str})


def _candidate_trade_dates(start_date: str = "2026-06-01", min_coverage: int = 3_500) -> list[str]:
    dates: list[str] = []
    try:
        conn = _get_conn()
        df = pd.read_sql(
            """
            SELECT trade_date, COUNT(DISTINCT code) AS n
            FROM daily_bars
            WHERE trade_date >= ?
            GROUP BY trade_date
            HAVING COUNT(DISTINCT code) >= ?
            ORDER BY trade_date DESC
            """,
            conn,
            params=[start_date, min_coverage],
        )
        conn.close()
        dates = [str(d) for d in df["trade_date"].tolist()]
    except Exception:
        dates = []

    if dates:
        return dates

    history = _load_candidate_history()
    if history.empty or "trade_date" not in history.columns:
        return []
    return sorted({str(d) for d in history["trade_date"].dropna().tolist()}, reverse=True)


@router.get("/factor-ranking")
def factor_ranking(
    factor: str = Query(default="momentum", description="Factor name: momentum, turnover, volatility"),
    trade_date: Optional[str] = None,
    top_n: int = Query(default=50, le=200),
):
    """Get stocks ranked by a specific factor."""
    conn = _get_conn()

    if trade_date is None:
        trade_date = pd.read_sql(
            "SELECT MAX(trade_date) as d FROM daily_bars", conn
        ).iloc[0]["d"]

    if factor == "momentum":
        # 20-day momentum
        df = pd.read_sql(
            """SELECT code, close, trade_date FROM daily_bars
               WHERE trade_date <= ? ORDER BY trade_date DESC""",
            conn, params=[trade_date]
        )
        if df.empty:
            conn.close()
            return []

        pivot = df.pivot_table(index="trade_date", columns="code", values="close")
        if len(pivot) < 21:
            conn.close()
            return []

        returns = (pivot.iloc[0] / pivot.iloc[20] - 1).dropna()
        ranked = returns.sort_values(ascending=False).head(top_n)

    elif factor == "turnover":
        df = pd.read_sql(
            f"""SELECT code, AVG(turnover) as avg_turnover
                FROM daily_bars
                WHERE trade_date <= ?
                GROUP BY code
                HAVING COUNT(*) >= 10
                ORDER BY avg_turnover DESC
                LIMIT ?""",
            conn, params=[trade_date, top_n]
        )
        conn.close()
        return df.to_dict(orient="records")

    elif factor == "volatility":
        df = pd.read_sql(
            """SELECT code, pct_chg FROM daily_bars
               WHERE trade_date <= ?
               ORDER BY trade_date DESC""",
            conn, params=[trade_date]
        )
        vol = df.groupby("code")["pct_chg"].apply(
            lambda x: x.head(20).std()
        ).dropna().sort_values(ascending=True)
        ranked = vol.head(top_n)
        conn.close()
        return [{"code": k, "value": round(v, 4)} for k, v in ranked.items()]

    else:
        conn.close()
        return {"error": f"Unknown factor: {factor}"}

    conn.close()

    # Get stock names
    conn2 = _get_conn()
    names = pd.read_sql("SELECT code, name FROM stocks", conn2).set_index("code")["name"]
    conn2.close()

    result = []
    for code, value in ranked.items():
        result.append({
            "code": code,
            "name": names.get(code, ""),
            "value": round(value * 100, 2) if factor == "momentum" else round(value, 4),
        })
    return result


@router.get("/backtest-summary")
def backtest_summary():
    """Get latest backtest results summary (placeholder)."""
    return {
        "strategy": "Multi-Factor Top30",
        "period": "2024-01-01 ~ 2026-04-30",
        "total_return": None,
        "annual_return": None,
        "sharpe_ratio": None,
        "max_drawdown": None,
        "win_rate": None,
        "status": "not_run",
        "message": "Run backtest first via POST /api/strategy/run-backtest",
    }


@router.get("/chinext-beater")
def chinext_beater_summary(
    candidate_date: Optional[str] = Query(default=None, description="Candidate trade date in YYYY-MM-DD"),
):
    """Get the researched ChiNext-beater strategy variants and operating schedule."""
    if not CHINEXT_SWEEP_PATH.exists():
        return {
            "enabled": False,
            "message": "Run backend/scripts/simulate_chinext_beater.py first.",
            "report_path": str(CHINEXT_REPORT_PATH),
        }

    sweep = pd.read_csv(CHINEXT_SWEEP_PATH)
    selected_config = _parse_selected_config_from_report()
    preferred_configs = [
        selected_config,
        "growth_breakout_5_high_win",
        "growth_breakout_8_strict_market",
    ]
    variants = []
    seen_configs = set()
    for config in [c for c in preferred_configs if c]:
        if config in seen_configs:
            continue
        seen_configs.add(config)
        match = sweep[sweep["config"] == config]
        if not match.empty:
            variants.append(_strategy_row(match.iloc[0], selected_config=selected_config))

    if not variants and not sweep.empty:
        variants = [_strategy_row(sweep.sort_values("win_rate", ascending=False).iloc[0], selected_config=selected_config)]

    candidate_dates = _candidate_trade_dates()
    selected_candidate_date = candidate_date or (candidate_dates[0] if candidate_dates else None)
    candidates = []
    history = _load_candidate_history()
    if not history.empty:
        if selected_candidate_date and "trade_date" in history.columns:
            history = history[history["trade_date"].astype(str) == selected_candidate_date]
        for _, row in history.head(12).iterrows():
            candidates.append(_candidate_row(row))

    return {
        "enabled": True,
        "mode": "scheduled_research_refresh",
        "automation_status": "scheduled_reports_only",
        "automation_note": "已接入 scheduler：工作日 15:50 自动刷新回测报告、指标 CSV 和次日候选股；它仍不自动实盘或自动纸交易下单。",
        "generated_at": _file_mtime(CHINEXT_REPORT_PATH),
        "report_path": str(CHINEXT_REPORT_PATH),
        "benchmark": _parse_benchmark_from_report(),
        "refresh_status": get_chinext_refresh_status(),
        "intraday_preview": get_intraday_preview(),
        "selected_config": selected_config or (variants[0]["config"] if variants else None),
        "variants": variants,
        "daily_timeline": [
            {
                "time": "14:30",
                "label": "盘中预选",
                "action": "抓取腾讯实时行情快照，用当前价、日内高低点、成交量和历史指标生成预候选；只做预判，不下单。",
            },
            {
                "time": "15:00",
                "label": "A 股收盘",
                "action": "当天不追盘中信号，等待完整日线数据。",
            },
            {
                "time": "15:35",
                "label": "日线更新",
                "action": "现有 scheduler 会运行 update_daily，刷新 daily_bars、估值和快照相关数据。",
            },
            {
                "time": "15:45-16:10",
                "label": "策略刷新窗口",
                "action": "scheduler 在 15:50 自动运行 simulate_chinext_beater.py，按当天收盘刷新次日候选、报告和回测指标。",
            },
            {
                "time": "次日 09:25-09:30",
                "label": "执行窗口",
                "action": "回测口径为次日开盘成交，卖单先处理、再按剩余现金和仓位买入新标的。",
            },
            {
                "time": "交易日全天",
                "label": "T+1 约束",
                "action": "当天新买的股票不做 T+0 卖出；若收盘触发止损或风控，最早下一交易日开盘卖出。",
            },
        ],
        "manual_commands": [
            "python3 -u backend/scripts/simulate_chinext_beater.py",
            "python3 -u backend/scripts/backtest_win_rate_variants.py",
        ],
        "scheduler_jobs_related": [
            {"time": "09:25", "job": "auction_scan", "note": "现有集合竞价/纸交易任务，不是这两个新策略。"},
            {"time": "14:30", "job": "chinext_intraday_preview", "note": "盘中抓取实时行情，生成 ChiNext-beater 预候选；不下单。"},
            {"time": "15:35", "job": "update_daily", "note": "刷新日线数据，是这两个策略每日更新的前置条件。"},
            {"time": "15:40", "job": "take_snapshots", "note": "纸交易账户净值快照。"},
            {"time": "15:45", "job": "collect_valuation", "note": "估值和北向资金数据。"},
            {"time": "15:50", "job": "chinext_beater_refresh", "note": "自动刷新这两个 ChiNext-beater 策略的报告、指标和候选股；不下单。"},
        ],
        "candidate_dates": candidate_dates,
        "selected_candidate_date": selected_candidate_date,
        "latest_candidates": candidates,
    }


@router.get("/chinext-beater/refresh-status")
def chinext_beater_refresh_status():
    """Get current ChiNext-beater refresh status."""
    return get_chinext_refresh_status()


@router.post("/chinext-beater/refresh")
def trigger_chinext_beater_refresh():
    """Start a manual ChiNext-beater refresh in the background."""
    return start_chinext_refresh_background(trigger="manual")


@router.get("/chinext-beater/intraday-preview")
def chinext_intraday_preview():
    """Get current ChiNext-beater intraday preview."""
    return get_intraday_preview()


@router.get("/chinext-beater/intraday-preview/status")
def chinext_intraday_preview_status():
    """Get current ChiNext-beater intraday preview status."""
    return get_intraday_preview_status()


@router.post("/chinext-beater/intraday-preview")
def trigger_chinext_intraday_preview():
    """Start a manual ChiNext-beater intraday preview in the background."""
    return start_intraday_preview_background(trigger="manual")


@router.get("/beta-value")
def beta_value_summary():
    """Get after-close Beta Value recommendations and operating plan."""
    return get_beta_value_recommendations()


@router.get("/beta-value/status")
def beta_value_status():
    """Get current Beta Value recommendation generation status."""
    return get_beta_value_status()


@router.post("/beta-value/refresh")
def trigger_beta_value_refresh():
    """Start a manual Beta Value recommendation refresh in the background."""
    return start_beta_value_refresh_background(trigger="manual")


@router.get("/market-breadth")
def market_breadth(days: int = Query(default=60, le=250)):
    """Get market breadth: advance/decline ratio over time."""
    conn = _get_conn()
    df = pd.read_sql(
        """SELECT trade_date,
                  SUM(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) as advance,
                  SUM(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) as decline,
                  COUNT(*) as total,
                  AVG(pct_chg) as avg_chg
           FROM daily_bars
           GROUP BY trade_date
           ORDER BY trade_date DESC
           LIMIT ?""",
        conn, params=[days]
    )
    conn.close()
    df["ad_ratio"] = (df["advance"] / df["decline"]).round(2)
    return df.to_dict(orient="records")


@router.get("/sector-performance")
def sector_performance(trade_date: Optional[str] = None):
    """Get sector/industry performance for a given date."""
    conn = _get_conn()

    if trade_date is None:
        trade_date = pd.read_sql(
            "SELECT MAX(trade_date) as d FROM daily_bars", conn
        ).iloc[0]["d"]

    df = pd.read_sql(
        """SELECT s.industry, AVG(d.pct_chg) as avg_chg,
                  COUNT(*) as stock_count,
                  SUM(CASE WHEN d.pct_chg > 0 THEN 1 ELSE 0 END) as advance
           FROM daily_bars d
           JOIN stocks s ON d.code = s.code
           WHERE d.trade_date = ? AND s.industry IS NOT NULL AND s.industry != ''
           GROUP BY s.industry
           ORDER BY avg_chg DESC""",
        conn, params=[trade_date]
    )
    conn.close()

    if df.empty:
        return []

    df["avg_chg"] = df["avg_chg"].round(2)
    return df.to_dict(orient="records")
