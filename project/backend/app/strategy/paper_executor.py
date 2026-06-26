"""
Paper trading strategy executor.
Runs the configured strategy for a paper account.
Supports all strategies: auction_gap, trend_pullback, north_flow, monthly_swing, afternoon_smart.
"""

import sqlite3
import json
from datetime import date

import pandas as pd
from loguru import logger

from app.core.config import DATA_DIR
from app.models import paper_trading as pt


def execute_strategy(account_id: int, trade_date: str = None, force: bool = False) -> dict:
    """Execute strategy for account. Prevents duplicate execution on same day."""
    account = pt.get_account(account_id)
    if not account:
        return {"success": False, "error": "Account not found"}

    if account["status"] != "active":
        return {"success": False, "error": "Account is not active"}

    strategy = account["strategy"]
    params = json.loads(account["strategy_params"]) if account["strategy_params"] else {}

    if trade_date is None:
        trade_date = date.today().isoformat()

    # Check start_date
    if account["start_date"] and trade_date < account["start_date"]:
        return {"success": False, "error": f"Account starts on {account['start_date']}"}

    # Prevent duplicate execution: check if already traded today
    if not force:
        conn = sqlite3.connect(DATA_DIR / "quat_master.db")
        already_run = conn.execute(
            "SELECT COUNT(*) FROM paper_trades WHERE account_id = ? AND trade_date = ?",
            (account_id, trade_date)
        ).fetchone()[0]
        conn.close()
        if already_run > 0:
            return {"success": False, "error": f"Already executed on {trade_date}. Use force=True to override."}

    # Dispatch to strategy handler
    handlers = {
        "auction_gap": _execute_auction_gap,
        "afternoon_smart": _execute_afternoon_smart,
        "trend_pullback": _execute_trend_pullback,
        "north_flow": _execute_sentiment,
        "monthly_swing": _execute_monthly_swing,
    }

    handler = handlers.get(strategy)
    if not handler:
        return {"success": False, "error": f"Unknown strategy: {strategy}"}

    return handler(account_id, account, params, trade_date)


def _get_price(conn, code: str, trade_date: str, field: str = "close"):
    """Get a specific price for a stock on a date."""
    row = conn.execute(
        f"SELECT {field} FROM daily_bars WHERE code = ? AND trade_date = ?",
        (code, trade_date)
    ).fetchone()
    if row:
        return row[0]
    # Fallback: latest close
    row = conn.execute(
        "SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1",
        (code,)
    ).fetchone()
    return row[0] if row else None


def _sell_all_positions(account_id: int, trade_date: str, price_field: str = "open", reason: str = "strategy_sell") -> list:
    """Sell all positions at specified price. Respects T+1."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    positions = pt.get_positions(account_id)
    sells = []

    for pos in positions:
        # T+1: skip positions bought today
        if pos.get("buy_date") and pos["buy_date"] >= trade_date:
            continue

        price = _get_price(conn, pos["code"], trade_date, price_field)
        if price is None:
            price = pos["avg_cost"]

        result = pt.sell_stock(account_id, pos["code"], price, pos["shares"],
                              trade_date=trade_date, reason=reason)
        if result["success"]:
            sells.append({"code": pos["code"], "name": pos["name"], "price": price,
                         "shares": pos["shares"], "pnl": result["pnl"]})

    conn.close()
    return sells


def _buy_signals(account_id: int, signals: pd.DataFrame, trade_date: str,
                 position_ratio: float = 0.5, max_stocks: int = 5, reason: str = "strategy_buy") -> list:
    """Buy top signals with given allocation."""
    if signals.empty:
        return []

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    account = pt.get_account(account_id)
    available_cash = account["cash"] * position_ratio

    top = signals.head(max_stocks)
    total_score = top["score"].sum()
    if total_score <= 0:
        conn.close()
        return []

    buys = []
    for _, sig in top.iterrows():
        weight = sig["score"] / total_score
        alloc = available_cash * weight
        buy_price = _get_price(conn, sig["code"], trade_date, "close") or sig["close"]
        shares = int(alloc / buy_price / 100) * 100

        if shares < 100:
            continue

        # Pass target/stop if available in signals
        target = sig.get("target_price", None)
        stop = sig.get("stop_price", None)

        result = pt.buy_stock(account_id, sig["code"], buy_price, shares,
                             trade_date=trade_date, reason=reason,
                             target_price=target, stop_price=stop)
        if result["success"]:
            buys.append({"code": sig["code"], "name": sig.get("name", ""),
                        "price": buy_price, "shares": shares, "score": sig["score"],
                        "target": target, "stop": stop})

    conn.close()
    return buys


# ============ Strategy Handlers ============

def _execute_auction_gap(account_id, account, params, trade_date):
    """Auction gap: sell all at open, buy signals at close."""
    from app.strategy.auction_gap import compute_auction_signals

    position_ratio = params.get("position_ratio", account.get("position_ratio", 0.5))
    max_stocks = params.get("max_stocks", account.get("max_positions", 5))

    # Sell all at open
    sells = _sell_all_positions(account_id, trade_date, "open", "auction_sell_t1")

    # Get signals (use previous day's signals)
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    prev = conn.execute(
        "SELECT trade_date FROM daily_bars WHERE trade_date < ? GROUP BY trade_date ORDER BY trade_date DESC LIMIT 1",
        (trade_date,)
    ).fetchone()
    conn.close()
    signal_date = prev[0] if prev else trade_date

    signals = compute_auction_signals(signal_date)
    buys = _buy_signals(account_id, signals, trade_date, position_ratio, max_stocks, "auction_buy")

    pt.take_snapshot(account_id, trade_date)
    return {"success": True, "sells": sells, "buys": buys, "n_sells": len(sells), "n_buys": len(buys)}


def _execute_afternoon_smart(account_id, account, params, trade_date):
    """Afternoon smart: dynamic exit + buy signals at close."""
    from app.strategy.afternoon_smart import compute_afternoon_signals

    position_ratio = params.get("position_ratio", account.get("position_ratio", 0.5))
    max_stocks = params.get("max_stocks", account.get("max_positions", 5))

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    positions = pt.get_positions(account_id)
    sells = []

    # Dynamic exit: check each position with target/stop
    for pos in positions:
        row = conn.execute(
            "SELECT open, high, low, close, pct_chg FROM daily_bars WHERE code = ? AND trade_date = ?",
            (pos["code"], trade_date)
        ).fetchone()

        if not row:
            continue

        open_p, high_p, low_p, close_p, pct = row
        close_str = (close_p - low_p) / (high_p - low_p + 1e-10)
        open_gap = (open_p / pos["avg_cost"] - 1) * 100
        current_pnl = (close_p / pos["avg_cost"] - 1) * 100

        # Use stored target/stop if available, otherwise fallback to account settings
        target = pos.get("target_price")
        stop = pos.get("stop_price")
        stop_pct = abs(account.get("stop_loss_pct", -8))

        # Count days held
        days_held = conn.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE code = ? AND trade_date > ? AND trade_date <= ?",
            (pos["code"], pos["buy_date"], trade_date)
        ).fetchone()[0]

        should_sell = False
        sell_price = close_p
        sell_reason = ""

        # Rule 1: T+1 big gap → sell at open
        if days_held == 1 and open_gap > 2:
            should_sell = True
            sell_price = open_p
            sell_reason = f"T+1 gap +{open_gap:.1f}%"
        # Rule 2: Hit target price
        elif target and high_p >= target:
            should_sell = True
            sell_price = target
            sell_reason = f"Target hit {target:.2f}"
        # Rule 3: Hit stop price
        elif stop and low_p <= stop:
            should_sell = True
            sell_price = stop
            sell_reason = f"Stop hit {stop:.2f}"
        # Rule 4: Pct-based stop loss
        elif current_pnl < -stop_pct:
            should_sell = True
            sell_reason = f"Stop loss {current_pnl:.1f}%"
        # Rule 5: Weak close on T+1
        elif days_held >= 1 and (close_str < 0.4 or pct < -3):
            should_sell = True
            sell_reason = f"Weak T+{days_held} (str={close_str:.2f})"
        # Rule 6: Time stop T+2
        elif days_held >= 2:
            should_sell = True
            sell_reason = f"Time stop T+{days_held}"

        if should_sell:
            result = pt.sell_stock(account_id, pos["code"], sell_price, pos["shares"],
                                  trade_date=trade_date, reason=f"afternoon_exit: {sell_reason}")
            if result["success"]:
                sells.append({"code": pos["code"], "name": pos["name"], "price": sell_price,
                             "pnl": result["pnl"], "reason": sell_reason})

    conn.close()

    # Check sentiment
    from app.strategy.north_flow import compute_sentiment
    sentiment = compute_sentiment(trade_date)
    if sentiment["signal"] == "bearish":
        pt.take_snapshot(account_id, trade_date)
        return {"success": True, "sells": sells, "buys": [], "n_sells": len(sells), "n_buys": 0,
                "note": "Bearish sentiment - no new buys"}

    # Buy new signals
    signals = compute_afternoon_signals(trade_date)
    # Remove stocks we already hold
    held_codes = [p["code"] for p in pt.get_positions(account_id)]
    if not signals.empty:
        signals = signals[~signals["code"].isin(held_codes)]

    buys = _buy_signals(account_id, signals, trade_date, position_ratio, max_stocks, "afternoon_buy")

    pt.take_snapshot(account_id, trade_date)
    return {"success": True, "sells": sells, "buys": buys, "n_sells": len(sells), "n_buys": len(buys),
            "sentiment": sentiment["signal"]}


def _execute_trend_pullback(account_id, account, params, trade_date):
    """Trend pullback: hold 5 days then rotate."""
    from app.strategy.trend_pullback import compute_pullback_signals

    position_ratio = params.get("position_ratio", account.get("position_ratio", 0.8))
    max_stocks = params.get("max_stocks", account.get("max_positions", 5))

    # Check positions held > 5 days
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    positions = pt.get_positions(account_id)
    sells = []

    for pos in positions:
        # Simple: sell if bought >= 5 trading days ago
        days = conn.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE code = ? AND trade_date > ? AND trade_date <= ?",
            (pos["code"], pos["buy_date"], trade_date)
        ).fetchone()[0]

        if days >= 5:
            price = _get_price(conn, pos["code"], trade_date, "close")
            if price:
                result = pt.sell_stock(account_id, pos["code"], price, pos["shares"],
                                      trade_date=trade_date, reason="pullback_time_exit")
                if result["success"]:
                    sells.append({"code": pos["code"], "name": pos["name"], "pnl": result["pnl"]})

        # Also check stop loss
        elif pos.get("avg_cost"):
            price = _get_price(conn, pos["code"], trade_date, "close")
            if price and (price / pos["avg_cost"] - 1) * 100 < account.get("stop_loss_pct", -8):
                result = pt.sell_stock(account_id, pos["code"], price, pos["shares"],
                                      trade_date=trade_date, reason="pullback_stop_loss")
                if result["success"]:
                    sells.append({"code": pos["code"], "name": pos["name"], "pnl": result["pnl"]})

    conn.close()

    # Buy new if slots available
    current_pos = len(pt.get_positions(account_id))
    if current_pos < max_stocks:
        signals = compute_pullback_signals(trade_date)
        if not signals.empty:
            held_codes = [p["code"] for p in pt.get_positions(account_id)]
            signals = signals[~signals["code"].isin(held_codes)]
        buys = _buy_signals(account_id, signals, trade_date, position_ratio, max_stocks - current_pos, "pullback_buy")
    else:
        buys = []

    pt.take_snapshot(account_id, trade_date)
    return {"success": True, "sells": sells, "buys": buys, "n_sells": len(sells), "n_buys": len(buys)}


def _execute_sentiment(account_id, account, params, trade_date):
    """Sentiment timing: buy when bullish, sell when bearish."""
    from app.strategy.north_flow import compute_sentiment, compute_north_signals

    sentiment = compute_sentiment(trade_date)
    position_ratio = params.get("position_ratio", account.get("position_ratio", 0.7))
    max_stocks = params.get("max_stocks", account.get("max_positions", 10))

    sells = []
    buys = []

    if sentiment["signal"] == "bearish":
        sells = _sell_all_positions(account_id, trade_date, "close", "sentiment_bearish_exit")
    elif sentiment["signal"] == "bullish":
        current_pos = len(pt.get_positions(account_id))
        if current_pos < max_stocks:
            signals = compute_north_signals(trade_date)
            if not signals.empty:
                held_codes = [p["code"] for p in pt.get_positions(account_id)]
                signals = signals[~signals["code"].isin(held_codes)]
            buys = _buy_signals(account_id, signals, trade_date, position_ratio, max_stocks - current_pos, "sentiment_buy")

    pt.take_snapshot(account_id, trade_date)
    return {"success": True, "sells": sells, "buys": buys, "n_sells": len(sells), "n_buys": len(buys),
            "sentiment": sentiment["signal"]}


def _execute_monthly_swing(account_id, account, params, trade_date):
    """Monthly swing: breakout with trailing stop."""
    from app.strategy.monthly_swing import compute_swing_signals

    position_ratio = params.get("position_ratio", account.get("position_ratio", 0.6))
    max_stocks = params.get("max_stocks", account.get("max_positions", 5))

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    positions = pt.get_positions(account_id)
    sells = []

    for pos in positions:
        price = _get_price(conn, pos["code"], trade_date, "close")
        if not price:
            continue

        # Trailing stop: -8% from peak (use current price as proxy since we don't track peak)
        pnl_pct = (price / pos["avg_cost"] - 1) * 100
        stop = account.get("stop_loss_pct", -8)
        tp = account.get("take_profit_pct", 25)

        # Time check
        days = conn.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE code = ? AND trade_date > ? AND trade_date <= ?",
            (pos["code"], pos["buy_date"], trade_date)
        ).fetchone()[0]

        if pnl_pct < stop or pnl_pct > tp or days >= 20:
            result = pt.sell_stock(account_id, pos["code"], price, pos["shares"],
                                  trade_date=trade_date, reason="swing_exit")
            if result["success"]:
                sells.append({"code": pos["code"], "name": pos["name"], "pnl": result["pnl"]})

    conn.close()

    current_pos = len(pt.get_positions(account_id))
    if current_pos < max_stocks:
        signals = compute_swing_signals(trade_date)
        if not signals.empty:
            held_codes = [p["code"] for p in pt.get_positions(account_id)]
            signals = signals[~signals["code"].isin(held_codes)]
        buys = _buy_signals(account_id, signals, trade_date, position_ratio, max_stocks - current_pos, "swing_buy")
    else:
        buys = []

    pt.take_snapshot(account_id, trade_date)
    return {"success": True, "sells": sells, "buys": buys, "n_sells": len(sells), "n_buys": len(buys)}


def run_all_accounts(trade_date: str = None):
    """Run strategy for all active auto-run accounts."""
    accounts = pt.get_accounts()
    results = []
    for acc in accounts:
        if acc["status"] == "active" and acc["auto_run"]:
            logger.info(f"Running strategy for: {acc['name']} ({acc['strategy']})")
            result = execute_strategy(acc["id"], trade_date)
            results.append({"account_id": acc["id"], "name": acc["name"], **result})
    return results
