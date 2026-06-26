"""Paper trading API endpoints."""

from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import Optional
from app.models import paper_trading as pt

router = APIRouter(prefix="/api/paper", tags=["paper-trading"])


class CreateAccountReq(BaseModel):
    name: str
    initial_cash: float = 100000
    strategy: str = "auction_gap"
    strategy_params: dict = {}
    start_date: Optional[str] = None
    stop_loss_pct: float = -8.0
    take_profit_pct: float = 25.0
    max_position_pct: float = 20.0
    max_positions: int = 5
    buy_time: str = "09:30"
    sell_time: str = "14:50"
    position_ratio: float = 0.5


class DepositReq(BaseModel):
    amount: float
    note: str = ""


class TradeReq(BaseModel):
    code: str
    price: float
    shares: int = 0  # 0 = all for sell


class UpdateStrategyReq(BaseModel):
    strategy: Optional[str] = None
    strategy_params: Optional[dict] = None
    auto_run: Optional[bool] = None
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    max_position_pct: Optional[float] = None
    max_positions: Optional[int] = None
    buy_time: Optional[str] = None
    sell_time: Optional[str] = None
    position_ratio: Optional[float] = None


@router.on_event("startup")
async def startup():
    pt.init_paper_tables()


@router.get("/accounts")
def list_accounts():
    """List all paper trading accounts with current NAV (realtime prices)."""
    from app.data.realtime import get_realtime_prices

    accounts = pt.get_accounts()

    # Collect all position codes across all accounts
    all_codes = set()
    account_positions = {}
    for acc in accounts:
        positions = pt.get_positions(acc["id"])
        account_positions[acc["id"]] = positions
        for pos in positions:
            all_codes.add(pos["code"])

    # Fetch realtime prices in one batch
    live_prices = get_realtime_prices(list(all_codes)) if all_codes else {}

    # Fallback: DB prices for codes not in realtime
    import sqlite3
    from app.core.config import DATA_DIR
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    db_prices = {}
    for code in all_codes:
        if code not in live_prices:
            row = conn.execute(
                "SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1",
                (code,)
            ).fetchone()
            if row:
                db_prices[code] = row[0]
    conn.close()

    results = []
    for acc in accounts:
        positions = account_positions[acc["id"]]
        market_value = 0
        for pos in positions:
            price = live_prices.get(pos["code"]) or db_prices.get(pos["code"]) or pos["avg_cost"]
            pos["current_price"] = price
            pos["market_value"] = price * pos["shares"]
            pos["pnl"] = (price - pos["avg_cost"]) * pos["shares"]
            pos["pnl_pct"] = (price / pos["avg_cost"] - 1) * 100
            market_value += pos["market_value"]

        nav = acc["cash"] + market_value
        total_pnl = nav - acc["initial_cash"]
        total_pnl_pct = (nav / acc["initial_cash"] - 1) * 100

        results.append({
            **acc,
            "nav": round(nav, 2),
            "market_value": round(market_value, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "n_positions": len(positions),
        })

    return results


@router.post("/accounts")
def create_account(req: CreateAccountReq):
    """Create a new paper trading account."""
    account_id = pt.create_account(
        name=req.name,
        initial_cash=req.initial_cash,
        strategy=req.strategy,
        params=req.strategy_params,
        start_date=req.start_date,
    )
    return {"id": account_id, "message": f"Account '{req.name}' created"}


@router.get("/accounts/{account_id}")
def get_account_detail(account_id: int):
    """Get account details with positions (realtime prices)."""
    from app.data.realtime import get_realtime_prices

    account = pt.get_account(account_id)
    if not account:
        return {"error": "Account not found"}

    positions = pt.get_positions(account_id)

    # Fetch realtime prices
    codes = [pos["code"] for pos in positions]
    live_prices = get_realtime_prices(codes) if codes else {}

    # Fallback from DB
    import sqlite3
    from app.core.config import DATA_DIR
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    market_value = 0
    for pos in positions:
        price = live_prices.get(pos["code"])
        if not price:
            row = conn.execute(
                "SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1",
                (pos["code"],)
            ).fetchone()
            price = row[0] if row else pos["avg_cost"]

        pos["current_price"] = round(price, 2)
        pos["market_value"] = round(price * pos["shares"], 2)
        pos["pnl"] = round((price - pos["avg_cost"]) * pos["shares"], 2)
        pos["pnl_pct"] = round((price / pos["avg_cost"] - 1) * 100, 2)
        market_value += price * pos["shares"]
    conn.close()

    nav = account["cash"] + market_value
    return {
        **account,
        "nav": round(nav, 2),
        "market_value": round(market_value, 2),
        "total_pnl": round(nav - account["initial_cash"], 2),
        "total_pnl_pct": round((nav / account["initial_cash"] - 1) * 100, 2),
        "positions": positions,
    }


@router.post("/accounts/{account_id}/deposit")
def deposit_cash(account_id: int, req: DepositReq):
    """Deposit or withdraw cash."""
    pt.deposit(account_id, req.amount, req.note)
    return {"success": True, "message": f"Deposited {req.amount}"}


@router.post("/accounts/{account_id}/buy")
def buy(account_id: int, req: TradeReq):
    """Buy stock."""
    result = pt.buy_stock(account_id, req.code, req.price, req.shares, reason="manual")
    return result


@router.post("/accounts/{account_id}/sell")
def sell(account_id: int, req: TradeReq):
    """Sell stock. shares=0 means sell all."""
    result = pt.sell_stock(account_id, req.code, req.price, req.shares, reason="manual")
    return result


@router.get("/accounts/{account_id}/trades")
def get_trades(account_id: int, limit: int = Query(default=50, le=200)):
    """Get trade history."""
    return pt.get_trades(account_id, limit)


@router.get("/accounts/{account_id}/snapshots")
def get_snapshots(account_id: int, limit: int = Query(default=60, le=365)):
    """Get daily NAV snapshots."""
    return pt.get_snapshots(account_id, limit)


@router.post("/accounts/{account_id}/settings")
def update_account_settings(account_id: int, req: UpdateStrategyReq):
    """Update account strategy and risk settings."""
    conn = pt.get_conn()
    import json

    updates = []
    params = []
    if req.strategy is not None:
        updates.append("strategy = ?")
        params.append(req.strategy)
    if req.strategy_params is not None:
        updates.append("strategy_params = ?")
        params.append(json.dumps(req.strategy_params))
    if req.auto_run is not None:
        updates.append("auto_run = ?")
        params.append(int(req.auto_run))
    if req.stop_loss_pct is not None:
        updates.append("stop_loss_pct = ?")
        params.append(req.stop_loss_pct)
    if req.take_profit_pct is not None:
        updates.append("take_profit_pct = ?")
        params.append(req.take_profit_pct)
    if req.max_position_pct is not None:
        updates.append("max_position_pct = ?")
        params.append(req.max_position_pct)
    if req.max_positions is not None:
        updates.append("max_positions = ?")
        params.append(req.max_positions)
    if req.buy_time is not None:
        updates.append("buy_time = ?")
        params.append(req.buy_time)
    if req.sell_time is not None:
        updates.append("sell_time = ?")
        params.append(req.sell_time)
    if req.position_ratio is not None:
        updates.append("position_ratio = ?")
        params.append(req.position_ratio)

    if updates:
        params.append(account_id)
        conn.execute(f"UPDATE paper_accounts SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()

    conn.close()
    return {"success": True}


@router.post("/accounts/{account_id}/run-strategy")
def run_strategy_now(account_id: int):
    """Manually trigger strategy execution for an account."""
    from app.strategy.paper_executor import execute_strategy
    result = execute_strategy(account_id)
    return result


@router.post("/accounts/{account_id}/backfill")
def backfill_strategy(account_id: int):
    """
    Run strategy from start_date to today, day by day.
    This simulates what would have happened if the strategy ran every day since start.
    """
    import sqlite3
    import pandas as pd
    from app.core.config import DATA_DIR
    from app.strategy.paper_executor import execute_strategy

    account = pt.get_account(account_id)
    if not account:
        return {"error": "Account not found"}

    start = account["start_date"]
    if not start:
        return {"error": "No start_date set"}

    # Reset account to initial state
    conn = pt.get_conn()
    conn.execute("UPDATE paper_accounts SET cash = ? WHERE id = ?", (account["initial_cash"], account_id))
    conn.execute("DELETE FROM paper_positions WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_trades WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_snapshots WHERE account_id = ?", (account_id,))
    conn.commit()
    conn.close()

    # Get all trading dates from start to today
    conn2 = sqlite3.connect(DATA_DIR / "quat_master.db")
    dates = pd.read_sql(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date >= ? ORDER BY trade_date",
        conn2, params=[start]
    )["trade_date"].tolist()
    conn2.close()

    # Run strategy for each date
    results_summary = {"total_days": len(dates), "traded_days": 0, "errors": []}
    for d in dates:
        try:
            result = execute_strategy(account_id, trade_date=d)
            if result.get("success") and (result.get("n_buys", 0) > 0 or result.get("n_sells", 0) > 0):
                results_summary["traded_days"] += 1
        except Exception as e:
            results_summary["errors"].append(f"{d}: {str(e)}")
            if len(results_summary["errors"]) > 10:
                break

    # Get final state
    final = pt.get_account(account_id)
    results_summary["final_nav"] = final["cash"]  # positions valued separately
    results_summary["final_cash"] = final["cash"]
    results_summary["success"] = True

    return results_summary


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int):
    """Delete a paper trading account and all its data."""
    conn = pt.get_conn()
    conn.execute("DELETE FROM paper_positions WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_trades WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_snapshots WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_deposits WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_accounts WHERE id = ?", (account_id,))
    conn.commit()
    conn.close()
    return {"success": True, "message": f"Account {account_id} deleted"}


@router.post("/accounts/{account_id}/snapshot")
def take_snapshot_now(account_id: int):
    """Manually take a NAV snapshot for an account."""
    pt.take_snapshot(account_id)
    return {"success": True}


@router.post("/refresh-all")
def refresh_all_accounts():
    """Recalculate NAV for all accounts and take snapshots."""
    accounts = pt.get_accounts()
    from datetime import date
    today = date.today().isoformat()
    for acc in accounts:
        if acc["status"] == "active":
            pt.take_snapshot(acc["id"], today)
    return {"success": True, "accounts_refreshed": len(accounts)}
