"""Paper trading models - accounts, positions, orders, trades."""

from __future__ import annotations

import sqlite3
import json
from datetime import datetime, date
from app.core.config import DATA_DIR

DB_PATH = DATA_DIR / "quat_master.db"


def init_paper_tables():
    """Create paper trading tables if they don't exist."""
    conn = get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS paper_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            initial_cash REAL NOT NULL DEFAULT 100000,
            cash REAL NOT NULL DEFAULT 100000,
            strategy TEXT DEFAULT 'auction_gap',
            strategy_params TEXT DEFAULT '{}',
            auto_run INTEGER DEFAULT 1,
            start_date TEXT,
            created_at TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            stop_loss_pct REAL DEFAULT -8.0,
            take_profit_pct REAL DEFAULT 25.0,
            max_position_pct REAL DEFAULT 20.0,
            max_positions INTEGER DEFAULT 5,
            buy_time TEXT DEFAULT '09:30',
            sell_time TEXT DEFAULT '14:50',
            position_ratio REAL DEFAULT 0.5
        );

        CREATE TABLE IF NOT EXISTS paper_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            code TEXT NOT NULL,
            name TEXT,
            shares INTEGER NOT NULL,
            avg_cost REAL NOT NULL,
            buy_date TEXT NOT NULL,
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id),
            UNIQUE(account_id, code)
        );

        CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            code TEXT NOT NULL,
            name TEXT,
            direction TEXT NOT NULL,
            price REAL NOT NULL,
            shares INTEGER NOT NULL,
            amount REAL NOT NULL,
            commission REAL DEFAULT 0,
            trade_date TEXT NOT NULL,
            trade_time TEXT NOT NULL,
            reason TEXT,
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id)
        );

        CREATE TABLE IF NOT EXISTS paper_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            trade_date TEXT NOT NULL,
            nav REAL NOT NULL,
            cash REAL NOT NULL,
            market_value REAL NOT NULL,
            n_positions INTEGER DEFAULT 0,
            daily_pnl REAL DEFAULT 0,
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id),
            UNIQUE(account_id, trade_date)
        );

        CREATE TABLE IF NOT EXISTS paper_deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            deposit_date TEXT NOT NULL,
            note TEXT,
            FOREIGN KEY (account_id) REFERENCES paper_accounts(id)
        );
    """)
    _ensure_columns(conn, "paper_positions", {
        "peak_price": "REAL",
        "target_price": "REAL",
        "stop_price": "REAL",
    })
    conn.commit()
    conn.close()


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _ensure_columns(conn, table: str, columns: dict[str, str]):
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


# ============ Account Operations ============

def create_account(name: str, initial_cash: float = 100000,
                   strategy: str = "auction_gap", params: dict = None,
                   start_date: str = None) -> int:
    conn = get_conn()
    now = datetime.now().isoformat()
    if start_date is None:
        start_date = date.today().isoformat()
    conn.execute(
        """INSERT INTO paper_accounts (name, initial_cash, cash, strategy, strategy_params, start_date, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (name, initial_cash, initial_cash, strategy, json.dumps(params or {}), start_date, now)
    )
    conn.commit()
    account_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return account_id


def get_accounts() -> list[dict]:
    conn = get_conn()
    cursor = conn.execute("SELECT * FROM paper_accounts ORDER BY id")
    cols = [d[0] for d in cursor.description]
    rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_account(account_id: int) -> dict | None:
    conn = get_conn()
    cursor = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,))
    cols = [d[0] for d in cursor.description]
    row = cursor.fetchone()
    conn.close()
    if row:
        return dict(zip(cols, row))
    return None


def deposit(account_id: int, amount: float, note: str = ""):
    conn = get_conn()
    conn.execute("UPDATE paper_accounts SET cash = cash + ? WHERE id = ?", (amount, account_id))
    conn.execute(
        "INSERT INTO paper_deposits (account_id, amount, deposit_date, note) VALUES (?, ?, ?, ?)",
        (account_id, amount, datetime.now().isoformat(), note)
    )
    conn.commit()
    conn.close()


# ============ Trading Operations ============

def buy_stock(account_id: int, code: str, price: float, shares: int,
              trade_date: str = None, reason: str = "manual",
              target_price: float = None, stop_price: float = None,
              trade_time: str = None) -> dict:
    """Buy shares. Returns result dict."""
    conn = get_conn()
    account = _get_account_row(conn, account_id)
    if not account:
        conn.close()
        return {"success": False, "error": "Account not found"}

    amount = price * shares
    commission = max(amount * 0.0003, 5.0)  # 万三佣金，最低5元
    total_cost = amount + commission

    if total_cost > account["cash"]:
        conn.close()
        return {"success": False, "error": f"Insufficient cash. Need {total_cost:.2f}, have {account['cash']:.2f}"}

    # Get stock name
    name_row = conn.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
    stock_name = name_row[0] if name_row else code

    # Deduct cash
    conn.execute("UPDATE paper_accounts SET cash = cash - ? WHERE id = ?", (total_cost, account_id))

    # Update position
    existing = conn.execute(
        "SELECT shares, avg_cost FROM paper_positions WHERE account_id = ? AND code = ?",
        (account_id, code)
    ).fetchone()

    if existing:
        old_shares, old_cost = existing
        new_shares = old_shares + shares
        new_avg = (old_cost * old_shares + price * shares) / new_shares
        conn.execute(
            "UPDATE paper_positions SET shares = ?, avg_cost = ?, target_price = ?, stop_price = ? WHERE account_id = ? AND code = ?",
            (new_shares, new_avg, target_price, stop_price, account_id, code)
        )
    else:
        if trade_date is None:
            trade_date = date.today().isoformat()
        conn.execute(
            "INSERT INTO paper_positions (account_id, code, name, shares, avg_cost, buy_date, target_price, stop_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (account_id, code, stock_name, shares, price, trade_date, target_price, stop_price)
        )

    # Record trade
    now = datetime.now()
    if trade_date is None:
        trade_date = now.strftime("%Y-%m-%d")
    if trade_time is None:
        trade_time = now.strftime("%H:%M:%S")
    conn.execute(
        """INSERT INTO paper_trades (account_id, code, name, direction, price, shares, amount, commission, trade_date, trade_time, reason)
           VALUES (?, ?, ?, 'buy', ?, ?, ?, ?, ?, ?, ?)""",
        (account_id, code, stock_name, price, shares, amount, commission, trade_date, trade_time, reason)
    )

    conn.commit()
    conn.close()
    return {"success": True, "cost": total_cost, "commission": commission}


def sell_stock(account_id: int, code: str, price: float, shares: int = 0,
              trade_date: str = None, reason: str = "manual",
              trade_time: str = None) -> dict:
    """Sell shares. If shares=0, sell all. Enforces T+1 rule."""
    conn = get_conn()

    pos = conn.execute(
        "SELECT shares, avg_cost, name, buy_date FROM paper_positions WHERE account_id = ? AND code = ?",
        (account_id, code)
    ).fetchone()

    if not pos:
        conn.close()
        return {"success": False, "error": f"No position in {code}"}

    # T+1 enforcement: cannot sell on the same day as buy
    if trade_date is None:
        trade_date_check = date.today().isoformat()
    else:
        trade_date_check = trade_date

    buy_date = pos[3] if len(pos) > 3 else None
    if buy_date and buy_date >= trade_date_check:
        conn.close()
        return {"success": False, "error": f"T+1: cannot sell {code} bought on {buy_date} (today={trade_date_check})"}

    pos_shares, avg_cost, stock_name, buy_date = pos
    if shares == 0:
        shares = pos_shares
    if shares > pos_shares:
        conn.close()
        return {"success": False, "error": f"Only have {pos_shares} shares"}

    amount = price * shares
    commission = max(amount * 0.0003, 5.0)
    stamp_tax = amount * 0.0005  # 印花税 万五
    net_proceeds = amount - commission - stamp_tax

    # Add cash
    conn.execute("UPDATE paper_accounts SET cash = cash + ? WHERE id = ?", (net_proceeds, account_id))

    # Update position
    remaining = pos_shares - shares
    if remaining == 0:
        conn.execute("DELETE FROM paper_positions WHERE account_id = ? AND code = ?", (account_id, code))
    else:
        conn.execute(
            "UPDATE paper_positions SET shares = ? WHERE account_id = ? AND code = ?",
            (remaining, account_id, code)
        )

    # Record trade
    now = datetime.now()
    if trade_date is None:
        trade_date = now.strftime("%Y-%m-%d")
    if trade_time is None:
        trade_time = now.strftime("%H:%M:%S")
    pnl = (price - avg_cost) * shares
    conn.execute(
        """INSERT INTO paper_trades (account_id, code, name, direction, price, shares, amount, commission, trade_date, trade_time, reason)
           VALUES (?, ?, ?, 'sell', ?, ?, ?, ?, ?, ?, ?)""",
        (account_id, code, stock_name, price, shares, amount, commission + stamp_tax, trade_date, trade_time, reason)
    )

    conn.commit()
    conn.close()
    return {"success": True, "proceeds": net_proceeds, "pnl": pnl}


def get_positions(account_id: int) -> list[dict]:
    conn = get_conn()
    cursor = conn.execute(
        "SELECT code, name, shares, avg_cost, buy_date, target_price, stop_price FROM paper_positions WHERE account_id = ?",
        (account_id,)
    )
    cols = [d[0] for d in cursor.description]
    rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_trades(account_id: int, limit: int = 50) -> list[dict]:
    conn = get_conn()
    cursor = conn.execute(
        "SELECT * FROM paper_trades WHERE account_id = ? ORDER BY id DESC LIMIT ?",
        (account_id, limit)
    )
    cols = [d[0] for d in cursor.description]
    rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_snapshots(account_id: int, limit: int = 60) -> list[dict]:
    conn = get_conn()
    cursor = conn.execute(
        "SELECT * FROM paper_snapshots WHERE account_id = ? ORDER BY trade_date DESC LIMIT ?",
        (account_id, limit)
    )
    cols = [d[0] for d in cursor.description]
    rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
    conn.close()
    return rows


def take_snapshot(account_id: int, trade_date: str = None):
    """Record daily NAV snapshot."""
    conn = get_conn()
    account = _get_account_row(conn, account_id)
    if not account:
        conn.close()
        return

    if trade_date is None:
        trade_date = date.today().isoformat()

    # Calculate market value of positions
    positions = conn.execute(
        "SELECT code, shares, avg_cost FROM paper_positions WHERE account_id = ?",
        (account_id,)
    ).fetchall()

    market_value = 0
    for code, shares, avg_cost in positions:
        # Get latest price
        price_row = conn.execute(
            "SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1",
            (code,)
        ).fetchone()
        if price_row:
            market_value += price_row[0] * shares
        else:
            market_value += avg_cost * shares  # fallback

    nav = account["cash"] + market_value

    # Get previous NAV for daily PnL
    prev = conn.execute(
        "SELECT nav FROM paper_snapshots WHERE account_id = ? ORDER BY trade_date DESC LIMIT 1",
        (account_id,)
    ).fetchone()
    daily_pnl = nav - prev[0] if prev else 0

    conn.execute(
        """INSERT OR REPLACE INTO paper_snapshots (account_id, trade_date, nav, cash, market_value, n_positions, daily_pnl)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (account_id, trade_date, nav, account["cash"], market_value, len(positions), daily_pnl)
    )
    conn.commit()
    conn.close()


def _get_account_row(conn, account_id: int) -> dict | None:
    cursor = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,))
    cols = [d[0] for d in cursor.description]
    row = cursor.fetchone()
    return dict(zip(cols, row)) if row else None
