"""Strategy signals API endpoints - multi-strategy support."""

from fastapi import APIRouter, Query
import threading
from typing import Optional

from app.strategy.auction_gap import compute_auction_signals
from app.strategy.trend_pullback import compute_pullback_signals
from app.strategy.north_flow import compute_north_signals, get_north_flow_signal
from app.strategy.monthly_swing import compute_swing_signals
from app.strategy.afternoon_smart import compute_afternoon_signals

router = APIRouter(prefix="/api/signals", tags=["signals"])

# Available strategies registry
STRATEGIES = {
    "auction_gap": {
        "name": "竞价放量",
        "description": "Gap up + volume burst at auction, T+1 exit",
        "risk": "high",
        "holding": "1 day",
        "expected_monthly": "15-30%",
        "compute_fn": compute_auction_signals,
    },
    "trend_pullback": {
        "name": "趋势回踩",
        "description": "Buy pullback to MA10 in uptrend, hold 5 days",
        "risk": "low",
        "holding": "5 days",
        "expected_monthly": "8-12%",
        "compute_fn": compute_pullback_signals,
    },
    "north_flow": {
        "name": "情绪择时",
        "description": "Volume breadth sentiment timing - risk overlay for other strategies",
        "risk": "low",
        "holding": "variable (bullish=hold, bearish=cash)",
        "expected_monthly": "risk control, ~Sharpe 1.5",
        "compute_fn": compute_north_signals,
    },
    "monthly_swing": {
        "name": "月度突破",
        "description": "Breakout from 20-day range with volume, hold up to 20 days",
        "risk": "medium-high",
        "holding": "5-20 days (trailing stop -8%)",
        "expected_monthly": "20%+",
        "compute_fn": compute_swing_signals,
    },
    "afternoon_smart": {
        "name": "尾盘精选",
        "description": "14:50 select + dynamic exit (T+1 or T+2) with target/stop",
        "risk": "medium-high",
        "holding": "1-2 days (dynamic: gap sell / weak sell / time stop)",
        "expected_monthly": "25-40%",
        "compute_fn": compute_afternoon_signals,
    },
}


@router.get("/strategies")
def list_strategies():
    """List all available strategies with descriptions."""
    return [
        {
            "id": k,
            "name": v["name"],
            "description": v["description"],
            "risk": v["risk"],
            "holding": v["holding"],
            "expected_monthly": v["expected_monthly"],
        }
        for k, v in STRATEGIES.items()
    ]


@router.get("/live")
def get_live_scan():
    """Get the latest live auction scan results (from auction_live.json)."""
    import json
    from app.core.config import DATA_DIR
    live_path = DATA_DIR / "auction_live.json"
    if not live_path.exists():
        return {"date": None, "count": 0, "signals": []}
    with open(live_path) as f:
        return json.load(f)


@router.get("/{strategy_id}")
def get_signals(strategy_id: str, trade_date: Optional[str] = None, top_n: int = Query(default=20, le=50)):
    """Get signals for a specific strategy. Uses live data if today's DB data not available."""
    if strategy_id not in STRATEGIES:
        return {"error": f"Unknown strategy: {strategy_id}. Available: {list(STRATEGIES.keys())}"}

    strat = STRATEGIES[strategy_id]

    # For auction_gap and afternoon_smart: always prefer live scan for today
    # (live scan captures real 9:25 auction data which is more accurate than EOD calculation)
    if trade_date is None and strategy_id in ("auction_gap", "afternoon_smart"):
        import json
        from datetime import date as _date
        from app.core.config import DATA_DIR

        today = _date.today().isoformat()
        live_path = DATA_DIR / "auction_live.json"
        if live_path.exists():
            with open(live_path) as f:
                live = json.load(f)
            if live.get("date") == today and live.get("signals"):
                return {
                    "strategy_id": strategy_id,
                    "strategy_name": strat["name"],
                    "trade_date": today,
                    "count": len(live["signals"][:top_n]),
                    "holding_period": strat["holding"],
                    "source": "live_scan",
                    "signals": live["signals"][:top_n],
                }

    compute_fn = strat["compute_fn"]

    try:
        signals = compute_fn(trade_date)
    except Exception as e:
        return {"error": str(e), "strategy": strategy_id}

    if signals is None or signals.empty:
        return {
            "strategy_id": strategy_id,
            "strategy_name": strat["name"],
            "trade_date": trade_date,
            "count": 0,
            "signals": [],
        }

    result = signals.head(top_n)
    return {
        "strategy_id": strategy_id,
        "strategy_name": strat["name"],
        "trade_date": result.iloc[0].get("trade_date", trade_date) if not result.empty else trade_date,
        "count": len(result),
        "holding_period": strat["holding"],
        "signals": result.round(3).to_dict(orient="records"),
    }


@router.get("/north-flow/status")
def north_flow_status():
    """Get current northbound flow signal status."""
    return get_north_flow_signal()


@router.get("/{strategy_id}/history")
def get_signal_history(strategy_id: str, days: int = Query(default=10, le=30)):
    """Get signal history for a strategy over last N days."""
    if strategy_id not in STRATEGIES:
        return {"error": f"Unknown strategy: {strategy_id}"}

    import sqlite3, pandas as pd
    from app.core.config import DATA_DIR

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    dates = pd.read_sql(
        "SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date DESC LIMIT ?",
        conn, params=[days]
    )["trade_date"].tolist()
    conn.close()

    compute_fn = STRATEGIES[strategy_id]["compute_fn"]
    history = []
    for d in dates[:days]:
        try:
            signals = compute_fn(d)
            if signals is not None and not signals.empty:
                top5 = signals.head(5)
                cols = [c for c in ["code", "name", "score"] if c in top5.columns]
                if "gap_pct" in top5.columns:
                    cols.append("gap_pct")
                history.append({
                    "trade_date": d,
                    "signal_count": len(signals),
                    "top_picks": top5[cols].to_dict(orient="records"),
                })
        except Exception:
            continue

    return history


@router.post("/run-scan")
def manual_run_scan():
    """Manually trigger auction scan. Lock prevents concurrent runs."""
    if not hasattr(manual_run_scan, "_lock"):
        manual_run_scan._lock = threading.Lock()

    if not manual_run_scan._lock.acquire(blocking=False):
        return {"success": False, "error": "Scan already in progress"}

    try:
        from scripts.auction_scanner import main as run_scanner
        result = run_scanner()
        return {"success": True, "result": result}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        manual_run_scan._lock.release()


@router.get("/scheduler/status")
def get_scheduler_info():
    """Get scheduler auto-run status."""
    from app.core.scheduler import get_scheduler_status
    return get_scheduler_status()


@router.post("/scheduler/toggle")
def toggle_scheduler(enabled: bool = True):
    """Enable/disable the 9:25 auto-run job."""
    from app.core.scheduler import scheduler
    job = scheduler.get_job("auction_scan")
    if job:
        if enabled:
            job.resume()
        else:
            job.pause()
        return {"success": True, "enabled": enabled}
    return {"success": False, "error": "Job not found"}
