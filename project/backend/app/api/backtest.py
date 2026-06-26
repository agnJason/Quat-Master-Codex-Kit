"""Backtest API endpoints."""

import json
from pathlib import Path
from fastapi import APIRouter, Query

from app.core.config import DATA_DIR

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


@router.get("/results")
def get_backtest_results():
    """Get latest backtest results."""
    result_path = DATA_DIR / "backtest_result.json"
    if not result_path.exists():
        return {
            "status": "not_run",
            "message": "No backtest results. Run: python -m scripts.run_backtest",
        }

    with open(result_path) as f:
        data = json.load(f)

    # Return summary + nav curve (limited points for chart)
    nav_history = data.get("nav_history", [])
    # Sample nav history to max 200 points for frontend chart
    if len(nav_history) > 200:
        step = len(nav_history) // 200
        nav_history = nav_history[::step]

    return {
        "status": "completed",
        "total_return": data.get("total_return"),
        "annual_return": data.get("annual_return"),
        "sharpe_ratio": data.get("sharpe_ratio"),
        "max_drawdown": data.get("max_drawdown"),
        "n_trades": data.get("n_trades"),
        "n_days": data.get("n_days"),
        "final_nav": data.get("final_nav"),
        "nav_history": nav_history,
    }


@router.get("/nav-curve")
def get_nav_curve():
    """Get NAV curve data for charting."""
    result_path = DATA_DIR / "backtest_result.json"
    if not result_path.exists():
        return []

    with open(result_path) as f:
        data = json.load(f)

    return data.get("nav_history", [])
