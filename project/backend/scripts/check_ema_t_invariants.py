"""Invariant checks for the EMA T strategy state machine.

These checks are intentionally small and deterministic. They do not fetch market
data or mutate the production paper-trading database.
"""

from __future__ import annotations

import json
import importlib.util
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import types
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.strategy import ema_t_trader as ema_t


def _bar(price: float, dt: str = "2026-06-26 10:00:00") -> dict:
    ema = 100.0
    return {
        "code": "603283",
        "date": dt[:10],
        "time": dt[11:19],
        "datetime": dt,
        "open": price,
        "close": price,
        "high": price,
        "low": price,
        "volume": 1,
        "ema": ema,
        "upper": ema * 1.03,
        "lower": ema * 0.97,
    }


def _event_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE stocks (code TEXT PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO stocks (code, name) VALUES ('603283', '赛腾股份')")
    conn.execute(
        """CREATE TABLE ema_t_states (
               account_id INTEGER NOT NULL,
               code TEXT NOT NULL,
               phase TEXT NOT NULL DEFAULT 'neutral',
               high_cross_count INTEGER NOT NULL DEFAULT 0,
               low_cross_count INTEGER NOT NULL DEFAULT 0,
               last_zone TEXT,
               opened_side TEXT,
               opened_cycle_id INTEGER,
               opened_price REAL,
               opened_datetime TEXT,
               last_bar_datetime TEXT,
               last_quote_datetime TEXT,
               last_quote_price REAL,
               last_quote_source TEXT,
               updated_at TEXT NOT NULL,
               PRIMARY KEY (account_id, code)
           )"""
    )
    conn.execute(
        """CREATE TABLE ema_t_daily_limits (
               account_id INTEGER NOT NULL,
               trade_date TEXT NOT NULL,
               opened_cycles INTEGER NOT NULL DEFAULT 0,
               completed_cycles INTEGER NOT NULL DEFAULT 0,
               orders INTEGER NOT NULL DEFAULT 0,
               PRIMARY KEY (account_id, trade_date)
           )"""
    )
    conn.execute(
        """CREATE TABLE ema_t_cycles (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               account_id INTEGER NOT NULL,
               code TEXT NOT NULL,
               name TEXT,
               side TEXT NOT NULL,
               shares INTEGER NOT NULL,
               open_price REAL NOT NULL,
               open_datetime TEXT NOT NULL,
               close_price REAL,
               close_datetime TEXT,
               gross_pnl REAL,
               status TEXT NOT NULL DEFAULT 'open',
               open_reason TEXT,
               close_reason TEXT,
               created_at TEXT NOT NULL,
               updated_at TEXT NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE ema_t_order_events (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               account_id INTEGER NOT NULL,
               code TEXT NOT NULL,
               signal TEXT NOT NULL,
               direction TEXT NOT NULL,
               shares INTEGER NOT NULL,
               price REAL NOT NULL,
               trade_datetime TEXT NOT NULL,
               ema REAL,
               upper REAL,
               lower REAL,
               phase_before TEXT,
               phase_after TEXT,
               status TEXT NOT NULL,
               adapter TEXT NOT NULL DEFAULT 'paper',
               client_order_id TEXT,
               reason TEXT,
               error TEXT,
               response_json TEXT,
               cycle_id INTEGER,
               created_at TEXT NOT NULL
           )"""
    )
    return conn


def check_high_sell_then_wait_rebuy() -> None:
    params = ema_t.params_from_dict({"codes": ["603283"], "required_crosses": 2, "threshold_pct": 3})
    state = ema_t._empty_state(1, "603283")
    limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}

    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 10:00:00"), params, limit) is None
    assert state["high_cross_count"] == 1
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 10:01:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 10:02:00"), params, limit) == "sell_high"

    state.update({"phase": "wait_rebuy", "opened_side": "high_sell", "opened_cycle_id": 1})
    assert ema_t._evaluate_signal(state, _bar(105, "2026-06-26 10:03:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 10:04:00"), params, limit) == "rebuy_avg"


def check_low_buy_then_wait_resell() -> None:
    params = ema_t.params_from_dict({"codes": ["603283"], "required_crosses": 2, "threshold_pct": 3})
    state = ema_t._empty_state(1, "603283")
    limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}

    assert ema_t._evaluate_signal(state, _bar(96, "2026-06-26 10:00:00"), params, limit) is None
    assert state["low_cross_count"] == 1
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 10:01:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(96, "2026-06-26 10:02:00"), params, limit) == "buy_low"

    state.update({"phase": "wait_resell", "opened_side": "low_buy", "opened_cycle_id": 1})
    assert ema_t._evaluate_signal(state, _bar(95, "2026-06-26 10:03:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 10:04:00"), params, limit) == "resell_avg"


def check_daily_open_limit() -> None:
    params = ema_t.params_from_dict({"codes": ["603283"], "required_crosses": 2, "max_daily_t": 5})
    state = ema_t._empty_state(1, "603283")
    limit = {"opened_cycles": 5, "completed_cycles": 0, "orders": 0}

    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 10:00:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 10:01:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 10:02:00"), params, limit) is None


def check_entry_filter_blocks_only_opening_legs() -> None:
    params = ema_t.params_from_dict({
        "codes": ["603283"],
        "required_crosses": 2,
        "threshold_pct": 3,
        "entry_wait_minutes": 10,
    })
    limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
    state = ema_t._empty_state(1, "603283")

    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 09:31:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 09:32:00"), params, limit) is None
    assert ema_t._evaluate_signal(state, _bar(104, "2026-06-26 09:33:00"), params, limit) is None
    assert state["phase"] == "neutral"

    state.update({"phase": "wait_rebuy", "opened_side": "high_sell", "opened_cycle_id": 1})
    assert ema_t._evaluate_signal(state, _bar(100, "2026-06-26 09:34:00"), params, limit) == "rebuy_avg"


def check_rejected_live_order_does_not_advance_phase() -> None:
    params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker"})
    state = ema_t._empty_state(1, "603283")
    state["high_cross_count"] = 2
    limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
    conn = _event_conn()
    try:
        result = ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        event = conn.execute(
            "SELECT status, adapter, phase_before, phase_after, client_order_id FROM ema_t_order_events"
        ).fetchone()
    finally:
        conn.close()

    assert result["success"] is False
    assert "Live trading disabled" in result["error"]
    assert state["phase"] == "neutral"
    assert state["high_cross_count"] == 0
    assert limit["opened_cycles"] == 0
    assert event["status"] == "failed"
    assert event["adapter"] == "broker"
    assert event["phase_before"] == "neutral"
    assert event["phase_after"] == "neutral"
    assert event["client_order_id"] == result["client_order_id"]
    assert event["client_order_id"].startswith("EMAT-1-603283-sell_high-sell-")


def check_live_accepted_unfilled_order_does_not_advance_cycle() -> None:
    script = """
import json
import sys

payload = json.loads(sys.stdin.read())
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-PENDING",
    "client_order_id": payload["client_order_id"],
    "filled": False,
    "filled_shares": 0,
    "order_status": "accepted",
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        result = ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        event = conn.execute(
            "SELECT status, adapter, phase_before, phase_after, client_order_id FROM ema_t_order_events"
        ).fetchone()
        cycle_count = conn.execute("SELECT COUNT(*) FROM ema_t_cycles").fetchone()[0]
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is True
    assert result["accepted"] is True
    assert result["filled"] is False
    assert result["filled_shares"] == 0
    assert result["cycle_effective"] is False
    assert result["order_status"] == "accepted"
    assert state["phase"] == "neutral"
    assert state["high_cross_count"] == 0
    assert limit["opened_cycles"] == 0
    assert limit["orders"] == 0
    assert cycle_count == 0
    assert event["status"] == "pending"
    assert event["adapter"] == "broker"
    assert event["phase_before"] == "neutral"
    assert event["phase_after"] == "neutral"
    assert event["client_order_id"] == result["client_order_id"]


def check_live_pending_order_blocks_duplicate_submit() -> None:
    script = """
import json
import os
import sys
from pathlib import Path

payload = json.loads(sys.stdin.read())
Path(os.environ["EMA_T_TEST_CALL_LOG"]).open("a", encoding="utf-8").write(payload["client_order_id"] + "\\n")
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-PENDING",
    "client_order_id": payload["client_order_id"],
    "filled": False,
    "filled_shares": 0,
    "order_status": "accepted",
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
        "EMA_T_TEST_CALL_LOG": os.environ.get("EMA_T_TEST_CALL_LOG"),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    with tempfile.NamedTemporaryFile("w", delete=False) as handle:
        log_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        os.environ["EMA_T_TEST_CALL_LOG"] = log_path
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        first = ema_t._execute_signal(conn, 1, state, _bar(104, "2026-06-26 10:00:00"), "sell_high", params, limit)
        state["high_cross_count"] = 2
        second = ema_t._execute_signal(conn, 1, state, _bar(104, "2026-06-26 10:00:05"), "sell_high", params, limit)
        event_count = conn.execute("SELECT COUNT(*) FROM ema_t_order_events").fetchone()[0]
        call_lines = Path(log_path).read_text(encoding="utf-8").splitlines()
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(script_path).unlink(missing_ok=True)
        Path(log_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert first["success"] is True
    assert first["accepted"] is True
    assert first["cycle_effective"] is False
    assert second["success"] is False
    assert second["accepted"] is False
    assert second["order_status"] == "blocked_pending_order"
    assert second["pending_order"]["client_order_id"] == first["client_order_id"]
    assert state["phase"] == "neutral"
    assert state["high_cross_count"] == 0
    assert limit["opened_cycles"] == 0
    assert limit["orders"] == 0
    assert event_count == 1
    assert call_lines == [first["client_order_id"]]


def check_live_filled_order_advances_cycle() -> None:
    script = """
import json
import sys

payload = json.loads(sys.stdin.read())
intent = payload["intent"]
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-FILLED",
    "client_order_id": payload["client_order_id"],
    "filled": True,
    "filled_shares": intent["shares"],
    "order_status": "filled",
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        result = ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        event = conn.execute(
            "SELECT status, adapter, phase_before, phase_after, client_order_id, cycle_id FROM ema_t_order_events"
        ).fetchone()
        cycle_count = conn.execute("SELECT COUNT(*) FROM ema_t_cycles WHERE status = 'open'").fetchone()[0]
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is True
    assert result["accepted"] is True
    assert result["filled"] is True
    assert result["filled_shares"] == 100
    assert result["cycle_effective"] is True
    assert result["order_status"] == "filled"
    assert state["phase"] == "wait_rebuy"
    assert state["opened_side"] == "high_sell"
    assert limit["opened_cycles"] == 1
    assert limit["orders"] == 1
    assert cycle_count == 1
    assert event["status"] == "success"
    assert event["adapter"] == "broker"
    assert event["phase_before"] == "neutral"
    assert event["phase_after"] == "wait_rebuy"
    assert event["client_order_id"] == result["client_order_id"]
    assert event["cycle_id"] is not None


def check_broker_order_status_reconcile_filled_opening_cycle() -> None:
    order_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-PENDING-FILL",
    "client_order_id": payload["client_order_id"],
    "filled": False,
    "filled_shares": 0,
    "order_status": "accepted",
}))
"""
    status_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
order = payload["pending_orders"][0]
assert payload["schema"] == "ema_t_broker_order_status.v1"
print(json.dumps({
    "success": True,
    "statuses": [{
        "client_order_id": order["client_order_id"],
        "broker_order_id": order["broker_order_id"],
        "order_status": "filled",
        "filled": True,
        "filled_shares": order["shares"],
        "avg_fill_price": order["price"] + 0.01,
        "filled_at": "2026-06-26 10:00:06",
    }],
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.BROKER_ORDER_STATUS_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_STATUS_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(order_script)
        order_script_path = handle.name
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(status_script)
        status_script_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {order_script_path}"
        os.environ[ema_t.BROKER_ORDER_STATUS_CMD_ENV] = f"{sys.executable} {status_script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        first = ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        result = ema_t._reconcile_pending_live_orders_with_conn(conn, 1, "broker", codes=["603283"])
        event = conn.execute("SELECT status, phase_after, cycle_id, price FROM ema_t_order_events").fetchone()
        cycle = conn.execute("SELECT side, shares, open_price, status FROM ema_t_cycles").fetchone()
        saved_state = conn.execute("SELECT phase, opened_side, opened_cycle_id FROM ema_t_states WHERE account_id = 1 AND code = '603283'").fetchone()
        saved_limit = conn.execute("SELECT opened_cycles, completed_cycles, orders FROM ema_t_daily_limits WHERE account_id = 1 AND trade_date = '2026-06-26'").fetchone()
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(order_script_path).unlink(missing_ok=True)
        Path(status_script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert first["success"] is True
    assert first["cycle_effective"] is False
    assert result["success"] is True
    assert result["applied"] == 1
    assert result["results"][0]["cycle_effective"] is True
    assert event["status"] == "success"
    assert event["phase_after"] == "wait_rebuy"
    assert event["cycle_id"] is not None
    assert round(float(event["price"]), 2) == 104.01
    assert cycle["side"] == "high_sell"
    assert cycle["shares"] == 100
    assert round(float(cycle["open_price"]), 2) == 104.01
    assert cycle["status"] == "open"
    assert saved_state["phase"] == "wait_rebuy"
    assert saved_state["opened_side"] == "high_sell"
    assert saved_state["opened_cycle_id"] == event["cycle_id"]
    assert tuple(saved_limit) == (1, 0, 1)


def check_broker_order_status_reconcile_rejected_order() -> None:
    order_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-PENDING-REJECT",
    "client_order_id": payload["client_order_id"],
    "filled": False,
    "filled_shares": 0,
    "order_status": "accepted",
}))
"""
    status_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
order = payload["pending_orders"][0]
print(json.dumps({
    "success": True,
    "statuses": [{
        "client_order_id": order["client_order_id"],
        "broker_order_id": order["broker_order_id"],
        "order_status": "rejected",
        "filled": False,
        "filled_shares": 0,
        "error": "sim reject",
    }],
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.BROKER_ORDER_STATUS_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_STATUS_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(order_script)
        order_script_path = handle.name
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(status_script)
        status_script_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {order_script_path}"
        os.environ[ema_t.BROKER_ORDER_STATUS_CMD_ENV] = f"{sys.executable} {status_script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        result = ema_t._reconcile_pending_live_orders_with_conn(conn, 1, "broker", codes=["603283"])
        event = conn.execute("SELECT status, error FROM ema_t_order_events").fetchone()
        cycle_count = conn.execute("SELECT COUNT(*) FROM ema_t_cycles").fetchone()[0]
        pending_count = len(ema_t._pending_live_orders(conn, 1, "broker", codes=["603283"]))
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(order_script_path).unlink(missing_ok=True)
        Path(status_script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is True
    assert result["applied"] == 1
    assert result["results"][0]["final_status"] == "failed"
    assert event["status"] == "failed"
    assert event["error"] == "sim reject"
    assert cycle_count == 0
    assert pending_count == 0


def check_broker_order_status_reconcile_partial_stays_pending() -> None:
    order_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
print(json.dumps({
    "success": True,
    "accepted": True,
    "broker_order_id": "SIM-PENDING-PARTIAL",
    "client_order_id": payload["client_order_id"],
    "filled": False,
    "filled_shares": 0,
    "order_status": "accepted",
}))
"""
    status_script = """
import json
import sys

payload = json.loads(sys.stdin.read())
order = payload["pending_orders"][0]
print(json.dumps({
    "success": True,
    "statuses": [{
        "client_order_id": order["client_order_id"],
        "broker_order_id": order["broker_order_id"],
        "order_status": "partial_filled",
        "filled": False,
        "filled_shares": 50,
        "avg_fill_price": order["price"],
    }],
}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.BROKER_ORDER_STATUS_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_STATUS_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(order_script)
        order_script_path = handle.name
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(status_script)
        status_script_path = handle.name

    conn = _event_conn()
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {order_script_path}"
        os.environ[ema_t.BROKER_ORDER_STATUS_CMD_ENV] = f"{sys.executable} {status_script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}

        params = ema_t.params_from_dict({"codes": ["603283"], "execution_adapter": "broker", "t_lot": 100})
        state = ema_t._empty_state(1, "603283")
        state["high_cross_count"] = 2
        limit = {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}
        ema_t._execute_signal(conn, 1, state, _bar(104), "sell_high", params, limit)
        result = ema_t._reconcile_pending_live_orders_with_conn(conn, 1, "broker", codes=["603283"])
        event = conn.execute("SELECT status, response_json FROM ema_t_order_events").fetchone()
        cycle_count = conn.execute("SELECT COUNT(*) FROM ema_t_cycles").fetchone()[0]
        pending_count = len(ema_t._pending_live_orders(conn, 1, "broker", codes=["603283"]))
    finally:
        ema_t.runtime_advice = old_runtime_advice
        conn.close()
        Path(order_script_path).unlink(missing_ok=True)
        Path(status_script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    response_json = json.loads(event["response_json"])
    assert result["success"] is True
    assert result["applied"] == 0
    assert result["results"][0]["final_status"] == "pending"
    assert event["status"] == "pending"
    assert response_json["order_status"] == "partial_filled"
    assert response_json["filled_shares"] == 50
    assert cycle_count == 0
    assert pending_count == 1


def check_broker_bridge_command_contract() -> None:
    script = """
import json
import sys

payload = json.loads(sys.stdin.read())
intent = payload["intent"]
assert payload["schema"] == "ema_t_order_intent.v1"
assert payload["strategy"] == "ema_t"
assert payload["risk"]["passed"] is True
assert "available_sellable_position" in payload["risk"]["broker_required_checks"]
assert payload["client_order_id"].startswith("EMAT-1-603283-sell_high-sell-")
assert intent["code"] == "603283"
print(json.dumps({"success": True, "accepted": True, "broker_order_id": "SIM-1", "client_order_id": payload["client_order_id"]}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        intent = ema_t.EmaTOrderIntent(
            code="603283",
            signal="sell_high",
            direction="sell",
            price=72.09,
            shares=100,
            trade_date="2026-06-26",
            trade_time="10:00:00",
            reason="test",
        )
        status = ema_t.execution_adapter_status("broker")
        result = ema_t._submit_live_broker_order(intent, "broker", account_id=1, enforce_runtime_guard=False)
    finally:
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert status["ready"] is True
    assert status["status"] == "ready"
    assert result["success"] is True
    assert result["accepted"] is True
    assert result["broker_order_id"] == "SIM-1"
    assert result["client_order_id"].startswith("EMAT-1-603283-sell_high-sell-")
    assert result["risk"]["passed"] is True
    assert result["broker_response"]["success"] is True


def check_http_bridge_forwards_quote_payload() -> None:
    calls: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            calls.append(
                {
                    "path": self.path,
                    "payload": payload,
                    "authorization": self.headers.get("Authorization"),
                }
            )
            body = json.dumps(
                {
                    "success": True,
                    "quotes": [
                        {
                            "code": "603283",
                            "name": "赛腾股份",
                            "price": 72.09,
                            "datetime": "2026-06-26 10:00:05",
                            "source": "http_bridge_test",
                        }
                    ],
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    script_path = Path(__file__).resolve().parent / "ema_t_http_bridge.py"
    env = os.environ.copy()
    env["EMA_T_HTTP_BRIDGE_BASE_URL"] = f"http://127.0.0.1:{server.server_port}"
    env["EMA_T_HTTP_BRIDGE_TOKEN"] = "secret-token"
    env["EMA_T_HTTP_BRIDGE_TIMEOUT_SECONDS"] = "2"
    payload = {
        "schema": "ema_t_quote_request.v1",
        "strategy": "ema_t",
        "provider": "bridge",
        "codes": ["603283"],
    }
    try:
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
            env=env,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert proc.returncode == 0, proc.stderr or proc.stdout
    response = json.loads(proc.stdout)
    assert response["success"] is True
    assert response["bridge"] == "ema_t_http_bridge"
    assert response["quotes"][0]["code"] == "603283"
    assert calls[0]["path"] == "/quotes"
    assert calls[0]["payload"]["schema"] == "ema_t_quote_request.v1"
    assert calls[0]["authorization"] == "Bearer secret-token"


def check_http_gateway_sim_exercises_all_bridge_routes() -> None:
    scripts_dir = Path(__file__).resolve().parent
    gateway_script = scripts_dir / "ema_t_http_gateway_sim.py"
    bridge_script = scripts_dir / "ema_t_http_bridge.py"
    gateway_env = os.environ.copy()
    gateway_env["EMA_T_HTTP_GATEWAY_TOKEN"] = "gateway-token"
    gateway_env["EMA_T_HTTP_GATEWAY_STATUS_MODE"] = "filled"
    proc = subprocess.Popen(
        [sys.executable, str(gateway_script), "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=gateway_env,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        ready = json.loads(ready_line)
        assert ready["success"] is True
        base_url = ready["base_url"]
        bridge_env = os.environ.copy()
        bridge_env["EMA_T_HTTP_BRIDGE_BASE_URL"] = base_url
        bridge_env["EMA_T_HTTP_BRIDGE_TOKEN"] = "gateway-token"
        bridge_env["EMA_T_HTTP_BRIDGE_TIMEOUT_SECONDS"] = "2"

        def run_bridge(payload: dict) -> dict:
            result = subprocess.run(
                [sys.executable, str(bridge_script)],
                input=json.dumps(payload, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
                env=bridge_env,
            )
            assert result.returncode == 0, result.stderr or result.stdout
            return json.loads(result.stdout)

        quote = run_bridge({"schema": "ema_t_quote_request.v1", "strategy": "ema_t", "codes": ["603283"]})
        preflight = run_bridge({"schema": "ema_t_broker_preflight.v1", "strategy": "ema_t", "checks": {"dry_run_only": True}})
        account = run_bridge({
            "schema": "ema_t_broker_account_snapshot.v1",
            "strategy": "ema_t",
            "codes": ["603283"],
            "requirements": {"base_shares_per_code": 500, "t_lot": 100},
        })
        order = run_bridge({
            "schema": "ema_t_order_intent.v1",
            "strategy": "ema_t",
            "client_order_id": "EMAT-test-http",
            "risk": {"passed": True},
            "intent": {
                "code": "603283",
                "signal": "sell_high",
                "direction": "sell",
                "shares": 100,
                "price": 72.09,
            },
        })
        status = run_bridge({
            "schema": "ema_t_broker_order_status.v1",
            "strategy": "ema_t",
            "pending_orders": [
                {
                    "event_id": 1,
                    "client_order_id": "EMAT-test-http",
                    "broker_order_id": order["broker_order_id"],
                    "shares": 100,
                    "price": 72.09,
                }
            ],
        })
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)

    assert quote["success"] is True
    assert quote["quotes"][0]["source"] == "http_gateway_sim"
    assert preflight["success"] is True
    assert preflight["mode"] == "preflight"
    assert account["positions"][0]["shares"] == 500
    assert order["success"] is True
    assert order["filled"] is True
    assert status["statuses"][0]["order_status"] == "filled"
    assert status["statuses"][0]["filled_shares"] == 100


def check_quote_feed_server_serves_pushed_quotes_through_http_bridge() -> None:
    scripts_dir = Path(__file__).resolve().parent
    feed_script = scripts_dir / "ema_t_quote_feed_server.py"
    bridge_script = scripts_dir / "ema_t_http_bridge.py"
    feed_env = os.environ.copy()
    feed_env["EMA_T_QUOTE_FEED_TOKEN"] = "feed-token"
    with tempfile.TemporaryDirectory() as tmp_dir:
        snapshot_path = Path(tmp_dir) / "quotes.json"
        proc = subprocess.Popen(
            [sys.executable, str(feed_script), "--port", "0", "--snapshot-path", str(snapshot_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=feed_env,
        )
        try:
            assert proc.stdout is not None
            ready = json.loads(proc.stdout.readline().strip())
            assert ready["success"] is True
            base_url = ready["base_url"]

            push_payload = {
                "schema": "ema_t_quote_feed_push.v1",
                "quotes": [
                    {
                        "code": "603283",
                        "name": "赛腾股份",
                        "price": 72.09,
                        "datetime": "2026-06-26 10:00:05",
                        "source": "tradeview_companion_test",
                    }
                ],
            }
            body = json.dumps(push_payload, ensure_ascii=False).encode("utf-8")
            request = urllib.request.Request(
                f"{base_url}/push",
                data=body,
                method="POST",
                headers={
                    "Authorization": "Bearer feed-token",
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                pushed = json.loads(response.read().decode("utf-8"))
            assert pushed["success"] is True
            assert pushed["stored"] == 1
            assert snapshot_path.exists()

            bridge_env = os.environ.copy()
            bridge_env["EMA_T_HTTP_BRIDGE_BASE_URL"] = base_url
            bridge_env["EMA_T_HTTP_BRIDGE_TOKEN"] = "feed-token"
            bridge_env["EMA_T_HTTP_BRIDGE_TIMEOUT_SECONDS"] = "2"
            bridge_payload = {
                "schema": "ema_t_quote_request.v1",
                "strategy": "ema_t",
                "provider": "bridge",
                "codes": ["603283", "600667"],
            }
            result = subprocess.run(
                [sys.executable, str(bridge_script)],
                input=json.dumps(bridge_payload, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
                env=bridge_env,
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    assert result.returncode == 0, result.stderr or result.stdout
    bridge_response = json.loads(result.stdout)
    assert bridge_response["success"] is True
    assert bridge_response["bridge"] == "ema_t_http_bridge"
    assert bridge_response["mode"] == "quote_feed"
    assert bridge_response["missing_codes"] == ["600667"]
    assert bridge_response["quotes"][0]["code"] == "603283"
    assert bridge_response["quotes"][0]["source"] == "tradeview_companion_test"


def check_quote_feed_publisher_replays_file_snapshot() -> None:
    scripts_dir = Path(__file__).resolve().parent
    feed_script = scripts_dir / "ema_t_quote_feed_server.py"
    publisher_script = scripts_dir / "ema_t_quote_feed_publisher.py"
    with tempfile.TemporaryDirectory() as tmp_dir:
        source_snapshot = Path(tmp_dir) / "source_quotes.json"
        feed_snapshot = Path(tmp_dir) / "feed_quotes.json"
        source_snapshot.write_text(
            json.dumps(
                {
                    "quotes": [
                        {
                            "code": "603283",
                            "name": "赛腾股份",
                            "price": 72.09,
                            "datetime": "2026-06-26 10:00:05",
                            "source": "tradeview_file_test",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = subprocess.Popen(
            [sys.executable, str(feed_script), "--port", "0", "--snapshot-path", str(feed_snapshot)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None
            ready = json.loads(proc.stdout.readline().strip())
            base_url = ready["base_url"]
            publish = subprocess.run(
                [
                    sys.executable,
                    str(publisher_script),
                    "--provider",
                    "file",
                    "--snapshot-path",
                    str(source_snapshot),
                    "--codes",
                    "603283,600667",
                    "--feed-url",
                    f"{base_url}/push",
                    "--iterations",
                    "1",
                    "--interval-seconds",
                    "0",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            request = urllib.request.Request(f"{base_url}/snapshot?codes=603283,600667")
            with urllib.request.urlopen(request, timeout=5) as response:
                snapshot = json.loads(response.read().decode("utf-8"))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    assert publish.returncode == 0, publish.stderr or publish.stdout
    publish_result = json.loads(publish.stdout.strip().splitlines()[-1])
    assert publish_result["success"] is True
    assert publish_result["provider"] == "file"
    assert publish_result["quotes"] == 1
    assert publish_result["push"]["stored"] == 1
    assert snapshot["success"] is True
    assert snapshot["quote_count"] == 1
    assert snapshot["quotes"][0]["code"] == "603283"
    assert snapshot["quotes"][0]["source"] == "tradeview_file_test"


def check_quote_feed_publisher_replays_xtquant_stub_ticks() -> None:
    scripts_dir = Path(__file__).resolve().parent
    feed_script = scripts_dir / "ema_t_quote_feed_server.py"
    publisher_script = scripts_dir / "ema_t_quote_feed_publisher.py"
    with tempfile.TemporaryDirectory() as tmp_dir:
        feed_snapshot = Path(tmp_dir) / "feed_quotes.json"
        proc = subprocess.Popen(
            [sys.executable, str(feed_script), "--port", "0", "--snapshot-path", str(feed_snapshot)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None
            ready = json.loads(proc.stdout.readline().strip())
            base_url = ready["base_url"]
            env = os.environ.copy()
            env["EMA_T_XTQUANT_STUB_QUOTES_JSON"] = json.dumps(
                {
                    "quotes": {
                        "603283": {"code": "603283", "lastPrice": 72.09, "time": "20260626131005", "stockName": "赛腾股份"},
                        "600667": {"symbol": "600667.SH", "price": 8.88, "datetime": "2026-06-26 13:10:06", "name": "太极实业"},
                    }
                },
                ensure_ascii=False,
            )
            publish = subprocess.run(
                [
                    sys.executable,
                    str(publisher_script),
                    "--provider",
                    "xtquant",
                    "--codes",
                    "603283,600667",
                    "--feed-url",
                    f"{base_url}/push",
                    "--iterations",
                    "1",
                    "--interval-seconds",
                    "0",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                env=env,
            )
            request = urllib.request.Request(f"{base_url}/snapshot?codes=603283,600667")
            with urllib.request.urlopen(request, timeout=5) as response:
                snapshot = json.loads(response.read().decode("utf-8"))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    assert publish.returncode == 0, publish.stderr or publish.stdout
    publish_result = json.loads(publish.stdout.strip().splitlines()[-1])
    assert publish_result["success"] is True
    assert publish_result["provider"] == "xtquant"
    assert publish_result["quotes"] == 2
    assert publish_result["push"]["stored"] == 2
    assert snapshot["success"] is True
    assert snapshot["quote_count"] == 2
    quotes = {item["code"]: item for item in snapshot["quotes"]}
    assert quotes["603283"]["datetime"] == "2026-06-26 13:10:05"
    assert quotes["603283"]["source"] == "xtquant_qmt_quote_feed_publisher"
    assert quotes["600667"]["datetime"] == "2026-06-26 13:10:06"


def check_quote_feed_status_reports_coverage() -> None:
    scripts_dir = Path(__file__).resolve().parent
    feed_script = scripts_dir / "ema_t_quote_feed_server.py"
    old_env = {
        ema_t.QUOTE_FEED_BASE_URL_ENV: os.environ.get(ema_t.QUOTE_FEED_BASE_URL_ENV),
        ema_t.HTTP_BRIDGE_BASE_URL_ENV: os.environ.get(ema_t.HTTP_BRIDGE_BASE_URL_ENV),
        ema_t.QUOTE_FEED_HEALTH_URL_ENV: os.environ.get(ema_t.QUOTE_FEED_HEALTH_URL_ENV),
        ema_t.QUOTE_FEED_SNAPSHOT_URL_ENV: os.environ.get(ema_t.QUOTE_FEED_SNAPSHOT_URL_ENV),
    }
    proc = subprocess.Popen(
        [sys.executable, str(feed_script), "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline().strip())
        base_url = ready["base_url"]
        os.environ[ema_t.QUOTE_FEED_BASE_URL_ENV] = base_url
        os.environ.pop(ema_t.HTTP_BRIDGE_BASE_URL_ENV, None)
        os.environ.pop(ema_t.QUOTE_FEED_HEALTH_URL_ENV, None)
        os.environ.pop(ema_t.QUOTE_FEED_SNAPSHOT_URL_ENV, None)

        def push(quotes: list[dict]) -> None:
            request = urllib.request.Request(
                f"{base_url}/push",
                data=json.dumps({"quotes": quotes}, ensure_ascii=False).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                assert json.loads(response.read().decode("utf-8"))["success"] is True

        push([{"code": "603283", "price": 72.09, "datetime": "2026-06-26 10:00:05"}])
        partial = ema_t.quote_feed_status(["603283", "600667"])
        push([{"code": "600667", "price": 8.88, "datetime": "2026-06-26 10:00:06"}])
        ready_status = ema_t.quote_feed_status(["603283", "600667"])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert partial["configured"] is True
    assert partial["ready"] is False
    assert partial["status"] == "partial"
    assert partial["quote_count"] == 1
    assert partial["missing_codes"] == ["600667"]
    assert ready_status["ready"] is True
    assert ready_status["status"] == "ready"
    assert ready_status["quote_count"] == 2
    assert ready_status["missing_codes"] == []
    assert ready_status["publisher_alive"] is True
    assert isinstance(ready_status["last_push_age_seconds"], int)
    assert ready_status["last_push_age_seconds"] <= 15
    assert ready_status["max_age_seconds"] is not None
    assert ready_status["latest_quote_datetime"] is not None


def check_live_evidence_monitor_summarizes_api_status() -> None:
    script_path = Path(__file__).resolve().parent / "ema_t_live_evidence_monitor.py"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            payloads = {
                "/api/ema-t/quote-feed/status": {
                    "success": True,
                    "ready": True,
                    "quote_count": 2,
                    "expected_codes": 2,
                    "publisher_alive": True,
                    "last_push_age_seconds": 2,
                    "quote_data_status": "fresh",
                    "max_age_seconds": 3,
                    "latest_quote_datetime": "2026-06-26 13:00:05",
                },
                "/api/ema-t/quote-provider/preflight": {"success": True, "ready": True, "status": "pass"},
                "/api/ema-t/realtime-diagnostics": {
                    "success": True,
                    "ready": True,
                    "status": "ready",
                    "summary": {"quote_fresh_rate": 100.0, "quote_update_rate": 100.0},
                },
                "/api/ema-t/session-acceptance": {
                    "success": True,
                    "ready": True,
                    "status": "ready",
                    "summary": {"scan_runs": 60, "min_required_runs": 57},
                },
                "/api/ema-t/live-admission": {
                    "success": True,
                    "allowed": False,
                    "status": "block",
                    "action": "trade_blocked",
                },
            }
            body = json.dumps(payloads.get(path, {"success": False, "error": path}), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with tempfile.TemporaryDirectory() as tmp_dir:
        output_path = Path(tmp_dir) / "evidence.jsonl"
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script_path),
                    "--api-base",
                    f"http://127.0.0.1:{server.server_port}",
                    "--samples",
                    "1",
                    "--interval-seconds",
                    "0",
                    "--output",
                    str(output_path),
                    "--require-ready",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        assert proc.returncode == 0, proc.stderr or proc.stdout
        assert output_path.exists()
        summary = json.loads(output_path.with_suffix(output_path.suffix + ".summary.json").read_text(encoding="utf-8"))
    assert summary["samples"] == 1
    assert summary["ready"] is True
    assert summary["latest"]["publisher_alive"] is True
    assert summary["latest"]["session_ready"] is True
    assert summary["latest"]["quote_data_status"] == "fresh"


def check_live_evidence_status_reads_latest_artifact() -> None:
    old_data_dir = ema_t.DATA_DIR
    with tempfile.TemporaryDirectory() as tmp_dir:
        try:
            ema_t.DATA_DIR = Path(tmp_dir)
            sample = {
                "sample_at": "2026-06-26T13:00:05+08:00",
                "compact": {
                    "sample_at": "2026-06-26T13:00:05+08:00",
                    "feed_ready": True,
                    "feed_codes": "2/2",
                    "publisher_alive": True,
                    "last_push_age_seconds": 2,
                    "quote_data_status": "fresh",
                    "quote_max_age_seconds": 3,
                    "quote_latest": "2026-06-26 13:00:05",
                    "session_status": "ready",
                    "session_ready": True,
                    "session_scan_runs": 60,
                    "session_min_required_runs": 57,
                    "admission_status": "go",
                    "admission_allowed": True,
                    "admission_action": "trade_allowed",
                },
            }
            evidence_path = Path(tmp_dir) / "ema_t_live_evidence_latest.jsonl"
            evidence_path.write_text(json.dumps(sample, ensure_ascii=False) + "\n", encoding="utf-8")
            summary = {"success": True, "samples": 1, "ready": True, "latest": sample["compact"]}
            evidence_path.with_suffix(evidence_path.suffix + ".summary.json").write_text(
                json.dumps(summary, ensure_ascii=False),
                encoding="utf-8",
            )

            result = ema_t.live_evidence_status(limit=1, include_current=False)
        finally:
            ema_t.DATA_DIR = old_data_dir

    assert result["success"] is True
    assert result["ready"] is True
    assert result["evidence_path"] == str(evidence_path)
    assert result["summary_path"] == str(evidence_path.with_suffix(evidence_path.suffix + ".summary.json"))
    assert result["sample_count"] == 1
    assert result["current_sample"] is None
    assert result["latest_file_sample"]["quote_data_status"] == "fresh"
    assert result["persisted_summary"]["ready"] is True


def check_bridge_contract_rehearsal_uses_http_gateway() -> None:
    scripts_dir = Path(__file__).resolve().parent
    gateway_script = scripts_dir / "ema_t_http_gateway_sim.py"
    bridge_script = scripts_dir / "ema_t_http_bridge.py"
    old_env = {
        ema_t.QUOTE_CMD_ENV: os.environ.get(ema_t.QUOTE_CMD_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.BROKER_ACCOUNT_CMD_ENV: os.environ.get(ema_t.BROKER_ACCOUNT_CMD_ENV),
        ema_t.BROKER_ORDER_STATUS_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_STATUS_CMD_ENV),
        "EMA_T_HTTP_BRIDGE_BASE_URL": os.environ.get("EMA_T_HTTP_BRIDGE_BASE_URL"),
        "EMA_T_HTTP_BRIDGE_TOKEN": os.environ.get("EMA_T_HTTP_BRIDGE_TOKEN"),
        ema_t.BRIDGE_REHEARSAL_SEND_ORDER_ENV: os.environ.get(ema_t.BRIDGE_REHEARSAL_SEND_ORDER_ENV),
        ema_t.BRIDGE_REHEARSAL_CONFIRM_ENV: os.environ.get(ema_t.BRIDGE_REHEARSAL_CONFIRM_ENV),
    }
    old_init = ema_t.init_ema_t_tables
    old_live_account_params = ema_t._live_account_params
    gateway_env = os.environ.copy()
    gateway_env["EMA_T_HTTP_GATEWAY_TOKEN"] = "gateway-token"
    gateway_env["EMA_T_HTTP_GATEWAY_STATUS_MODE"] = "filled"
    proc = subprocess.Popen(
        [sys.executable, str(gateway_script), "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=gateway_env,
    )
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline().strip())
        os.environ["EMA_T_HTTP_BRIDGE_BASE_URL"] = ready["base_url"]
        os.environ["EMA_T_HTTP_BRIDGE_TOKEN"] = "gateway-token"
        os.environ[ema_t.QUOTE_CMD_ENV] = f"{sys.executable} {bridge_script}"
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {bridge_script}"
        os.environ[ema_t.BROKER_ACCOUNT_CMD_ENV] = f"{sys.executable} {bridge_script}"
        os.environ[ema_t.BROKER_ORDER_STATUS_CMD_ENV] = f"{sys.executable} {bridge_script}"
        os.environ[ema_t.BRIDGE_REHEARSAL_SEND_ORDER_ENV] = "1"
        os.environ[ema_t.BRIDGE_REHEARSAL_CONFIRM_ENV] = ema_t.BRIDGE_REHEARSAL_CONFIRM_VALUE
        ema_t.init_ema_t_tables = lambda: None
        ema_t._live_account_params = lambda account_name=ema_t.DEFAULT_ACCOUNT_NAME, codes=None: (
            1,
            ema_t.params_from_dict({"codes": ["603283"], "t_lot": 100, "initial_lots": 5}),
        )
        result = ema_t.bridge_contract_rehearsal(codes=["603283"], send_order=True)
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._live_account_params = old_live_account_params
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["ready"] is True
    assert result["send_order_allowed"] is True
    assert result["checks"]["quote"]["success"] is True
    assert result["checks"]["preflight"]["success"] is True
    assert result["checks"]["account"]["success"] is True
    assert result["checks"]["order"]["success"] is True
    assert result["checks"]["order_status"]["success"] is True
    assert result["checks"]["order"]["response"]["filled"] is True
    assert result["checks"]["order_status"]["response"]["statuses"][0]["order_status"] == "filled"


def check_broker_bridge_preflight_contract() -> None:
    script = """
import json
import sys

payload = json.loads(sys.stdin.read())
assert payload["schema"] == "ema_t_broker_preflight.v1"
assert payload["strategy"] == "ema_t"
assert payload["checks"]["dry_run_only"] is True
assert payload["checks"]["order_payload_includes_risk_review"] is True
assert "available_cash" in payload["checks"]["broker_must_validate"]
print(json.dumps({"success": True, "accepted": False, "mode": "preflight"}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ.pop(ema_t.LIVE_TRADING_ENABLED_ENV, None)
        os.environ.pop(ema_t.LIVE_TRADING_CONFIRM_ENV, None)
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        result = ema_t.broker_bridge_preflight("broker", account_id=1, enforce_runtime_guard=False)
    finally:
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is True
    assert result["adapter"] == "broker"
    assert result["adapter_status"]["status"] == "live_env_disabled"
    assert result["payload"]["schema"] == "ema_t_broker_preflight.v1"
    assert result["broker_response"]["mode"] == "preflight"


def _run_broker_account_reconcile_with_script(script: str) -> dict:
    old_env = {ema_t.BROKER_ACCOUNT_CMD_ENV: os.environ.get(ema_t.BROKER_ACCOUNT_CMD_ENV)}
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.BROKER_ACCOUNT_CMD_ENV] = f"{sys.executable} {script_path}"
        return ema_t.broker_account_reconcile("broker", account_name="Test EMA", codes=["603283"])
    finally:
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def check_broker_account_status_missing_cmd() -> None:
    old_value = os.environ.get(ema_t.BROKER_ACCOUNT_CMD_ENV)
    try:
        os.environ.pop(ema_t.BROKER_ACCOUNT_CMD_ENV, None)
        status = ema_t.broker_account_status("broker")
    finally:
        if old_value is None:
            os.environ.pop(ema_t.BROKER_ACCOUNT_CMD_ENV, None)
        else:
            os.environ[ema_t.BROKER_ACCOUNT_CMD_ENV] = old_value

    assert status["ready"] is False
    assert status["status"] == "account_cmd_missing"


def check_broker_account_reconcile_contract() -> None:
    script = """
import json
import sys

payload = json.loads(sys.stdin.read())
assert payload["schema"] == "ema_t_broker_account_snapshot.v1"
assert payload["strategy"] == "ema_t"
assert payload["codes"] == ["603283"]
assert payload["requirements"]["base_shares_per_code"] == 500
assert payload["requirements"]["t_lot"] == 100
print(json.dumps({
    "success": True,
    "cash": 200000,
    "positions": [{"code": "603283", "name": "Test", "shares": 500, "sellable_shares": 500, "price": 72.09}]
}))
"""
    result = _run_broker_account_reconcile_with_script(script)

    assert result["success"] is True
    assert result["ready"] is True
    assert result["status"] == "ready"
    assert result["cash"] == 200000
    assert result["summary"]["aligned_codes"] == 1
    assert result["required_cash_for_one_low_buy"] is not None
    assert result["expected_positions"][0]["aligned"] is True


def check_broker_account_reconcile_detects_short_base() -> None:
    script = """
import json

print(json.dumps({
    "success": True,
    "cash": 200000,
    "positions": [{"code": "603283", "shares": 400, "sellable_shares": 400, "price": 72.09}]
}))
"""
    result = _run_broker_account_reconcile_with_script(script)

    assert result["success"] is True
    assert result["ready"] is False
    assert result["status"] == "watch"
    assert any(issue["name"] == "base_position_short" for issue in result["issues"])


def check_broker_preflight_guard_blocks_when_runtime_paused() -> None:
    script = """
import json

print(json.dumps({"success": True, "accepted": False, "mode": "preflight"}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        ema_t.runtime_advice = lambda: {
            "success": True,
            "level": "pause",
            "action": "pause_trading",
            "message": "test paused runtime",
            "reasons": ["5s scan loop is stale."],
            "warnings": [],
        }
        result = ema_t.broker_bridge_preflight("broker", account_id=1)
    finally:
        ema_t.runtime_advice = old_runtime_advice
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is False
    assert result["runtime_guard"]["allowed"] is False
    assert result["runtime_guard"]["level"] == "pause"
    assert "Runtime guard blocked broker preflight" in result["error"]


def check_live_runtime_guard_blocks_orders() -> None:
    script = """
import json

print(json.dumps({"success": True, "accepted": True, "broker_order_id": "SHOULD-NOT-RUN"}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {
            "success": True,
            "level": "pause",
            "action": "pause_trading",
            "message": "test quote freshness pause",
            "reasons": ["Realtime quotes are not fresh."],
            "warnings": [],
        }
        intent = ema_t.EmaTOrderIntent(
            code="603283",
            signal="sell_high",
            direction="sell",
            price=72.09,
            shares=100,
            trade_date="2026-06-26",
            trade_time="10:00:00",
            reason="test",
        )
        result = ema_t._submit_live_broker_order(intent, "broker", account_id=1)
    finally:
        ema_t.runtime_advice = old_runtime_advice
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is False
    assert result["accepted"] is False
    assert result["runtime_guard"]["allowed"] is False
    assert result["runtime_guard"]["level"] == "pause"
    assert "Runtime guard blocked live order" in result["error"]


def check_live_runtime_guard_allows_ready_orders() -> None:
    script = """
import json
import sys

json.loads(sys.stdin.read())
print(json.dumps({"success": True, "accepted": True, "broker_order_id": "SIM-GUARD-1"}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {
            "success": True,
            "level": "ready",
            "action": "scan",
            "message": "test ready",
            "reasons": ["ready"],
            "warnings": [],
        }
        intent = ema_t.EmaTOrderIntent(
            code="603283",
            signal="sell_high",
            direction="sell",
            price=72.09,
            shares=100,
            trade_date="2026-06-26",
            trade_time="10:00:00",
            reason="test",
        )
        result = ema_t._submit_live_broker_order(intent, "broker", account_id=1)
    finally:
        ema_t.runtime_advice = old_runtime_advice
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is True
    assert result["accepted"] is True
    assert result["broker_order_id"] == "SIM-GUARD-1"
    assert result["runtime_guard"]["allowed"] is True
    assert result["runtime_guard"]["level"] == "ready"


def check_live_risk_review_blocks_oversized_order() -> None:
    script = """
import json

print(json.dumps({"success": True, "accepted": True, "broker_order_id": "SHOULD-NOT-RUN"}))
"""
    old_env = {
        ema_t.LIVE_TRADING_ENABLED_ENV: os.environ.get(ema_t.LIVE_TRADING_ENABLED_ENV),
        ema_t.LIVE_TRADING_CONFIRM_ENV: os.environ.get(ema_t.LIVE_TRADING_CONFIRM_ENV),
        ema_t.BROKER_ORDER_CMD_ENV: os.environ.get(ema_t.BROKER_ORDER_CMD_ENV),
        ema_t.LIVE_MAX_ORDER_SHARES_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_SHARES_ENV),
        ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV: os.environ.get(ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV),
    }
    old_runtime_advice = ema_t.runtime_advice
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        os.environ[ema_t.LIVE_TRADING_ENABLED_ENV] = "1"
        os.environ[ema_t.LIVE_TRADING_CONFIRM_ENV] = ema_t.LIVE_TRADING_CONFIRM_VALUE
        os.environ[ema_t.BROKER_ORDER_CMD_ENV] = f"{sys.executable} {script_path}"
        os.environ[ema_t.LIVE_MAX_ORDER_SHARES_ENV] = "500"
        os.environ[ema_t.LIVE_MAX_ORDER_NOTIONAL_ENV] = "150000"
        ema_t.runtime_advice = lambda: {"success": True, "level": "ready", "action": "scan", "message": "ready", "reasons": [], "warnings": []}
        intent = ema_t.EmaTOrderIntent(
            code="603283",
            signal="sell_high",
            direction="sell",
            price=72.09,
            shares=600,
            trade_date="2026-06-26",
            trade_time="10:00:00",
            reason="test",
        )
        result = ema_t._submit_live_broker_order(intent, "broker", account_id=1)
    finally:
        ema_t.runtime_advice = old_runtime_advice
        Path(script_path).unlink(missing_ok=True)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert result["success"] is False
    assert result["accepted"] is False
    assert result["risk"]["passed"] is False
    assert any(item["name"] == "max_shares" and item["passed"] is False for item in result["risk"]["checks"])
    assert result["error"] == "Local risk review blocked live order."


def check_historical_scan_blocks_live_adapter() -> None:
    old_init = ema_t.init_ema_t_tables
    old_get_account = ema_t.pt.get_account
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t.pt.get_account = lambda account_id: {
            "id": account_id,
            "strategy_params": json.dumps({"codes": ["603283"], "execution_adapter": "broker"}),
            "start_date": "2026-06-01",
        }
        result = ema_t.run_account_scan(1, start_date="2026-06-01", end_date="2026-06-26")
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t.pt.get_account = old_get_account

    assert result["success"] is False
    assert result["execution_adapter"] == "broker"
    assert "Historical EMA-T scan is disabled" in result["error"]


def check_simulation_blocks_seed_day_sell() -> None:
    old_estimate = ema_t._estimate_initial_cash
    old_bars = ema_t._bars_for_codes
    bars = [
        _bar(100, "2026-06-01 09:30:00"),
        _bar(104, "2026-06-01 09:31:00"),
        _bar(100, "2026-06-02 09:30:00"),
        _bar(104, "2026-06-02 09:31:00"),
    ]
    try:
        ema_t._estimate_initial_cash = lambda codes, start_date, end_date, params, cache=None: (100000.0, [bars[0]])
        ema_t._bars_for_codes = lambda codes, start_date, end_date, params, cache=None: bars
        result = ema_t.simulate_strategy(
            ["603283"],
            "2026-06-01",
            "2026-06-02",
            {"codes": ["603283"], "required_crosses": 1, "threshold_pct": 3},
        )
    finally:
        ema_t._estimate_initial_cash = old_estimate
        ema_t._bars_for_codes = old_bars

    assert result["closed_cycles"] == 0
    assert result["open_cycles"] == 1
    assert result["total_t_pnl"] == 0
    assert result["per_code"][0]["code"] == "603283"
    assert result["per_code"][0]["open_cycle"] is True
    assert result["per_code"][0]["verdict"] == "no_trade"


def check_per_code_cycle_summary_identifies_drags() -> None:
    cycles = [
        {"code": "603283", "net_pnl": 120.0},
        {"code": "603283", "net_pnl": 80.0},
        {"code": "600667", "net_pnl": -50.0},
        {"code": "600667", "net_pnl": -20.0},
    ]
    rows = ema_t._per_code_cycle_summary(
        ["603283", "600667", "000021"],
        cycles,
        open_cycles={"000021": {"side": "low_buy"}},
        holdings={"603283": 500, "600667": 500, "000021": 600},
        latest_prices={"603283": 72.09, "600667": 11.2, "000021": 9.8},
    )
    by_code = {row["code"]: row for row in rows}

    assert by_code["603283"]["net_pnl"] == 200.0
    assert by_code["603283"]["win_rate"] == 100.0
    assert by_code["603283"]["verdict"] == "leader"
    assert by_code["600667"]["net_pnl"] == -70.0
    assert by_code["600667"]["verdict"] == "drag"
    assert by_code["000021"]["open_cycle"] is True
    assert by_code["000021"]["verdict"] == "no_trade"


def check_t_enabled_codes_preserve_base_but_skip_new_t() -> None:
    old_estimate = ema_t._estimate_initial_cash
    old_bars = ema_t._bars_for_codes
    bars = [
        _bar(100, "2026-06-01 09:30:00"),
        _bar(104, "2026-06-02 09:30:00"),
        _bar(100, "2026-06-02 09:31:00"),
        _bar(104, "2026-06-02 09:32:00"),
    ]
    try:
        ema_t._estimate_initial_cash = lambda codes, start_date, end_date, params, cache=None: (100000.0, [bars[0]])
        ema_t._bars_for_codes = lambda codes, start_date, end_date, params, cache=None: bars
        result = ema_t.simulate_strategy(
            ["603283"],
            "2026-06-01",
            "2026-06-02",
            {"codes": ["603283"], "required_crosses": 1, "threshold_pct": 3, "t_enabled_codes": []},
        )
    finally:
        ema_t._estimate_initial_cash = old_estimate
        ema_t._bars_for_codes = old_bars

    assert result["params"]["codes"] == ["603283"]
    assert result["params"]["t_enabled_codes"] == []
    assert result["closed_cycles"] == 0
    assert result["open_cycles"] == 0
    assert result["per_code"][0]["holding_shares"] == 500
    assert result["per_code"][0]["verdict"] == "no_trade"


def check_active_t_codes_exclude_drag_stocks() -> None:
    diagnostics = {
        "items": [
            {"code": "603283", "verdict": "leader", "net_pnl": 120.0},
            {"code": "600703", "verdict": "drag", "net_pnl": -70.0},
            {"code": "000021", "verdict": "watch", "net_pnl": 10.0},
            {"code": "600667", "verdict": "no_trade", "net_pnl": 0.0},
        ]
    }
    active = ema_t._active_t_codes_from_diagnostics(diagnostics, ["603283", "600703", "000021", "600667"])

    assert active == ["603283", "000021"]


def check_quote_freshness_classification() -> None:
    now = datetime(2026, 6, 26, 10, 0, 20, tzinfo=ema_t.MARKET_TZ)
    fresh_quote = {
        "code": "603283",
        "price": 72.09,
        "datetime": "2026-06-26 10:00:10",
        "quote_dt": datetime(2026, 6, 26, 10, 0, 10, tzinfo=ema_t.MARKET_TZ),
        "source": "tencent_realtime",
    }
    stale_quote = {**fresh_quote, "datetime": "2026-06-26 10:00:00", "quote_dt": datetime(2026, 6, 26, 10, 0, 0, tzinfo=ema_t.MARKET_TZ)}
    off_session_quote = {**fresh_quote, "datetime": "2026-06-26 16:00:00", "quote_dt": datetime(2026, 6, 26, 16, 0, 0, tzinfo=ema_t.MARKET_TZ)}

    assert ema_t._quote_freshness_check("603283", fresh_quote, now)["status"] == "fresh"
    stale = ema_t._quote_freshness_check("603283", stale_quote, now)
    assert stale["fresh"] is False
    assert stale["status"] == "stale"
    assert stale["skipped_reason"] == "quote_age_exceeded"
    duplicate = ema_t._quote_freshness_check("603283", fresh_quote, now, last_quote_datetime="2026-06-26 10:00:10")
    assert duplicate["status"] == "duplicate"
    off_session = ema_t._quote_freshness_check("603283", off_session_quote, now)
    assert off_session["status"] == "off_session_quote"
    missing = ema_t._quote_freshness_check("603283", None, now)
    assert missing["status"] == "missing"


def check_quote_audit_summary_counts() -> None:
    summary = ema_t._quote_audit_summary_from_rows([
        {"code": "603283", "status": "fresh", "fresh": True, "quote_age_seconds": 3},
        {"code": "603283", "status": "stale", "fresh": False, "quote_age_seconds": 21},
        {"code": "600667", "status": "missing", "fresh": False, "quote_age_seconds": None},
    ])
    assert summary["total"] == 3
    assert summary["fresh"] == 1
    assert summary["fresh_rate"] == 33.33
    assert summary["status_counts"]["stale"] == 1
    assert summary["max_age_seconds"] == 21
    assert summary["code_fresh_rates"]["603283"] == 50.0


def check_quote_update_cadence_summary_detects_5s_updates() -> None:
    rows = []
    for idx in range(3):
        rows.append({
            "scan_run_id": idx + 1,
            "code": "603283",
            "status": "fresh",
            "fresh": True,
            "quote_datetime": f"2026-06-26T10:00:{idx * 5:02d}+08:00",
            "created_at": f"2026-06-26T10:00:{idx * 5:02d}+08:00",
        })
    summary = ema_t._quote_update_cadence_summary_from_rows(rows)
    assert summary["ok"] is True
    assert summary["overall_update_rate"] == 100.0
    assert summary["max_update_gap_seconds"] == 5.0
    assert summary["per_code"]["603283"]["ok"] is True

    stale_summary = ema_t._quote_update_cadence_summary_from_rows([
        {**row, "quote_datetime": "2026-06-26T10:00:00+08:00"}
        for row in rows
    ])
    assert stale_summary["ok"] is False
    assert stale_summary["overall_update_rate"] == 0.0
    assert stale_summary["lagging_codes"][0]["code"] == "603283"


def check_tradingview_cache_scan_tolerates_missing_files() -> None:
    assert ema_t._safe_path_mtime(Path("/tmp/ema-t-cache-file-that-does-not-exist")) is None
    with tempfile.TemporaryDirectory() as tmp_dir:
        root = Path(tmp_dir)
        cache_dir = root / "Cache" / "Cache_Data"
        cache_dir.mkdir(parents=True)
        cache_file = cache_dir / "cache_blob"
        cache_file.write_text("watchlist")

        assert ema_t._tv_cache_files(root) == [cache_file]
        cache_file.unlink()
        assert ema_t._tv_cache_files(root) == []


def check_scheduler_startup_catchup_env_gate() -> None:
    try:
        from app.core import scheduler as scheduler_module
    except ModuleNotFoundError as exc:
        if exc.name != "apscheduler":
            raise

        class FakeBackgroundScheduler:
            running = False

            def __init__(self, *args, **kwargs):
                pass

            def add_job(self, *args, **kwargs):
                pass

            def start(self):
                self.running = True

            def get_jobs(self):
                return []

            def get_job(self, _job_id):
                return None

        class FakeCronTrigger:
            def __init__(self, *args, **kwargs):
                pass

        background_module = types.ModuleType("apscheduler.schedulers.background")
        background_module.BackgroundScheduler = FakeBackgroundScheduler
        cron_module = types.ModuleType("apscheduler.triggers.cron")
        cron_module.CronTrigger = FakeCronTrigger
        sys.modules.setdefault("apscheduler", types.ModuleType("apscheduler"))
        sys.modules.setdefault("apscheduler.schedulers", types.ModuleType("apscheduler.schedulers"))
        sys.modules.setdefault("apscheduler.triggers", types.ModuleType("apscheduler.triggers"))
        sys.modules["apscheduler.schedulers.background"] = background_module
        sys.modules["apscheduler.triggers.cron"] = cron_module
        sys.modules.pop("app.core.scheduler", None)

        from app.core import scheduler as scheduler_module

    env_name = scheduler_module.SCHEDULER_CATCHUP_ENV
    old_value = os.environ.get(env_name)
    try:
        os.environ.pop(env_name, None)
        assert scheduler_module.startup_catchup_disabled() is False
        os.environ[env_name] = "1"
        assert scheduler_module.startup_catchup_disabled() is True
        os.environ[env_name] = "0"
        assert scheduler_module.startup_catchup_disabled() is False
    finally:
        if old_value is None:
            os.environ.pop(env_name, None)
        else:
            os.environ[env_name] = old_value


def check_quote_provider_status_defaults() -> None:
    old_provider = os.environ.get(ema_t.QUOTE_PROVIDER_ENV)
    try:
        os.environ.pop(ema_t.QUOTE_PROVIDER_ENV, None)
        status = ema_t.quote_provider_status()
        assert status["provider"] == "tencent"
        assert status["ready"] is True
        assert status["fresh_quote_max_age_seconds"] == ema_t.FRESH_QUOTE_MAX_AGE_SECONDS
    finally:
        if old_provider is None:
            os.environ.pop(ema_t.QUOTE_PROVIDER_ENV, None)
        else:
            os.environ[ema_t.QUOTE_PROVIDER_ENV] = old_provider


def check_bridge_quote_provider_contract() -> None:
    old_provider = os.environ.get(ema_t.QUOTE_PROVIDER_ENV)
    old_cmd = os.environ.get(ema_t.QUOTE_CMD_ENV)
    old_runner = ema_t._run_quote_bridge_command

    def fake_runner(cmd: str, payload: dict) -> dict:
        assert cmd == "fake-quote-bridge"
        assert payload["schema"] == "ema_t_quote_request.v1"
        assert payload["codes"] == ["603283"]
        return {
            "success": True,
            "returncode": 0,
            "quote_response": {
                "success": True,
                "quotes": [
                    {
                        "code": "603283",
                        "name": "赛腾股份",
                        "price": 72.09,
                        "datetime": "2026-06-26 10:00:05",
                        "source": "broker_level1",
                    }
                ],
            },
            "stderr": "",
            "error": None,
        }

    try:
        os.environ[ema_t.QUOTE_PROVIDER_ENV] = "bridge"
        os.environ[ema_t.QUOTE_CMD_ENV] = "fake-quote-bridge"
        ema_t._run_quote_bridge_command = fake_runner
        status = ema_t.quote_provider_status()
        assert status["provider"] == "bridge"
        assert status["ready"] is True
        quotes = ema_t.fetch_realtime_quotes(["603283"])
        assert quotes["603283"]["price"] == 72.09
        assert quotes["603283"]["source"] == "broker_level1"
        assert quotes["603283"]["datetime"] == "2026-06-26 10:00:05"
    finally:
        ema_t._run_quote_bridge_command = old_runner
        if old_provider is None:
            os.environ.pop(ema_t.QUOTE_PROVIDER_ENV, None)
        else:
            os.environ[ema_t.QUOTE_PROVIDER_ENV] = old_provider
        if old_cmd is None:
            os.environ.pop(ema_t.QUOTE_CMD_ENV, None)
        else:
            os.environ[ema_t.QUOTE_CMD_ENV] = old_cmd


def check_xtquant_quote_bridge_stub_contract() -> None:
    script_path = Path(__file__).resolve().parent / "ema_t_xtquant_quote_bridge.py"
    payload = {
        "schema": "ema_t_quote_request.v1",
        "strategy": "ema_t",
        "provider": "bridge",
        "codes": ["603283", "600667"],
    }
    env = os.environ.copy()
    env["EMA_T_XTQUANT_STUB_QUOTES_JSON"] = json.dumps([
        {"code": "603283", "lastPrice": 72.09, "time": "2026-06-26 10:00:05", "stockName": "赛腾股份"},
        {"code": "600667", "price": 8.88, "datetime": "20260626100006", "name": "太极实业"},
    ], ensure_ascii=False)
    proc = subprocess.run(
        [sys.executable, str(script_path)],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        capture_output=True,
        env=env,
        timeout=5,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    response = json.loads(proc.stdout)
    assert response["success"] is True
    assert response["bridge"] == "ema_t_xtquant_quote_bridge"
    assert response["mode"] == "xtquant_stub"
    quotes = {item["code"]: item for item in response["quotes"]}
    assert quotes["603283"]["price"] == 72.09
    assert quotes["603283"]["datetime"] == "2026-06-26 10:00:05"
    assert quotes["600667"]["datetime"] == "2026-06-26 10:00:06"
    assert quotes["600667"]["source"] == "xtquant_qmt"


def check_xtquant_broker_bridge_stub_contracts() -> None:
    script_path = Path(__file__).resolve().parent / "ema_t_xtquant_broker_bridge.py"
    env = os.environ.copy()
    env["EMA_T_XTQUANT_STUB_ACCOUNT_JSON"] = json.dumps({
        "cash": 200000.0,
        "available_cash": 180000.0,
        "positions": [
            {"code": "603283", "shares": 500, "sellable_shares": 500, "price": 72.09},
            {"code": "600667", "shares": 500, "sellable_shares": 500, "price": 8.88},
        ],
    }, ensure_ascii=False)
    env["EMA_T_XTQUANT_STUB_ORDER_JSON"] = json.dumps({
        "broker_order_id": "XT-STUB-1",
        "accepted": True,
        "filled": False,
        "filled_shares": 0,
        "order_status": "accepted",
    }, ensure_ascii=False)
    env["EMA_T_XTQUANT_STUB_STATUS_JSON"] = json.dumps({
        "statuses": [
            {
                "event_id": 99,
                "client_order_id": "EMAT-TEST",
                "broker_order_id": "XT-STUB-1",
                "order_status": "filled",
                "filled": True,
                "filled_shares": 100,
                "avg_fill_price": 72.1,
            }
        ]
    }, ensure_ascii=False)

    def run_bridge(payload: dict) -> dict:
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            env=env,
            timeout=5,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        return json.loads(proc.stdout)

    preflight = run_bridge({"schema": "ema_t_broker_preflight.v1", "checks": {"dry_run_only": True}})
    assert preflight["success"] is True
    assert preflight["accepted"] is False

    account = run_bridge({"schema": "ema_t_broker_account_snapshot.v1", "codes": ["603283", "600667"]})
    assert account["success"] is True
    assert account["cash"] == 200000.0
    assert len(account["positions"]) == 2

    order_payload = {
        "schema": "ema_t_order_intent.v1",
        "client_order_id": "EMAT-TEST",
        "rehearsal": True,
        "dry_run_only": True,
        "intent": {
            "code": "603283",
            "signal": "sell_high",
            "direction": "sell",
            "price": 72.09,
            "shares": 100,
        },
        "risk": {"passed": True},
    }
    rehearsal = run_bridge(order_payload)
    assert rehearsal["success"] is True
    assert rehearsal["accepted"] is False
    assert rehearsal["dry_run"] is True

    live_without_confirm = subprocess.run(
        [sys.executable, str(script_path)],
        input=json.dumps({**order_payload, "rehearsal": False, "dry_run_only": False}, ensure_ascii=False),
        text=True,
        capture_output=True,
        env={k: v for k, v in env.items() if k != "EMA_T_XTQUANT_STUB_ORDER_JSON"},
        timeout=5,
        check=False,
    )
    assert live_without_confirm.returncode != 0
    rejected = json.loads(live_without_confirm.stdout)
    assert rejected["success"] is False
    assert "real xtquant trading requires" in rejected["error"]

    status = run_bridge({
        "schema": "ema_t_broker_order_status.v1",
        "pending_orders": [
            {"event_id": 99, "client_order_id": "EMAT-TEST", "broker_order_id": "XT-STUB-1", "shares": 100, "price": 72.09}
        ],
    })
    assert status["success"] is True
    assert status["statuses"][0]["filled"] is True


def check_live_preflight_cli_accepts_ready_api() -> None:
    responses = {
        "/api/ema-t/defaults": {"success": True, "codes": ["603283"]},
        "/api/ema-t/quote-provider/status": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/quote-provider/preflight": {
            "success": True,
            "ready": True,
            "status": "pass",
            "message": "fresh 5s quotes",
        },
        "/api/ema-t/broker-bridge/preflight": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/broker-account/status": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/broker-account/reconcile": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/broker-order-status/status": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/bridge-rehearsal": {"success": True, "ready": True, "status": "ready"},
        "/api/ema-t/live-admission": {"success": True, "allowed": True, "status": "go"},
        "/api/ema-t/go-live-report": {"success": True, "status": "live_ready", "report_id": 99},
    }

    class Handler(BaseHTTPRequestHandler):
        def _send(self) -> None:
            path = self.path.split("?", 1)[0]
            if self.command == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
            body = json.dumps(responses.get(path, {"success": False, "status": "missing"}), ensure_ascii=False).encode("utf-8")
            self.send_response(200 if path in responses else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._send()

        def do_POST(self) -> None:
            self._send()

        def log_message(self, fmt: str, *args) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    script_path = Path(__file__).resolve().parent / "ema_t_live_preflight.py"
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(script_path),
                "--api-url",
                f"http://127.0.0.1:{server.server_port}",
                "--quote-provider",
                "bridge",
                "--adapter",
                "broker",
                "--codes",
                "603283",
                "--json",
            ],
            text=True,
            capture_output=True,
            timeout=8,
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert proc.returncode == 0, proc.stderr or proc.stdout
    result = json.loads(proc.stdout)
    assert result["success"] is True
    assert result["mode"] == "api"
    assert result["overall_status"] == "ready"
    assert {item["key"] for item in result["checks"]} >= {
        "quote_preflight",
        "broker_account_reconcile",
        "bridge_rehearsal",
        "go_live_report",
    }


def check_live_preflight_blocks_not_ready_success() -> None:
    script_path = Path(__file__).resolve().parent / "ema_t_live_preflight.py"
    spec = importlib.util.spec_from_file_location("ema_t_live_preflight", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module._status_from_result({"success": True, "ready": False}) == "block"
    assert module._status_from_result({"success": True, "allowed": False}) == "block"
    assert module._status_from_result({"success": True, "status": "hold", "ready": False}) == "hold"
    assert module._message_from_result({"success": True, "ready": False, "summary": {"required_ok": False}}) == (
        "Required bridge checks are not ready."
    )
    assert module._overall([{"required": True, "status": "block"}]) == "block"


def _load_quote_soak_module():
    script_path = Path(__file__).resolve().parent / "ema_t_quote_soak.py"
    spec = importlib.util.spec_from_file_location("ema_t_quote_soak", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_quote_soak_passes_advancing_5s_timestamps() -> None:
    module = _load_quote_soak_module()
    old_status = ema_t.quote_provider_status
    old_fetch = ema_t.fetch_realtime_quotes
    old_now = ema_t.market_now
    base = datetime(2026, 6, 26, 10, 0, 0, tzinfo=ema_t.MARKET_TZ)
    calls = {"fetch": 0}

    def fake_now():
        return base + timedelta(seconds=min(calls["fetch"], 2) * 5)

    def fake_fetch(codes, provider=None):
        idx = calls["fetch"]
        calls["fetch"] += 1
        quote_dt = base + timedelta(seconds=idx * 5)
        return {
            code: {
                "code": code,
                "name": code,
                "price": 10.0 + idx,
                "datetime": quote_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "quote_dt": quote_dt,
                "source": "test_quote",
            }
            for code in codes
        }

    try:
        ema_t.quote_provider_status = lambda provider=None: {
            **_quote_provider_ready_status(),
            "provider": "bridge",
            "ready": True,
            "status": "ready",
            "quote_cmd_configured": True,
        }
        ema_t.fetch_realtime_quotes = fake_fetch
        ema_t.market_now = fake_now
        result = module.run_quote_soak(provider="bridge", codes=["603283"], samples=3, interval_seconds=0)
    finally:
        ema_t.quote_provider_status = old_status
        ema_t.fetch_realtime_quotes = old_fetch
        ema_t.market_now = old_now

    assert result["status"] == "pass"
    assert result["ready"] is True
    assert result["quote_update_summary"]["max_update_gap_seconds"] == 5.0
    assert result["quote_update_summary"]["overall_update_rate"] == 100.0


def check_quote_soak_blocks_duplicate_timestamps() -> None:
    module = _load_quote_soak_module()
    old_status = ema_t.quote_provider_status
    old_fetch = ema_t.fetch_realtime_quotes
    old_now = ema_t.market_now
    base = datetime(2026, 6, 26, 10, 0, 0, tzinfo=ema_t.MARKET_TZ)
    calls = {"fetch": 0}

    def fake_now():
        return base + timedelta(seconds=calls["fetch"] * 5)

    def fake_fetch(codes, provider=None):
        calls["fetch"] += 1
        return {
            code: {
                "code": code,
                "name": code,
                "price": 10.0,
                "datetime": base.strftime("%Y-%m-%d %H:%M:%S"),
                "quote_dt": base,
                "source": "test_quote",
            }
            for code in codes
        }

    try:
        ema_t.quote_provider_status = lambda provider=None: {
            **_quote_provider_ready_status(),
            "provider": "bridge",
            "ready": True,
            "status": "ready",
            "quote_cmd_configured": True,
        }
        ema_t.fetch_realtime_quotes = fake_fetch
        ema_t.market_now = fake_now
        result = module.run_quote_soak(provider="bridge", codes=["603283"], samples=3, interval_seconds=0)
    finally:
        ema_t.quote_provider_status = old_status
        ema_t.fetch_realtime_quotes = old_fetch
        ema_t.market_now = old_now

    assert result["status"] == "fail"
    assert result["ready"] is False
    assert result["quote_update_summary"]["overall_update_rate"] == 0.0
    assert any("not 5s-ready" in reason for reason in result["reasons"])


def _quote_provider_ready_status() -> dict:
    return {
        "provider": "tencent",
        "ready": True,
        "status": "tencent_snapshot",
        "mode": "public_snapshot",
        "source": "tencent_realtime",
        "message": "ready",
        "supported_providers": ["tencent", "bridge"],
        "quote_cmd_configured": False,
        "required_env": {
            "provider": ema_t.QUOTE_PROVIDER_ENV,
            "quote_cmd": ema_t.QUOTE_CMD_ENV,
        },
        "target_interval_seconds": ema_t.REALTIME_SCAN_INTERVAL_SECONDS,
        "fresh_quote_max_age_seconds": ema_t.FRESH_QUOTE_MAX_AGE_SECONDS,
    }


def _patch_quote_preflight_context(quotes: dict[str, dict]) -> tuple:
    old_init = ema_t.init_ema_t_tables
    old_now = ema_t.market_now
    old_status = ema_t.quote_provider_status
    old_fetch = ema_t.fetch_realtime_quotes
    ema_t.init_ema_t_tables = lambda: None
    ema_t.market_now = lambda: datetime(2026, 6, 26, 10, 0, 20, tzinfo=ema_t.MARKET_TZ)
    ema_t.quote_provider_status = lambda provider=None: _quote_provider_ready_status()
    ema_t.fetch_realtime_quotes = lambda codes, provider=None: quotes
    return old_init, old_now, old_status, old_fetch


def _restore_quote_preflight_context(old: tuple) -> None:
    (
        ema_t.init_ema_t_tables,
        ema_t.market_now,
        ema_t.quote_provider_status,
        ema_t.fetch_realtime_quotes,
    ) = old


def check_quote_provider_preflight_passes_fresh_quotes() -> None:
    fresh_dt = datetime(2026, 6, 26, 10, 0, 10, tzinfo=ema_t.MARKET_TZ)
    old = _patch_quote_preflight_context({
        "603283": {
            "code": "603283",
            "name": "赛腾股份",
            "price": 72.09,
            "datetime": "2026-06-26 10:00:10",
            "quote_dt": fresh_dt,
            "source": "test_quote",
        },
        "600667": {
            "code": "600667",
            "name": "太极实业",
            "price": 8.88,
            "datetime": "2026-06-26 10:00:10",
            "quote_dt": fresh_dt,
            "source": "test_quote",
        },
    })
    try:
        result = ema_t.quote_provider_preflight(codes=["603283", "600667"])
        assert result["status"] == "pass"
        assert result["ready"] is True
        assert result["fresh_quotes"] == 2
        assert result["summary"]["fresh_rate"] == 100.0
    finally:
        _restore_quote_preflight_context(old)


def check_quote_provider_preflight_fails_bad_quotes() -> None:
    stale_dt = datetime(2026, 6, 26, 9, 59, 0, tzinfo=ema_t.MARKET_TZ)
    old = _patch_quote_preflight_context({
        "603283": {
            "code": "603283",
            "name": "赛腾股份",
            "price": 72.09,
            "datetime": "2026-06-26 09:59:00",
            "quote_dt": stale_dt,
            "source": "test_quote",
        },
    })
    try:
        result = ema_t.quote_provider_preflight(codes=["603283", "600667"])
        assert result["status"] == "fail"
        assert result["ready"] is False
        assert result["fresh_quotes"] == 0
        assert result["summary"]["status_counts"]["stale"] == 1
        assert result["summary"]["status_counts"]["missing"] == 1
    finally:
        _restore_quote_preflight_context(old)


def check_managed_live_scan_shares_quote_fetch() -> None:
    old_init = ema_t.init_ema_t_tables
    old_find = ema_t._find_ema_account
    old_get_account = ema_t.pt.get_account
    old_quote_provider_status = ema_t.quote_provider_status
    old_fetch = ema_t.fetch_realtime_quotes
    old_scan = ema_t.run_account_realtime_scan
    provider_status = _quote_provider_ready_status()
    shared_quotes = {
        "603283": {
            "code": "603283",
            "name": "赛腾股份",
            "price": 72.09,
            "datetime": "2026-06-26 10:00:05",
            "quote_dt": datetime(2026, 6, 26, 10, 0, 5, tzinfo=ema_t.MARKET_TZ),
            "source": "test_quote",
        },
        "600667": {
            "code": "600667",
            "name": "太极实业",
            "price": 8.88,
            "datetime": "2026-06-26 10:00:05",
            "quote_dt": datetime(2026, 6, 26, 10, 0, 5, tzinfo=ema_t.MARKET_TZ),
            "source": "test_quote",
        },
    }
    calls = {"fetch": 0, "scan": 0}
    account_ids = {"A": 1, "B": 2}
    params_json = ema_t.params_to_json(ema_t.EmaTParams(codes=["603283", "600667"]))

    def fake_fetch(codes, provider=None):
        calls["fetch"] += 1
        assert sorted(codes) == ["600667", "603283"]
        return shared_quotes

    def fake_scan(account_id, shared_quotes=None, provider_status_override=None, ema_bar_cache=None):
        calls["scan"] += 1
        assert shared_quotes is shared_quotes_global
        assert provider_status_override is provider_status
        assert ema_bar_cache is not None
        ema_bar_cache[("603283", "2026-06-26", 20)] = {"code": "603283"}
        return {
            "success": True,
            "account_id": account_id,
            "processed_quotes": 2,
            "skipped_quotes": 0,
            "n_actions": 0,
            "n_success": 0,
            "quote_checks": [],
            "actions": [],
            "observations": [],
        }

    shared_quotes_global = shared_quotes
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t._find_ema_account = lambda name: account_ids.get(name)
        ema_t.pt.get_account = lambda account_id: {"strategy_params": params_json}
        ema_t.quote_provider_status = lambda provider=None: provider_status
        ema_t.fetch_realtime_quotes = fake_fetch
        ema_t.run_account_realtime_scan = fake_scan
        result = ema_t.run_managed_accounts_live(account_names=["A", "B"], trigger="test")
        assert result["success"] is True
        assert calls["fetch"] == 1
        assert calls["scan"] == 2
        assert result["shared_quote_fetch"]["quotes"] == 2
        assert result["shared_quote_fetch"]["ema_cache_entries"] == 1
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._find_ema_account = old_find
        ema_t.pt.get_account = old_get_account
        ema_t.quote_provider_status = old_quote_provider_status
        ema_t.fetch_realtime_quotes = old_fetch
        ema_t.run_account_realtime_scan = old_scan


def check_managed_accounts_status_compact_strips_heavy_history() -> None:
    old_init = ema_t.init_ema_t_tables
    old_find = ema_t._find_ema_account
    old_account_status = ema_t.account_status
    heavy_status = {
        "success": True,
        "account": {"id": 7, "name": "Test EMA", "cash": 100000.0},
        "params": {"codes": ["603283"], "threshold_pct": 3.0, "required_crosses": 2, "max_daily_t": 5},
        "positions": [{"code": "603283", "shares": 500}],
        "states": [{"code": "603283", "phase": "neutral"}],
        "today_limit": {"opened_cycles": 1, "completed_cycles": 1, "orders": 2},
        "cycle_summary": {"total": 1, "closed": 1, "net_pnl": 88.0, "net_win_rate": 100.0},
        "cycles": [{"id": 1}],
        "order_events": [{"id": 2}],
        "trades": [{"id": 3}],
    }
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t._find_ema_account = lambda name: 7
        ema_t.account_status = lambda account_id: dict(heavy_status)

        compact = ema_t.managed_accounts_status(["Test EMA"], compact=True)
        full = ema_t.managed_accounts_status(["Test EMA"], compact=False)
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._find_ema_account = old_find
        ema_t.account_status = old_account_status

    compact_status = compact["accounts"][0]["status"]
    assert compact["compact"] is True
    assert compact_status["detail_mode"] == "compact"
    assert compact_status["account"]["id"] == 7
    assert compact_status["positions"][0]["shares"] == 500
    assert compact_status["states"][0]["phase"] == "neutral"
    assert compact_status["cycle_summary"]["net_pnl"] == 88.0
    assert "cycles" not in compact_status
    assert "order_events" not in compact_status
    assert "trades" not in compact_status
    assert full["compact"] is False
    assert full["accounts"][0]["status"]["cycles"] == [{"id": 1}]


def check_shadow_report_aggregates_scan_evidence() -> None:
    old_init = ema_t.init_ema_t_tables
    old_scan_rows = ema_t._scan_runs_for_report
    old_quote_rows = ema_t._quote_audit_for_report
    old_find = ema_t._find_ema_account
    old_account_status = ema_t.account_status
    old_runtime_advice = ema_t.runtime_advice
    old_live_admission = ema_t.live_admission_status
    old_market_now = ema_t.market_now
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t.market_now = lambda: datetime(2026, 6, 26, 10, 0, 20, tzinfo=ema_t.MARKET_TZ)
        ema_t._scan_runs_for_report = lambda trade_date, limit: [
            {
                "id": 7,
                "success": True,
                "processed_quotes": 2,
                "skipped_quotes": 0,
                "n_actions": 1,
                "n_success": 1,
                "result": {
                    "accounts": [
                        {
                            "account_name": "Test EMA",
                            "actions": [{"code": "603283", "signal": "sell_high", "success": True}],
                            "observations": [{"code": "603283", "signal": "sell_high"}],
                        }
                    ]
                },
            }
        ]
        ema_t._quote_audit_for_report = lambda trade_date, limit: [
            {
                "scan_run_id": 1,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 1,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:05+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:05+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
        ]
        ema_t._find_ema_account = lambda name=ema_t.DEFAULT_ACCOUNT_NAME: 1
        ema_t.account_status = lambda account_id: {
            "success": True,
            "params": {"threshold_pct": 3.0, "required_crosses": 2, "entry_wait_minutes": 0, "max_daily_t": 5},
            "today_limit": {"opened_cycles": 1, "completed_cycles": 1},
            "cycle_summary": {"net_win_rate": 60.0, "net_pnl": 123.45},
            "states": [],
        }
        ema_t.runtime_advice = lambda account_names=None: {"level": "ready", "action": "scan", "message": "ready"}
        ema_t.live_admission_status = lambda adapter="broker", account_names=None, quote_audit_limit=240: {
            "status": "hold",
            "action": "hold_trading",
            "allowed": False,
            "reasons": ["off session"],
        }
        result = ema_t.shadow_report(trade_date="2026-06-26", account_names=["Test EMA"])
        assert result["readiness"] == "ready"
        assert result["summary"]["scan_runs"] == 1
        assert result["summary"]["actions"] == 1
        assert result["summary"]["successful_actions"] == 1
        assert result["summary"]["quote_fresh_rate"] == 100.0
        assert result["summary"]["quote_update_rate"] == 100.0
        assert result["quote_update_summary"]["ok"] is True
        assert result["recent_actions"][0]["signal"] == "sell_high"
        assert result["accounts"][0]["today_opened"] == 1
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._scan_runs_for_report = old_scan_rows
        ema_t._quote_audit_for_report = old_quote_rows
        ema_t._find_ema_account = old_find
        ema_t.account_status = old_account_status
        ema_t.runtime_advice = old_runtime_advice
        ema_t.live_admission_status = old_live_admission
        ema_t.market_now = old_market_now


def check_shadow_report_watches_duplicate_quote_timestamps() -> None:
    old_init = ema_t.init_ema_t_tables
    old_scan_rows = ema_t._scan_runs_for_report
    old_quote_rows = ema_t._quote_audit_for_report
    old_find = ema_t._find_ema_account
    old_account_status = ema_t.account_status
    old_runtime_advice = ema_t.runtime_advice
    old_live_admission = ema_t.live_admission_status
    old_market_now = ema_t.market_now
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t.market_now = lambda: datetime(2026, 6, 26, 10, 0, 20, tzinfo=ema_t.MARKET_TZ)
        ema_t._scan_runs_for_report = lambda trade_date, limit: [
            {"id": 1, "success": True, "processed_quotes": 2, "skipped_quotes": 0, "n_actions": 0, "n_success": 0, "result": {"accounts": []}},
            {"id": 2, "success": True, "processed_quotes": 2, "skipped_quotes": 0, "n_actions": 0, "n_success": 0, "result": {"accounts": []}},
        ]
        ema_t._quote_audit_for_report = lambda trade_date, limit: [
            {
                "scan_run_id": 1,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
            {
                "scan_run_id": 1,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
        ]
        ema_t._find_ema_account = lambda name=ema_t.DEFAULT_ACCOUNT_NAME: 1
        ema_t.account_status = lambda account_id: {
            "success": True,
            "params": {"threshold_pct": 3.0, "required_crosses": 2, "entry_wait_minutes": 0, "max_daily_t": 5},
            "today_limit": {"opened_cycles": 0, "completed_cycles": 0},
            "cycle_summary": {"net_win_rate": None, "net_pnl": 0.0},
            "states": [],
        }
        ema_t.runtime_advice = lambda account_names=None: {"level": "ready", "action": "scan", "message": "ready"}
        ema_t.live_admission_status = lambda adapter="broker", account_names=None, quote_audit_limit=240: {
            "status": "block",
            "action": "trade_blocked",
            "allowed": False,
            "reasons": ["quote update gap"],
        }
        result = ema_t.shadow_report(trade_date="2026-06-26", account_names=["Test EMA"])
        assert result["readiness"] == "watch"
        assert result["summary"]["quote_fresh_rate"] == 100.0
        assert result["summary"]["quote_update_rate"] == 0.0
        assert result["quote_update_summary"]["ok"] is False
        assert result["quote_update_summary"]["ok_codes"] == 0
        assert any("5s-class cadence" in reason for reason in result["reasons"])
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._scan_runs_for_report = old_scan_rows
        ema_t._quote_audit_for_report = old_quote_rows
        ema_t._find_ema_account = old_find
        ema_t.account_status = old_account_status
        ema_t.runtime_advice = old_runtime_advice
        ema_t.live_admission_status = old_live_admission
        ema_t.market_now = old_market_now


def check_realtime_diagnostics_reports_5s_cadence_and_sla() -> None:
    old_init = ema_t.init_ema_t_tables
    old_scan_rows = ema_t._scan_runs_for_report
    old_quote_rows = ema_t._quote_audit_for_report
    old_scan_status = ema_t.scan_runtime_status
    old_runtime_advice = ema_t.runtime_advice
    old_live_admission = ema_t.live_admission_status
    old_market_now = ema_t.market_now
    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t.market_now = lambda: datetime(2026, 6, 26, 10, 0, 10, tzinfo=ema_t.MARKET_TZ)
        ema_t._scan_runs_for_report = lambda trade_date, limit: [
            {
                "id": 2,
                "success": True,
                "processed_quotes": 2,
                "skipped_quotes": 0,
                "n_actions": 1,
                "n_success": 1,
                "started_at": "2026-06-26T10:00:05+08:00",
                "finished_at": "2026-06-26T10:00:05.300000+08:00",
                "duration_ms": 300,
                "result": {
                    "accounts": [
                        {
                            "account_name": "Test EMA",
                            "actions": [{"code": "603283", "signal": "sell_high", "success": True}],
                            "observations": [{"code": "603283", "signal": "sell_high"}],
                        }
                    ]
                },
            },
            {
                "id": 1,
                "success": True,
                "processed_quotes": 2,
                "skipped_quotes": 0,
                "n_actions": 0,
                "n_success": 0,
                "started_at": "2026-06-26T10:00:00+08:00",
                "finished_at": "2026-06-26T10:00:00.250000+08:00",
                "duration_ms": 250,
                "result": {"accounts": []},
            },
        ]
        ema_t._quote_audit_for_report = lambda trade_date, limit: [
            {
                "scan_run_id": 1,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 1,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:00+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:00+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:05+08:00",
                "quote_age_seconds": 3,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
            {
                "scan_run_id": 2,
                "code": "600667",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": "2026-06-26T10:00:05+08:00",
                "quote_age_seconds": 4,
                "created_at": "2026-06-26T10:00:05+08:00",
            },
        ]
        ema_t.scan_runtime_status = lambda limit=100: {
            "success": True,
            "last_run": {"id": 2},
            "runs": [],
            "health": {"ok": True, "status": "ok", "message": "5s scan loop is healthy"},
        }
        ema_t.runtime_advice = lambda account_names=None: {"level": "ready", "action": "scan", "message": "ready"}
        ema_t.live_admission_status = lambda adapter="broker", account_names=None, quote_audit_limit=240: {
            "status": "go",
            "action": "trade_allowed",
            "allowed": True,
            "reasons": ["ready"],
        }
        result = ema_t.realtime_diagnostics(trade_date="2026-06-26", account_names=["Test EMA"], limit=10)
        assert result["status"] == "ready"
        assert result["summary"]["scan_runs"] == 2
        assert result["summary"]["scan_interval_ok"] is True
        assert result["summary"]["quote_sla_ok"] is True
        assert result["summary"]["quote_update_ok"] is True
        assert result["scan_interval_summary"]["avg_interval_seconds"] == 5.0
        assert result["scan_interval_summary"]["p95_interval_seconds"] == 5.0
        assert result["quote_summary"]["fresh_rate"] == 100.0
        assert result["quote_update_summary"]["max_update_gap_seconds"] == 5.0
        assert result["recent_actions"][0]["signal"] == "sell_high"
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._scan_runs_for_report = old_scan_rows
        ema_t._quote_audit_for_report = old_quote_rows
        ema_t.scan_runtime_status = old_scan_status
        ema_t.runtime_advice = old_runtime_advice
        ema_t.live_admission_status = old_live_admission
        ema_t.market_now = old_market_now


def check_rolling_session_acceptance_ready_and_off_session_hold() -> None:
    old_init = ema_t.init_ema_t_tables
    old_scan_rows = ema_t._scan_runs_for_report
    old_quote_rows = ema_t._quote_audit_for_report
    old_market_now = ema_t.market_now

    try:
        ema_t.init_ema_t_tables = lambda: None
        ema_t.market_now = lambda: datetime(2026, 6, 26, 10, 5, 0, tzinfo=ema_t.MARKET_TZ)
        scan_rows = []
        quote_rows = []
        for idx in range(60):
            second = idx * 5
            minute = second // 60
            sec = second % 60
            started = f"2026-06-26T10:{minute:02d}:{sec:02d}+08:00"
            scan_rows.append({
                "id": idx + 1,
                "success": True,
                "processed_quotes": 6,
                "skipped_quotes": 0,
                "n_actions": 1 if idx == 10 else 0,
                "n_success": 1 if idx == 10 else 0,
                "started_at": started,
                "finished_at": started,
                "duration_ms": 200,
                "result": {
                    "accounts": [
                        {
                            "account_name": "Test EMA",
                            "actions": [{"code": "603283", "signal": "sell_high", "success": True}] if idx == 10 else [],
                            "observations": [{"code": "603283", "signal": "sell_high"}] if idx == 10 else [],
                        }
                    ]
                },
            })
            quote_rows.append({
                "scan_run_id": idx + 1,
                "code": "603283",
                "status": "fresh",
                "fresh": True,
                "quote_datetime": started,
                "quote_age_seconds": 3,
                "created_at": started,
                "market_session": True,
            })
        ema_t._scan_runs_for_report = lambda trade_date, limit: list(reversed(scan_rows))
        ema_t._quote_audit_for_report = lambda trade_date, limit: list(reversed(quote_rows))

        result = ema_t.rolling_session_acceptance(window_minutes=5, trade_date="2026-06-26")
        assert result["status"] == "ready"
        assert result["ready"] is True
        assert result["summary"]["scan_runs"] == 60
        assert result["summary"]["min_required_runs"] >= 40
        assert result["quote_summary"]["fresh_rate"] == 100.0
        assert result["quote_update_summary"]["ok"] is True
        assert result["recent_actions"][0]["signal"] == "sell_high"

        ema_t.market_now = lambda: datetime(2026, 6, 26, 8, 30, 0, tzinfo=ema_t.MARKET_TZ)
        off_session = ema_t.rolling_session_acceptance(window_minutes=5, trade_date="2026-06-26")
        assert off_session["status"] == "hold"
        assert all(check["status"] == "hold" for check in off_session["checks"])
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t._scan_runs_for_report = old_scan_rows
        ema_t._quote_audit_for_report = old_quote_rows
        ema_t.market_now = old_market_now


def check_session_acceptance_snapshot_persistence() -> None:
    old_db_path = ema_t.DB_PATH
    old_acceptance = ema_t.rolling_session_acceptance
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            ema_t.DB_PATH = Path(tmpdir) / "ema_t_test.db"
            ema_t.init_ema_t_tables()
            ema_t.rolling_session_acceptance = lambda window_minutes=5, account_names=None, trade_date=None, limit=1000: {
                "success": True,
                "trade_date": "2026-06-26",
                "generated_at": "2026-06-26T10:05:00+08:00",
                "window_minutes": window_minutes,
                "window_start": "2026-06-26T10:00:00+08:00",
                "window_end": "2026-06-26T10:05:00+08:00",
                "market_session": True,
                "status": "ready",
                "ready": True,
                "message": "ok",
                "summary": {
                    "scan_runs": 60,
                    "min_required_runs": 48,
                    "scan_success_rate": 100.0,
                    "actions": 1,
                    "successful_actions": 1,
                },
                "scan_interval_summary": {"p95_interval_seconds": 5.0},
                "quote_summary": {"fresh_rate": 100.0},
                "checks": [],
            }
            recorded = ema_t.record_session_acceptance_snapshot(trigger="test", window_minutes=5)
            assert recorded["success"] is True
            assert recorded["snapshot_id"] == 1
            snapshots = ema_t.session_acceptance_snapshots(trade_date="2026-06-26", limit=10)
            assert snapshots["summary"]["total"] == 1
            assert snapshots["summary"]["ready"] == 1
            assert snapshots["latest"]["status"] == "ready"
            assert snapshots["latest"]["scan_runs"] == 60
            assert snapshots["latest"]["result"]["ready"] is True
    finally:
        ema_t.DB_PATH = old_db_path
        ema_t.rolling_session_acceptance = old_acceptance


def check_realtime_paper_audit_reports_goal_readiness() -> None:
    old_init = ema_t.init_ema_t_tables
    old_watchlist = ema_t.discover_tradingview_a_share_watchlist
    old_managed = ema_t.managed_accounts_status
    old_diagnostics = ema_t.realtime_diagnostics
    old_runtime = ema_t.runtime_advice
    old_admission = ema_t.live_admission_status

    codes = ema_t.DEFAULT_CODES

    def account_item(name: str, threshold: float, crosses: int, net_pnl: float, net_win_rate: float) -> dict:
        positions = [{"code": code, "shares": 500} for code in codes]
        for position in positions:
            if position["code"] == "600667":
                position["shares"] = 400
        states = [{"code": code, "phase": "neutral", "opened_side": None} for code in codes]
        for state in states:
            if state["code"] == "600667":
                state.update({"phase": "wait_rebuy", "opened_side": "high_sell"})
        return {
            "success": True,
            "account_name": name,
            "status": {
                "account": {"id": len(name), "name": name},
                "params": {
                    "codes": codes,
                    "ema_span": 20,
                    "threshold_pct": threshold,
                    "required_crosses": crosses,
                    "t_lot": 100,
                    "initial_lots": 5,
                    "max_daily_t": 5,
                    "lookback_days": 10,
                    "execution_adapter": "paper",
                    "t_enabled_codes": codes,
                },
                "positions": positions,
                "states": states,
                "today_limit": {"opened_cycles": 1, "completed_cycles": 0, "orders": 1},
                "cycle_summary": {"net_pnl": net_pnl, "net_win_rate": net_win_rate},
            },
        }

    ema_t.init_ema_t_tables = lambda: None
    ema_t.discover_tradingview_a_share_watchlist = lambda: {
        "success": True,
        "codes": codes,
        "section": "###A股",
    }
    ema_t.managed_accounts_status = lambda account_names=None: {
        "success": True,
        "accounts": [
            account_item(ema_t.DEFAULT_ACCOUNT_NAME, 3.0, 2, -2339.04, 48.15),
            account_item(ema_t.OPTIMIZED_ACCOUNT_NAME, 3.5, 2, 4370.64, 50.0),
            account_item(ema_t.WIN_RATE_ACCOUNT_NAME, 2.0, 4, 2144.61, 68.0),
            account_item(ema_t.ROBUST_ACCOUNT_NAME, 3.0, 3, 4064.65, 72.73),
        ],
    }
    ema_t.realtime_diagnostics = lambda trade_date=None, account_names=None, limit=160: {
        "success": True,
        "trade_date": trade_date or "2026-06-26",
        "generated_at": "2026-06-26T08:00:00+08:00",
        "market_session": False,
        "status": "off_session",
        "ready": False,
        "message": "Outside A-share trading session",
        "summary": {"scan_interval_ok": True, "quote_sla_ok": True},
        "scan_interval_summary": {"target_interval_seconds": 5},
        "quote_summary": {"total": 0, "fresh": 0, "fresh_rate": 0},
        "runtime_advice": {"level": "off_session", "action": "monitor", "message": "off session"},
        "live_admission": {"status": "block", "action": "trade_blocked", "allowed": False, "message": "off session"},
    }
    ema_t.runtime_advice = lambda account_names=None: {
        "success": True,
        "level": "off_session",
        "action": "monitor",
        "message": "off session",
        "warnings": ["one open cycle"],
    }
    ema_t.live_admission_status = lambda adapter="broker", account_names=None, quote_audit_limit=240: {
        "success": True,
        "status": "block",
        "action": "trade_blocked",
        "allowed": False,
        "reasons": ["off session"],
    }

    try:
        result = ema_t.realtime_paper_audit(
            trade_date="2026-06-26",
            scheduler_status={
                "success": True,
                "running": True,
                "enabled": True,
                "interval_seconds": 5,
                "jobs": [
                    {"id": "ema_t_live_scan_0930", "exists": True, "enabled": True, "next_run": "2026-06-26 09:30:00+08:00"},
                    {"id": "ema_t_live_scan_pm", "exists": True, "enabled": True, "next_run": "2026-06-26 13:00:00+08:00"},
                ],
                "last_run": {"id": 7},
                "scan_health": {"ok": True, "status": "off_session"},
            },
        )
        checks = {item["key"]: item for item in result["checks"]}
        assert result["status"] == "hold"
        assert checks["baseline_params"]["status"] == "pass"
        assert checks["watchlist_sync"]["status"] == "pass"
        assert checks["seed_positions"]["status"] == "pass"
        assert checks["daily_t_limit"]["status"] == "pass"
        assert checks["scheduler_5s"]["status"] == "pass"
        assert checks["quote_sla"]["status"] == "hold"
        assert checks["optimization_variants"]["details"]["best_net"]["account_name"] == ema_t.OPTIMIZED_ACCOUNT_NAME
        assert checks["optimization_variants"]["details"]["best_win_rate"]["account_name"] == ema_t.ROBUST_ACCOUNT_NAME
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t.discover_tradingview_a_share_watchlist = old_watchlist
        ema_t.managed_accounts_status = old_managed
        ema_t.realtime_diagnostics = old_diagnostics
        ema_t.runtime_advice = old_runtime
        ema_t.live_admission_status = old_admission


def check_paper_champion_report_ranks_shadow_candidates() -> None:
    old_init = ema_t.init_ema_t_tables
    old_managed = ema_t.managed_accounts_status
    codes = ema_t.DEFAULT_CODES

    def item(name: str, net_pnl: float, net_win_rate: float, closed: int, open_cycle: bool, threshold: float, crosses: int) -> dict:
        states = [{"code": code, "phase": "neutral", "opened_side": None} for code in codes]
        if open_cycle:
            states[0].update({"phase": "wait_rebuy", "opened_side": "high_sell", "opened_price": 22.0})
        return {
            "success": True,
            "account_name": name,
            "status": {
                "account": {"id": len(name), "name": name},
                "params": {
                    "codes": codes,
                    "ema_span": 20,
                    "threshold_pct": threshold,
                    "required_crosses": crosses,
                    "entry_wait_minutes": 0,
                    "stop_open_before_close_minutes": 0,
                    "max_daily_t": 5,
                    "t_enabled_codes": codes if name != ema_t.ROBUST_ACCOUNT_NAME else codes[:-1],
                },
                "states": states,
                "cycle_summary": {
                    "total": closed + int(open_cycle),
                    "closed": closed,
                    "wins": int(closed * net_win_rate / 100),
                    "net_wins": int(closed * net_win_rate / 100),
                    "net_win_rate": net_win_rate,
                    "net_pnl": net_pnl,
                },
            },
        }

    ema_t.init_ema_t_tables = lambda: None
    ema_t.managed_accounts_status = lambda account_names=None: {
        "success": True,
        "accounts": [
            item(ema_t.DEFAULT_ACCOUNT_NAME, -2339.04, 48.15, 27, True, 3.0, 2),
            item(ema_t.OPTIMIZED_ACCOUNT_NAME, 4370.64, 50.0, 20, True, 3.5, 2),
            item(ema_t.WIN_RATE_ACCOUNT_NAME, 2144.61, 68.0, 25, False, 2.0, 4),
            item(ema_t.ROBUST_ACCOUNT_NAME, 4064.65, 72.73, 11, True, 3.0, 3),
        ],
    }

    try:
        result = ema_t.paper_champion_report()
        assert result["success"] is True
        assert result["champion"]["account_name"] == ema_t.ROBUST_ACCOUNT_NAME
        assert result["best_net"]["account_name"] == ema_t.OPTIMIZED_ACCOUNT_NAME
        assert result["best_win_rate"]["account_name"] == ema_t.ROBUST_ACCOUNT_NAME
        assert result["clean_migration_candidate"]["account_name"] == ema_t.WIN_RATE_ACCOUNT_NAME
        assert result["champion"]["migration_status"] == "hold_open_cycle"
        assert result["ranked"][0]["score"] >= result["ranked"][1]["score"]
    finally:
        ema_t.init_ema_t_tables = old_init
        ema_t.managed_accounts_status = old_managed


def _patch_live_admission_context(
    quote_summary: dict,
    adapter_ready: bool = True,
    session_status: str = "ready",
) -> tuple:
    old_runtime_advice = ema_t.runtime_advice
    old_readiness = ema_t.realtime_readiness
    old_scan_status = ema_t.scan_runtime_status
    old_quote_audit = ema_t.quote_audit_status
    old_session_acceptance = ema_t.rolling_session_acceptance
    old_quote_provider_status = ema_t.quote_provider_status
    old_adapter_status = ema_t.execution_adapter_status
    old_broker_preflight = ema_t.broker_bridge_preflight
    old_broker_account = ema_t.broker_account_reconcile
    old_broker_order_status = ema_t.broker_order_status_status
    old_pending_summary = ema_t._pending_live_order_summary

    ema_t.runtime_advice = lambda account_names=None: {
        "success": True,
        "level": "ready",
        "action": "scan",
        "message": "ready",
        "accounts": [],
    }
    ema_t.realtime_readiness = lambda account_name=ema_t.DEFAULT_ACCOUNT_NAME: {
        "success": True,
        "account_ready": True,
        "live_data_ready": True,
        "execution_ready": True,
        "market_session": True,
    }
    ema_t.scan_runtime_status = lambda limit=5: {
        "success": True,
        "health": {
            "ok": True,
            "status": "ok",
            "message": "5s scan loop is healthy",
            "market_session": True,
            "target_interval_seconds": ema_t.REALTIME_SCAN_INTERVAL_SECONDS,
            "fresh_quote_max_age_seconds": ema_t.FRESH_QUOTE_MAX_AGE_SECONDS,
            "stale_after_seconds": ema_t.SCAN_STALE_AFTER_SECONDS,
            "now": "2026-06-26 10:00:05",
        },
    }
    ema_t.quote_audit_status = lambda limit=240: {
        "success": True,
        "summary": quote_summary,
        "checks": [],
    }
    ema_t.rolling_session_acceptance = lambda window_minutes=5, account_names=None, trade_date=None, limit=1000: {
        "success": True,
        "trade_date": "2026-06-26",
        "generated_at": "2026-06-26T10:00:05+08:00",
        "window_minutes": window_minutes,
        "market_session": True,
        "status": session_status,
        "ready": session_status == "ready",
        "message": "session ready" if session_status == "ready" else "session gate not ready",
        "summary": {
            "expected_runs": 60,
            "min_required_runs": 48,
            "scan_runs": 60 if session_status == "ready" else 20,
            "successful_scans": 60 if session_status == "ready" else 20,
            "scan_success_rate": 100.0 if session_status == "ready" else 100.0,
            "actions": 0,
            "successful_actions": 0,
        },
        "checks": [
            {
                "key": "scan_count",
                "status": "pass" if session_status == "ready" else "fail",
                "message": "session ready" if session_status == "ready" else "too few scans",
            }
        ],
        "scan_interval_summary": {"p95_interval_seconds": 5.0 if session_status == "ready" else 12.0},
        "quote_summary": quote_summary,
    }
    ema_t.quote_provider_status = lambda provider=None: {
        "provider": "tencent",
        "ready": True,
        "status": "tencent_snapshot",
        "mode": "public_snapshot",
        "source": "tencent_realtime",
        "message": "ready",
        "supported_providers": ["tencent", "bridge"],
        "quote_cmd_configured": False,
        "required_env": {
            "provider": ema_t.QUOTE_PROVIDER_ENV,
            "quote_cmd": ema_t.QUOTE_CMD_ENV,
        },
        "target_interval_seconds": ema_t.REALTIME_SCAN_INTERVAL_SECONDS,
        "fresh_quote_max_age_seconds": ema_t.FRESH_QUOTE_MAX_AGE_SECONDS,
    }
    ema_t.execution_adapter_status = lambda adapter=None: {
        "adapter": adapter or "broker",
        "ready": adapter_ready,
        "status": "live_ready" if adapter_ready else "not_ready",
        "mode": "live",
        "message": "ready" if adapter_ready else "not ready",
        "supported_adapters": ["paper", "broker", "live_broker"],
        "live_trading_enabled": adapter_ready,
        "broker_order_cmd_configured": adapter_ready,
        "broker_account_cmd_configured": adapter_ready,
        "required_env": {
            "enable": ema_t.LIVE_TRADING_ENABLED_ENV,
            "confirm": ema_t.LIVE_TRADING_CONFIRM_ENV,
            "broker_order_cmd": ema_t.BROKER_ORDER_CMD_ENV,
            "broker_account_cmd": ema_t.BROKER_ACCOUNT_CMD_ENV,
            "broker_order_status_cmd": ema_t.BROKER_ORDER_STATUS_CMD_ENV,
        },
    }
    ema_t.broker_bridge_preflight = lambda adapter="broker", account_id=None, enforce_runtime_guard=True: {
        "success": adapter_ready,
        "adapter": adapter,
        "adapter_status": ema_t.execution_adapter_status(adapter),
        "broker_response": {"ok": True} if adapter_ready else None,
        "error": None if adapter_ready else "not ready",
    }
    ema_t.broker_account_reconcile = lambda adapter="broker", account_name=ema_t.DEFAULT_ACCOUNT_NAME, codes=None: {
        "success": adapter_ready,
        "ready": adapter_ready,
        "status": "ready" if adapter_ready else "error",
        "message": "ready" if adapter_ready else "not ready",
        "summary": {"aligned_codes": 1, "blocking_issues": 0 if adapter_ready else 1},
    }
    ema_t.broker_order_status_status = lambda adapter="broker": {
        "success": True,
        "adapter": adapter,
        "ready": adapter_ready,
        "status": "ready" if adapter_ready else "order_status_cmd_missing",
        "message": "ready" if adapter_ready else "not ready",
        "broker_order_status_cmd_configured": adapter_ready,
        "required_env": {"broker_order_status_cmd": ema_t.BROKER_ORDER_STATUS_CMD_ENV},
        "timeout_seconds": ema_t.BROKER_ORDER_STATUS_TIMEOUT_SECONDS,
    }
    ema_t._pending_live_order_summary = lambda adapter="broker", account_names=None, trade_date=None, limit_per_account=50: {
        "success": True,
        "adapter": adapter,
        "trade_date": trade_date,
        "pending_count": 0,
        "accounts": [],
    }
    return (
        old_runtime_advice,
        old_readiness,
        old_scan_status,
        old_quote_audit,
        old_session_acceptance,
        old_quote_provider_status,
        old_adapter_status,
        old_broker_preflight,
        old_broker_account,
        old_broker_order_status,
        old_pending_summary,
    )


def _restore_live_admission_context(old: tuple) -> None:
    (
        ema_t.runtime_advice,
        ema_t.realtime_readiness,
        ema_t.scan_runtime_status,
        ema_t.quote_audit_status,
        ema_t.rolling_session_acceptance,
        ema_t.quote_provider_status,
        ema_t.execution_adapter_status,
        ema_t.broker_bridge_preflight,
        ema_t.broker_account_reconcile,
        ema_t.broker_order_status_status,
        ema_t._pending_live_order_summary,
    ) = old


def check_live_admission_go_when_all_ready() -> None:
    old = _patch_live_admission_context({
        "total": 120,
        "fresh": 120,
        "fresh_rate": 100.0,
        "status_counts": {"fresh": 120},
        "max_age_seconds": 5,
        "avg_age_seconds": 3.0,
    })
    try:
        result = ema_t.live_admission_status(adapter="broker")
        assert result["status"] == "go"
        assert result["allowed"] is True
    finally:
        _restore_live_admission_context(old)


def check_live_admission_blocks_bad_quote_sla() -> None:
    old = _patch_live_admission_context({
        "total": 120,
        "fresh": 96,
        "fresh_rate": 80.0,
        "status_counts": {"fresh": 96, "stale": 24},
        "max_age_seconds": 30,
        "avg_age_seconds": 8.0,
    })
    try:
        result = ema_t.live_admission_status(adapter="broker")
        assert result["status"] == "block"
        assert result["allowed"] is False
        assert any("Quote SLA" in reason for reason in result["reasons"])
        assert any("Quote max lag" in reason for reason in result["reasons"])
    finally:
        _restore_live_admission_context(old)


def check_live_admission_blocks_bad_session_gate() -> None:
    old = _patch_live_admission_context({
        "total": 120,
        "fresh": 120,
        "fresh_rate": 100.0,
        "status_counts": {"fresh": 120},
        "max_age_seconds": 5,
        "avg_age_seconds": 3.0,
    }, session_status="scan_gap")
    try:
        result = ema_t.live_admission_status(adapter="broker")
        assert result["status"] == "block"
        assert result["allowed"] is False
        assert result["session_acceptance"]["status"] == "scan_gap"
        assert any("session gate" in reason.lower() or "session" in reason.lower() for reason in result["reasons"])
    finally:
        _restore_live_admission_context(old)


def check_go_live_report_shadow_ready_but_live_gated() -> None:
    old = _patch_live_admission_context({
        "total": 120,
        "fresh": 120,
        "fresh_rate": 100.0,
        "status_counts": {"fresh": 120},
        "max_age_seconds": 5,
        "avg_age_seconds": 3.0,
    }, adapter_ready=False)
    old_champion = ema_t.paper_champion_report
    old_diagnostics = ema_t.realtime_diagnostics
    old_audit = ema_t.realtime_paper_audit
    old_snapshots = ema_t.session_acceptance_snapshots
    old_watchlist = ema_t.discover_tradingview_a_share_watchlist
    try:
        clean_candidate = {
            "account_name": ema_t.WIN_RATE_ACCOUNT_NAME,
            "migration_status": "ready",
            "migration_message": "No open T cycle; can be shadowed cleanly.",
        }
        ema_t.paper_champion_report = lambda account_names=None: {
            "success": True,
            "champion": clean_candidate,
            "clean_migration_candidate": clean_candidate,
            "warnings": [],
            "ranked": [clean_candidate],
        }
        ema_t.realtime_diagnostics = lambda trade_date=None, account_names=None, limit=160: {
            "success": True,
            "market_session": True,
            "status": "ready",
            "ready": True,
            "message": "5s scan cadence and quote SLA are healthy.",
            "summary": {"scan_interval_ok": True, "quote_sla_ok": True},
            "scan_interval_summary": {"p95_interval_seconds": 5.0},
            "quote_summary": {"fresh_rate": 100.0, "max_age_seconds": 5},
        }
        ema_t.realtime_paper_audit = lambda trade_date=None, account_names=None, scheduler_status=None, limit=160: {
            "success": True,
            "market_session": True,
            "status": "ready",
            "ready": True,
            "message": "EMA20 paper live run is ready.",
            "summary": {"checks": 8, "passed": 8, "held": 0, "failed": 0},
        }
        ema_t.session_acceptance_snapshots = lambda trade_date=None, limit=20: {
            "success": True,
            "trade_date": "2026-06-26",
            "latest": None,
            "snapshots": [],
            "summary": {"total": 0, "ready": 0, "hold": 0, "fail": 0},
        }
        ema_t.discover_tradingview_a_share_watchlist = lambda: {
            "success": True,
            "codes": ["603283"],
            "source": "test",
        }
        scheduler_status = {
            "success": True,
            "running": True,
            "enabled": True,
            "interval_seconds": ema_t.REALTIME_SCAN_INTERVAL_SECONDS,
            "jobs": [{"id": "scan", "exists": True, "enabled": True, "next_run": "2026-06-26 10:00:05+08:00"}],
            "acceptance_jobs": [{"id": "gate", "exists": True, "enabled": True, "next_run": "2026-06-26 10:00:30+08:00"}],
        }
        result = ema_t.go_live_readiness_report(adapter="broker", scheduler_status=scheduler_status)
        assert result["status"] == "shadow_ready"
        assert result["shadow_ready"] is True
        assert result["live_ready"] is False
        assert result["recommended"]["shadow_account"] == ema_t.WIN_RATE_ACCOUNT_NAME
        assert any(check["key"] == "live_admission" and check["status"] == "fail" for check in result["checks"])
    finally:
        ema_t.paper_champion_report = old_champion
        ema_t.realtime_diagnostics = old_diagnostics
        ema_t.realtime_paper_audit = old_audit
        ema_t.session_acceptance_snapshots = old_snapshots
        ema_t.discover_tradingview_a_share_watchlist = old_watchlist
        _restore_live_admission_context(old)


def check_go_live_report_snapshot_persistence() -> None:
    old_db_path = ema_t.DB_PATH
    old_report = ema_t.go_live_readiness_report
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            ema_t.DB_PATH = Path(tmpdir) / "ema_t_test.db"
            ema_t.init_ema_t_tables()
            ema_t.go_live_readiness_report = lambda adapter="broker", account_names=None, window_minutes=5, quote_audit_limit=240, record_snapshot=False, scheduler_status=None: {
                "success": True,
                "generated_at": "2026-06-26T10:05:15+08:00",
                "trade_date": "2026-06-26",
                "market_session": True,
                "status": "shadow_ready",
                "shadow_ready": True,
                "live_ready": False,
                "message": "Paper/shadow run is ready; broker live admission is still gated.",
                "summary": {"checks": 6, "passed": 5, "held": 0, "failed": 1},
                "recommended": {
                    "shadow_account": ema_t.WIN_RATE_ACCOUNT_NAME,
                    "live_account": None,
                    "champion_account": ema_t.ROBUST_ACCOUNT_NAME,
                },
                "session_acceptance": {"status": "ready"},
                "live_admission": {"status": "block"},
                "checks": [],
                "next_actions": [],
            }
            recorded = ema_t.record_go_live_readiness_report(trigger="test")
            snapshots = ema_t.go_live_report_snapshots(trade_date="2026-06-26", limit=5)
            latest = snapshots["latest"]
        finally:
            ema_t.DB_PATH = old_db_path
            ema_t.go_live_readiness_report = old_report

    assert recorded["success"] is True
    assert recorded["report_id"] == 1
    assert latest["status"] == "shadow_ready"
    assert latest["shadow_ready"] is True
    assert latest["live_ready"] is False
    assert latest["shadow_account"] == ema_t.WIN_RATE_ACCOUNT_NAME
    assert latest["session_status"] == "ready"
    assert snapshots["summary"]["shadow_ready"] == 1
    assert snapshots["summary"]["live_ready"] == 0


def check_live_admission_blocks_pending_without_order_status_bridge() -> None:
    old = _patch_live_admission_context({
        "total": 120,
        "fresh": 120,
        "fresh_rate": 100.0,
        "status_counts": {"fresh": 120},
        "max_age_seconds": 5,
        "avg_age_seconds": 3.0,
    })
    try:
        ema_t.broker_order_status_status = lambda adapter="broker": {
            "success": True,
            "adapter": adapter,
            "ready": False,
            "status": "order_status_cmd_missing",
            "message": "order status bridge missing",
            "broker_order_status_cmd_configured": False,
            "required_env": {"broker_order_status_cmd": ema_t.BROKER_ORDER_STATUS_CMD_ENV},
        }
        ema_t._pending_live_order_summary = lambda adapter="broker", account_names=None, trade_date=None, limit_per_account=50: {
            "success": True,
            "adapter": adapter,
            "trade_date": trade_date,
            "pending_count": 1,
            "accounts": [
                {
                    "account_name": ema_t.ROBUST_ACCOUNT_NAME,
                    "account_id": 17,
                    "exists": True,
                    "pending_count": 1,
                    "codes": ["603283"],
                    "by_code": {"603283": 1},
                    "orders": [{"code": "603283", "client_order_id": "EMAT-test"}],
                }
            ],
        }
        result = ema_t.live_admission_status(adapter="broker")
        assert result["status"] == "block"
        assert result["allowed"] is False
        assert result["broker_order_status"]["ready"] is False
        assert result["pending_orders"]["pending_count"] == 1
        assert any("pending live EMA-T order" in reason for reason in result["reasons"])
    finally:
        _restore_live_admission_context(old)


def main() -> None:
    checks = [
        check_high_sell_then_wait_rebuy,
        check_low_buy_then_wait_resell,
        check_daily_open_limit,
        check_entry_filter_blocks_only_opening_legs,
        check_rejected_live_order_does_not_advance_phase,
        check_live_accepted_unfilled_order_does_not_advance_cycle,
        check_live_pending_order_blocks_duplicate_submit,
        check_live_filled_order_advances_cycle,
        check_broker_order_status_reconcile_filled_opening_cycle,
        check_broker_order_status_reconcile_rejected_order,
        check_broker_order_status_reconcile_partial_stays_pending,
        check_broker_bridge_command_contract,
        check_http_bridge_forwards_quote_payload,
        check_http_gateway_sim_exercises_all_bridge_routes,
        check_quote_feed_server_serves_pushed_quotes_through_http_bridge,
        check_quote_feed_publisher_replays_file_snapshot,
        check_quote_feed_publisher_replays_xtquant_stub_ticks,
        check_quote_feed_status_reports_coverage,
        check_live_evidence_monitor_summarizes_api_status,
        check_live_evidence_status_reads_latest_artifact,
        check_bridge_contract_rehearsal_uses_http_gateway,
        check_broker_bridge_preflight_contract,
        check_broker_account_status_missing_cmd,
        check_broker_account_reconcile_contract,
        check_broker_account_reconcile_detects_short_base,
        check_broker_preflight_guard_blocks_when_runtime_paused,
        check_live_runtime_guard_blocks_orders,
        check_live_runtime_guard_allows_ready_orders,
        check_live_risk_review_blocks_oversized_order,
        check_historical_scan_blocks_live_adapter,
        check_simulation_blocks_seed_day_sell,
        check_per_code_cycle_summary_identifies_drags,
        check_t_enabled_codes_preserve_base_but_skip_new_t,
        check_active_t_codes_exclude_drag_stocks,
        check_quote_freshness_classification,
        check_quote_audit_summary_counts,
        check_quote_update_cadence_summary_detects_5s_updates,
        check_tradingview_cache_scan_tolerates_missing_files,
        check_scheduler_startup_catchup_env_gate,
        check_quote_provider_status_defaults,
        check_bridge_quote_provider_contract,
        check_xtquant_quote_bridge_stub_contract,
        check_xtquant_broker_bridge_stub_contracts,
        check_live_preflight_cli_accepts_ready_api,
        check_live_preflight_blocks_not_ready_success,
        check_quote_soak_passes_advancing_5s_timestamps,
        check_quote_soak_blocks_duplicate_timestamps,
        check_quote_provider_preflight_passes_fresh_quotes,
        check_quote_provider_preflight_fails_bad_quotes,
        check_managed_live_scan_shares_quote_fetch,
        check_managed_accounts_status_compact_strips_heavy_history,
        check_shadow_report_aggregates_scan_evidence,
        check_shadow_report_watches_duplicate_quote_timestamps,
        check_realtime_diagnostics_reports_5s_cadence_and_sla,
        check_rolling_session_acceptance_ready_and_off_session_hold,
        check_session_acceptance_snapshot_persistence,
        check_realtime_paper_audit_reports_goal_readiness,
        check_paper_champion_report_ranks_shadow_candidates,
        check_live_admission_go_when_all_ready,
        check_live_admission_blocks_bad_quote_sla,
        check_live_admission_blocks_bad_session_gate,
        check_go_live_report_shadow_ready_but_live_gated,
        check_go_live_report_snapshot_persistence,
        check_live_admission_blocks_pending_without_order_status_bridge,
    ]
    for check in checks:
        check()
        print(f"ok {check.__name__}")
    print(f"passed {len(checks)} EMA T invariant checks")


if __name__ == "__main__":
    main()
