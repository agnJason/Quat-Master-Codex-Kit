"""Data status and management API endpoints."""

from fastapi import APIRouter
import sqlite3
import os

from app.core.config import DATA_DIR

router = APIRouter(prefix="/api/data", tags=["data"])


def _get_conn():
    return sqlite3.connect(DATA_DIR / "quat_master.db")


@router.get("/status")
def data_status():
    """Get current data coverage status."""
    db_path = DATA_DIR / "quat_master.db"
    if not db_path.exists():
        return {"status": "no_database"}

    conn = _get_conn()
    result = {}

    tables = [
        ("stocks", "SELECT COUNT(*) as cnt FROM stocks"),
        ("daily_bars", "SELECT COUNT(*) as cnt, MIN(trade_date) as start, MAX(trade_date) as end FROM daily_bars"),
        ("index_daily", "SELECT COUNT(*) as cnt, MIN(trade_date) as start, MAX(trade_date) as end FROM index_daily"),
        ("north_flow", "SELECT COUNT(*) as cnt, MIN(trade_date) as start, MAX(trade_date) as end FROM north_flow"),
        ("daily_basic", "SELECT COUNT(*) as cnt FROM daily_basic"),
    ]

    for table_name, query in tables:
        try:
            cursor = conn.execute(query)
            row = cursor.fetchone()
            cols = [desc[0] for desc in cursor.description]
            result[table_name] = dict(zip(cols, row))
        except Exception:
            result[table_name] = {"error": "table not found"}

    conn.close()

    # DB file size
    result["db_size_mb"] = round(os.path.getsize(db_path) / 1024 / 1024, 1)
    return result


@router.get("/stock/{code}")
def stock_detail(code: str):
    """Get comprehensive data for a single stock."""
    conn = _get_conn()

    # Basic info
    stock = conn.execute(
        "SELECT * FROM stocks WHERE code = ?", (code,)
    ).fetchone()
    if not stock:
        conn.close()
        return {"error": "Stock not found"}

    cols = [desc[0] for desc in conn.execute("SELECT * FROM stocks LIMIT 1").description]
    info = dict(zip(cols, stock))

    # Latest price
    price_row = conn.execute(
        "SELECT * FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1", (code,)
    ).fetchone()
    price_cols = [desc[0] for desc in conn.execute("SELECT * FROM daily_bars LIMIT 1").description]
    latest_price = dict(zip(price_cols, price_row)) if price_row else None

    # Recent performance
    perf = conn.execute(
        """SELECT
            (SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1) as latest_close,
            (SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1 OFFSET 4) as close_5d,
            (SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1 OFFSET 19) as close_20d,
            (SELECT close FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 1 OFFSET 59) as close_60d
        """, (code, code, code, code)
    ).fetchone()

    performance = {}
    if perf and perf[0]:
        latest = perf[0]
        if perf[1]:
            performance["return_5d"] = round((latest / perf[1] - 1) * 100, 2)
        if perf[2]:
            performance["return_20d"] = round((latest / perf[2] - 1) * 100, 2)
        if perf[3]:
            performance["return_60d"] = round((latest / perf[3] - 1) * 100, 2)

    # Valuation
    val_row = conn.execute(
        "SELECT * FROM daily_basic WHERE code = ? ORDER BY trade_date DESC LIMIT 1", (code,)
    ).fetchone()
    valuation = None
    if val_row:
        val_cols = [desc[0] for desc in conn.execute("SELECT * FROM daily_basic LIMIT 1").description]
        valuation = dict(zip(val_cols, val_row))

    conn.close()

    return {
        "info": info,
        "latest_price": latest_price,
        "performance": performance,
        "valuation": valuation,
    }
