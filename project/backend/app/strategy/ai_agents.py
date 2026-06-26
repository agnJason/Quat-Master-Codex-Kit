"""
AI Trading Agents - Three autonomous agents with different personalities.
Each agent analyzes market data, makes buy/sell decisions, and journals their reasoning.

Agent Alpha (动量猎手): Momentum + volume breakout, aggressive, short-hold
Agent Beta (价值发现): Value + stability, conservative, medium-hold
Agent Gamma (趋势跟随): Trend following + sector rotation, balanced

They compete against the ChiNext (创业板指) benchmark.
Schedule: 9:30 buy/sell, 14:45 buy/sell, 15:30 review
"""

import sqlite3
import json
import time
from datetime import date, datetime
from pathlib import Path

import requests
import pandas as pd
import numpy as np
from loguru import logger

from app.core.config import DATA_DIR
from app.models import paper_trading as pt
from app.data.realtime import get_realtime_prices

AGENT_LOG_DIR = DATA_DIR / "agent_logs"
AGENT_LOG_DIR.mkdir(exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0"})


def _get_market_context() -> dict:
    """Get current market context: indices, sentiment, sector info."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Latest market stats
    latest_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]
    overview = pd.read_sql(
        """SELECT COUNT(*) as total,
                  SUM(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) as advance,
                  SUM(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) as decline,
                  AVG(pct_chg) as avg_chg
           FROM daily_bars WHERE trade_date = ?""",
        conn, params=[latest_date]
    ).iloc[0].to_dict()

    # Top gainers and losers yesterday
    top_gainers = pd.read_sql(
        """SELECT d.code, s.name, d.pct_chg, d.volume, d.close
           FROM daily_bars d JOIN stocks s ON d.code = s.code
           WHERE d.trade_date = ? AND d.close > 5
           ORDER BY d.pct_chg DESC LIMIT 20""",
        conn, params=[latest_date]
    ).to_dict(orient="records")

    # Live auction signals
    live_path = DATA_DIR / "auction_live.json"
    live_signals = []
    if live_path.exists():
        with open(live_path) as f:
            live_data = json.load(f)
            live_signals = live_data.get("signals", [])[:20]

    conn.close()

    return {
        "date": latest_date,
        "overview": overview,
        "top_gainers": top_gainers,
        "live_signals": live_signals,
    }


def _get_stock_analysis(code: str) -> dict:
    """Get detailed analysis for a single stock."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    df = pd.read_sql(
        "SELECT trade_date, open, high, low, close, volume, pct_chg FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 30",
        conn, params=[code]
    )

    if df.empty:
        conn.close()
        return {}

    latest = df.iloc[0]
    close = latest["close"]

    # Compute indicators
    ma5 = df["close"].head(5).mean()
    ma10 = df["close"].head(10).mean()
    ma20 = df["close"].head(20).mean()
    vol_avg5 = df["volume"].head(5).mean()
    vol_avg20 = df["volume"].head(20).mean()
    ret_5d = (df.iloc[0]["close"] / df.iloc[4]["close"] - 1) * 100 if len(df) > 4 else 0
    ret_10d = (df.iloc[0]["close"] / df.iloc[9]["close"] - 1) * 100 if len(df) > 9 else 0

    # ATR for target
    df["tr"] = np.maximum(df["high"] - df["low"],
                          np.maximum(abs(df["high"] - df["close"].shift(-1)),
                                     abs(df["low"] - df["close"].shift(-1))))
    atr = df["tr"].head(10).mean()

    # Name
    name = conn.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
    conn.close()

    return {
        "code": code,
        "name": name[0] if name else code,
        "close": close,
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "above_ma20": close > ma20,
        "vol_ratio": round(df.iloc[0]["volume"] / vol_avg20, 2) if vol_avg20 > 0 else 1,
        "ret_5d": round(ret_5d, 2),
        "ret_10d": round(ret_10d, 2),
        "atr": round(atr, 2),
        "target_price": round(close + 2 * atr, 2),
        "stop_price": round(close - 1 * atr, 2),
    }


def _log_agent(agent_name: str, action: str, details: str):
    """Log agent's thought process."""
    today = date.today().isoformat()
    log_file = AGENT_LOG_DIR / f"{agent_name.split('(')[0].strip().replace(' ', '_')}_{today}.log"
    timestamp = datetime.now().strftime("%H:%M:%S")
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {action}: {details}\n")


# ============================================================
# AGENT ALPHA - 动量猎手 (Momentum Hunter)
# ============================================================
# Style: Aggressive, loves breakouts and volume spikes
# Hold: 1-3 days
# Logic: Buy stocks with strongest momentum + volume confirmation
#        Sell quickly when momentum fades

def agent_alpha_decide(account_id: int) -> dict:
    """Agent Alpha makes trading decisions."""
    agent_name = "Agent Alpha"
    _log_agent(agent_name, "THINKING", "Analyzing market for momentum opportunities...")

    context = _get_market_context()
    account = pt.get_account(account_id)
    positions = pt.get_positions(account_id)
    today = date.today().isoformat()

    # Get live prices for positions
    pos_codes = [p["code"] for p in positions]
    live = get_realtime_prices(pos_codes) if pos_codes else {}

    results = {"sells": [], "buys": []}

    # === SELL DECISIONS ===
    for pos in positions:
        price = live.get(pos["code"], pos["avg_cost"])
        pnl_pct = (price / pos["avg_cost"] - 1) * 100

        # Alpha is aggressive: cut losers fast, let winners run slightly
        if pnl_pct < -3:  # Quick stop at -3%
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "alpha_stop_loss")
            results["sells"].append(f"{pos['code']} {pos['name']} @ {price:.2f} (loss {pnl_pct:.1f}%)")
            _log_agent(agent_name, "SELL", f"{pos['code']} 止损 {pnl_pct:.1f}%")
        elif pnl_pct > 8:  # Take profit at +8%
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "alpha_take_profit")
            results["sells"].append(f"{pos['code']} {pos['name']} @ {price:.2f} (profit +{pnl_pct:.1f}%)")
            _log_agent(agent_name, "SELL", f"{pos['code']} 止盈 +{pnl_pct:.1f}%")

    # === BUY DECISIONS ===
    # Alpha picks from live signals: highest gap + volume = strongest momentum
    positions = pt.get_positions(account_id)  # Refresh after sells
    available_slots = 5 - len(positions)
    account = pt.get_account(account_id)
    cash_per_stock = account["cash"] * 0.18

    if available_slots > 0 and context["live_signals"]:
        # Pick top by gap * vol_ratio (momentum score)
        signals = sorted(context["live_signals"], key=lambda x: x.get("score", 0), reverse=True)
        held_codes = [p["code"] for p in positions]

        for sig in signals[:available_slots]:
            code = sig["code"]
            if code in held_codes:
                continue

            # Get current price
            prices = get_realtime_prices([code])
            buy_price = prices.get(code, sig.get("auction_price", 0))
            if not buy_price or buy_price < 5:
                continue

            # Alpha likes: gap > 3%, vol > 300x (in live scan terms)
            gap = sig.get("gap_pct", 0)
            if gap < 2:
                continue

            shares = int(cash_per_stock / buy_price / 100) * 100
            if shares < 100:
                continue

            analysis = _get_stock_analysis(code)
            target = analysis.get("target_price", buy_price * 1.08)
            stop = analysis.get("stop_price", buy_price * 0.97)

            pt.buy_stock(account_id, code, buy_price, shares, today,
                        "alpha_momentum_buy", target_price=target, stop_price=stop)
            results["buys"].append(f"{code} {sig.get('name','')} @ {buy_price:.2f} (gap +{gap:.1f}%)")
            _log_agent(agent_name, "BUY", f"{code} gap={gap:.1f}% target={target:.2f} stop={stop:.2f}")
            held_codes.append(code)

    _log_agent(agent_name, "SUMMARY", f"Sells: {len(results['sells'])}, Buys: {len(results['buys'])}")
    pt.take_snapshot(account_id, today)
    return results


# ============================================================
# AGENT BETA - 价值发现 (Value Discovery)
# ============================================================
# Style: Conservative, looks for undervalued + steady growth
# Hold: 5-10 days
# Logic: Buy stocks near MA20 support with low volatility
#        Patience, wait for value to be recognized

def agent_beta_decide(account_id: int) -> dict:
    """Agent Beta makes trading decisions."""
    agent_name = "Agent Beta"
    _log_agent(agent_name, "THINKING", "Looking for value opportunities near support...")

    context = _get_market_context()
    account = pt.get_account(account_id)
    positions = pt.get_positions(account_id)
    today = date.today().isoformat()

    pos_codes = [p["code"] for p in positions]
    live = get_realtime_prices(pos_codes) if pos_codes else {}

    results = {"sells": [], "buys": []}

    # === SELL DECISIONS ===
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    for pos in positions:
        price = live.get(pos["code"], pos["avg_cost"])
        pnl_pct = (price / pos["avg_cost"] - 1) * 100

        # Beta is patient but has clear rules
        days_held = conn.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE code = ? AND trade_date > ? AND trade_date <= ?",
            (pos["code"], pos["buy_date"], today)
        ).fetchone()[0]

        if pnl_pct < -5:  # Wider stop: -5%
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "beta_stop_loss")
            results["sells"].append(f"{pos['code']} {pos['name']} loss {pnl_pct:.1f}%")
            _log_agent(agent_name, "SELL", f"{pos['code']} 止损 {pnl_pct:.1f}%")
        elif pnl_pct > 12:  # Take profit at +12%
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "beta_take_profit")
            results["sells"].append(f"{pos['code']} {pos['name']} profit +{pnl_pct:.1f}%")
            _log_agent(agent_name, "SELL", f"{pos['code']} 止盈 +{pnl_pct:.1f}%")
        elif days_held >= 10:  # Time stop: 10 days
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "beta_time_exit")
            results["sells"].append(f"{pos['code']} {pos['name']} time exit (day {days_held})")
            _log_agent(agent_name, "SELL", f"{pos['code']} 时间到 day={days_held}")
    conn.close()

    # === BUY DECISIONS ===
    # Beta looks for: near MA20, not overbought, stable volume, large cap
    positions = pt.get_positions(account_id)
    available_slots = 5 - len(positions)
    account = pt.get_account(account_id)
    cash_per_stock = account["cash"] * 0.15

    if available_slots > 0:
        conn = sqlite3.connect(DATA_DIR / "quat_master.db")
        latest_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]

        # Find stocks near MA20 support with good fundamentals proxy
        candidates = pd.read_sql(
            """SELECT code, close, volume, pct_chg FROM daily_bars
               WHERE trade_date = ? AND close > 10 AND volume > 200000
               AND pct_chg > -1 AND pct_chg < 2""",
            conn, params=[latest_date]
        )
        conn.close()

        if not candidates.empty:
            # Analyze each candidate
            held_codes = [p["code"] for p in positions]
            scored = []

            for _, row in candidates.sample(min(50, len(candidates))).iterrows():
                if row["code"] in held_codes:
                    continue
                analysis = _get_stock_analysis(row["code"])
                if not analysis:
                    continue

                # Beta likes: close to MA20 (within 3%), above MA20, low recent volatility
                ma20_dist = abs(analysis["close"] - analysis["ma20"]) / analysis["ma20"] * 100
                if ma20_dist < 3 and analysis["above_ma20"] and analysis["vol_ratio"] < 1.5:
                    scored.append({**analysis, "ma20_dist": ma20_dist})

            # Sort by closest to MA20 (best support)
            scored.sort(key=lambda x: x["ma20_dist"])

            for pick in scored[:available_slots]:
                prices = get_realtime_prices([pick["code"]])
                buy_price = prices.get(pick["code"], pick["close"])
                shares = int(cash_per_stock / buy_price / 100) * 100
                if shares < 100:
                    continue

                pt.buy_stock(account_id, pick["code"], buy_price, shares, today,
                            "beta_value_buy",
                            target_price=pick["target_price"],
                            stop_price=pick["stop_price"])
                results["buys"].append(f"{pick['code']} {pick['name']} @ {buy_price:.2f} (near MA20)")
                _log_agent(agent_name, "BUY", f"{pick['code']} {pick['name']} dist_ma20={pick['ma20_dist']:.1f}%")
                held_codes.append(pick["code"])

    _log_agent(agent_name, "SUMMARY", f"Sells: {len(results['sells'])}, Buys: {len(results['buys'])}")
    pt.take_snapshot(account_id, today)
    return results


# ============================================================
# AGENT GAMMA - 趋势跟随 (Trend Follower)
# ============================================================
# Style: Balanced, follows medium-term trends
# Hold: 3-7 days
# Logic: Buy stocks breaking above MA5 with MA5 > MA20
#        Follow the trend until it breaks

def agent_gamma_decide(account_id: int) -> dict:
    """Agent Gamma makes trading decisions."""
    agent_name = "Agent Gamma"
    _log_agent(agent_name, "THINKING", "Scanning for trend alignment signals...")

    context = _get_market_context()
    account = pt.get_account(account_id)
    positions = pt.get_positions(account_id)
    today = date.today().isoformat()

    pos_codes = [p["code"] for p in positions]
    live = get_realtime_prices(pos_codes) if pos_codes else {}

    results = {"sells": [], "buys": []}

    # === SELL DECISIONS ===
    for pos in positions:
        price = live.get(pos["code"], pos["avg_cost"])
        pnl_pct = (price / pos["avg_cost"] - 1) * 100
        analysis = _get_stock_analysis(pos["code"])

        # Gamma sells when trend breaks: price falls below MA5
        if analysis and price < analysis["ma5"]:
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "gamma_trend_break")
            results["sells"].append(f"{pos['code']} {pos['name']} trend break (below MA5)")
            _log_agent(agent_name, "SELL", f"{pos['code']} 跌破MA5 price={price:.2f} ma5={analysis['ma5']:.2f}")
        elif pnl_pct < -6:  # Absolute stop
            pt.sell_stock(account_id, pos["code"], price, pos["shares"], today, "gamma_stop")
            results["sells"].append(f"{pos['code']} {pos['name']} stop {pnl_pct:.1f}%")
            _log_agent(agent_name, "SELL", f"{pos['code']} 硬止损 {pnl_pct:.1f}%")

    # === BUY DECISIONS ===
    # Gamma: buy stocks where MA5 > MA10 > MA20 (trend aligned) + today breaking above MA5
    positions = pt.get_positions(account_id)
    available_slots = 5 - len(positions)
    account = pt.get_account(account_id)
    cash_per_stock = account["cash"] * 0.16

    if available_slots > 0:
        conn = sqlite3.connect(DATA_DIR / "quat_master.db")
        latest_date = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]

        # Find trending stocks
        candidates = pd.read_sql(
            """SELECT code, close, volume, pct_chg FROM daily_bars
               WHERE trade_date = ? AND close > 5 AND volume > 100000
               AND pct_chg > 0.5 AND pct_chg < 6""",
            conn, params=[latest_date]
        )
        conn.close()

        if not candidates.empty:
            held_codes = [p["code"] for p in positions]
            scored = []

            for _, row in candidates.sample(min(60, len(candidates))).iterrows():
                if row["code"] in held_codes:
                    continue
                analysis = _get_stock_analysis(row["code"])
                if not analysis:
                    continue

                # Gamma likes: MA5 > MA10 > MA20 (perfect trend alignment)
                if (analysis["ma5"] > analysis["ma10"] > analysis["ma20"] and
                    analysis["above_ma20"] and
                    analysis["ret_5d"] > 0 and analysis["ret_5d"] < 15):
                    # Score: trend strength
                    trend_score = (analysis["ma5"] / analysis["ma20"] - 1) * 100
                    scored.append({**analysis, "trend_score": trend_score})

            scored.sort(key=lambda x: x["trend_score"], reverse=True)

            for pick in scored[:available_slots]:
                prices = get_realtime_prices([pick["code"]])
                buy_price = prices.get(pick["code"], pick["close"])
                shares = int(cash_per_stock / buy_price / 100) * 100
                if shares < 100:
                    continue

                pt.buy_stock(account_id, pick["code"], buy_price, shares, today,
                            "gamma_trend_buy",
                            target_price=pick["target_price"],
                            stop_price=pick["stop_price"])
                results["buys"].append(f"{pick['code']} {pick['name']} @ {buy_price:.2f} (trend +{pick['trend_score']:.1f}%)")
                _log_agent(agent_name, "BUY", f"{pick['code']} {pick['name']} trend_score={pick['trend_score']:.1f}")
                held_codes.append(pick["code"])

    _log_agent(agent_name, "SUMMARY", f"Sells: {len(results['sells'])}, Buys: {len(results['buys'])}")
    pt.take_snapshot(account_id, today)
    return results


# ============================================================
# ORCHESTRATOR - Runs all agents
# ============================================================

AGENT_ACCOUNTS = {
    "agent_alpha": 9,
    "agent_beta": 10,
    "agent_gamma": 11,
}

AGENT_FUNCTIONS = {
    "agent_alpha": agent_alpha_decide,
    "agent_beta": agent_beta_decide,
    "agent_gamma": agent_gamma_decide,
}


def run_all_agents():
    """Run all 3 agents. Called at 9:30 and 14:45."""
    logger.info("[Agents] Running all AI agents...")
    results = {}

    for agent_key, account_id in AGENT_ACCOUNTS.items():
        fn = AGENT_FUNCTIONS[agent_key]
        try:
            result = fn(account_id)
            results[agent_key] = result
            logger.info(f"  {agent_key}: buys={len(result['buys'])}, sells={len(result['sells'])}")
        except Exception as e:
            logger.error(f"  {agent_key} failed: {e}")
            results[agent_key] = {"error": str(e)}

    return results


def agents_review():
    """Post-market review. Called at 15:30."""
    logger.info("[Agents] Post-market review...")
    today = date.today().isoformat()

    for agent_key, account_id in AGENT_ACCOUNTS.items():
        account = pt.get_account(account_id)
        positions = pt.get_positions(account_id)
        pos_codes = [p["code"] for p in positions]
        live = get_realtime_prices(pos_codes) if pos_codes else {}

        nav = account["cash"]
        for pos in positions:
            price = live.get(pos["code"], pos["avg_cost"])
            nav += price * pos["shares"]

        pnl = nav - account["initial_cash"]
        pnl_pct = (nav / account["initial_cash"] - 1) * 100

        agent_name = agent_key.replace("_", " ").title()
        _log_agent(agent_name, "REVIEW", f"NAV=¥{nav:,.0f} PnL={pnl:+,.0f} ({pnl_pct:+.2f}%) Positions={len(positions)}")

        for pos in positions:
            price = live.get(pos["code"], pos["avg_cost"])
            pos_pnl = (price / pos["avg_cost"] - 1) * 100
            _log_agent(agent_name, "HOLDING", f"{pos['code']} {pos['name']} cost={pos['avg_cost']:.2f} now={price:.2f} ({pos_pnl:+.1f}%)")

        pt.take_snapshot(account_id, today)
