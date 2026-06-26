"""EMA20 intraday T+0 style paper trading engine.

The strategy keeps a base A-share inventory, opens one T cycle after repeated
EMA-band crosses, and forces every opening leg to wait for its matching close.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from loguru import logger

from app.core.config import DATA_DIR
from app.models import paper_trading as pt

DB_PATH = DATA_DIR / "quat_master.db"
DEFAULT_CODES = ["603986", "001309", "600703", "000021", "600667", "603283"]
DEFAULT_ACCOUNT_NAME = "EMA20 做T模拟盘"
OPTIMIZED_ACCOUNT_NAME = "EMA20 做T优化模拟盘"
WIN_RATE_ACCOUNT_NAME = "EMA20 做T高胜率模拟盘"
ROBUST_ACCOUNT_NAME = "EMA20 做T稳健模拟盘"
MANAGED_ACCOUNT_NAMES = [DEFAULT_ACCOUNT_NAME, OPTIMIZED_ACCOUNT_NAME, WIN_RATE_ACCOUNT_NAME, ROBUST_ACCOUNT_NAME]
TRADINGVIEW_USER_DATA_DIR = Path.home() / "Library" / "Application Support" / "TradingView"
PAPER_ADAPTER = "paper"
LIVE_ADAPTERS = {"broker", "live_broker"}
LIVE_TRADING_ENABLED_ENV = "EMA_T_ENABLE_LIVE_TRADING"
LIVE_TRADING_CONFIRM_ENV = "EMA_T_LIVE_TRADING_CONFIRM"
LIVE_TRADING_CONFIRM_VALUE = "I_UNDERSTAND_REAL_MONEY_RISK"
BROKER_ORDER_CMD_ENV = "EMA_T_BROKER_ORDER_CMD"
BROKER_ACCOUNT_CMD_ENV = "EMA_T_BROKER_ACCOUNT_CMD"
BROKER_ORDER_STATUS_CMD_ENV = "EMA_T_BROKER_ORDER_STATUS_CMD"
BRIDGE_REHEARSAL_SEND_ORDER_ENV = "EMA_T_BRIDGE_REHEARSAL_SEND_ORDER"
BRIDGE_REHEARSAL_CONFIRM_ENV = "EMA_T_BRIDGE_REHEARSAL_CONFIRM"
BRIDGE_REHEARSAL_CONFIRM_VALUE = "DRY_RUN_ORDER_REHEARSAL_ONLY"
BROKER_ORDER_TIMEOUT_SECONDS = 5
BROKER_ACCOUNT_TIMEOUT_SECONDS = 5
BROKER_ORDER_STATUS_TIMEOUT_SECONDS = 5
LIVE_ALLOWED_ADVICE_LEVELS = {"ready", "watch"}
LIVE_MIN_QUOTE_FRESH_RATE = 95.0
LIVE_MAX_ORDER_SHARES_ENV = "EMA_T_LIVE_MAX_ORDER_SHARES"
LIVE_MAX_ORDER_NOTIONAL_ENV = "EMA_T_LIVE_MAX_ORDER_NOTIONAL"
LIVE_DEFAULT_MAX_ORDER_SHARES = 500
LIVE_DEFAULT_MAX_ORDER_NOTIONAL = 150000.0
QUOTE_PROVIDER_ENV = "EMA_T_QUOTE_PROVIDER"
QUOTE_CMD_ENV = "EMA_T_QUOTE_CMD"
QUOTE_CMD_TIMEOUT_SECONDS = 3
QUOTE_FEED_BASE_URL_ENV = "EMA_T_QUOTE_FEED_BASE_URL"
QUOTE_FEED_HEALTH_URL_ENV = "EMA_T_QUOTE_FEED_HEALTH_URL"
QUOTE_FEED_SNAPSHOT_URL_ENV = "EMA_T_QUOTE_FEED_SNAPSHOT_URL"
HTTP_BRIDGE_BASE_URL_ENV = "EMA_T_HTTP_BRIDGE_BASE_URL"
DEFAULT_QUOTE_PROVIDER = "tencent"
BRIDGE_QUOTE_PROVIDER = "bridge"
SUPPORTED_QUOTE_PROVIDERS = [DEFAULT_QUOTE_PROVIDER, BRIDGE_QUOTE_PROVIDER]
MARKET_TIMEZONE = "Asia/Shanghai"
MARKET_TZ = ZoneInfo(MARKET_TIMEZONE)
REALTIME_SCAN_INTERVAL_SECONDS = 5
FRESH_QUOTE_MAX_AGE_SECONDS = 15
SCAN_STALE_AFTER_SECONDS = 20
QUOTE_UPDATE_MAX_GAP_SECONDS = 6
QUOTE_UPDATE_MIN_ADVANCE_RATE = 95.0
TRADING_SESSION_WINDOWS = (
    (time(9, 30), time(11, 30)),
    (time(13, 0), time(14, 59, 59)),
)
MinuteCache = dict[tuple[str, str, str, int], list[dict[str, Any]]]
LatestEmaCache = dict[tuple[Any, ...], Any]
_LATEST_EMA_BAR_CACHE: LatestEmaCache = {}


@dataclass(frozen=True)
class EmaTParams:
    codes: list[str]
    ema_span: int = 20
    threshold_pct: float = 3.0
    required_crosses: int = 2
    t_lot: int = 100
    initial_lots: int = 5
    max_daily_t: int = 5
    lookback_days: int = 10
    entry_wait_minutes: int = 0
    stop_open_before_close_minutes: int = 0
    execution_adapter: str = PAPER_ADAPTER
    t_enabled_codes: list[str] | None = None

    @property
    def initial_shares(self) -> int:
        return self.initial_lots * 100

    @property
    def active_t_codes(self) -> list[str]:
        return self.t_enabled_codes if self.t_enabled_codes is not None else self.codes


@dataclass(frozen=True)
class EmaTOrderIntent:
    code: str
    signal: str
    direction: str
    price: float
    shares: int
    trade_date: str
    trade_time: str
    reason: str


def init_ema_t_tables() -> None:
    conn = _connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ema_t_states (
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
        );

        CREATE TABLE IF NOT EXISTS ema_t_daily_limits (
            account_id INTEGER NOT NULL,
            trade_date TEXT NOT NULL,
            opened_cycles INTEGER NOT NULL DEFAULT 0,
            completed_cycles INTEGER NOT NULL DEFAULT 0,
            orders INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (account_id, trade_date)
        );

        CREATE TABLE IF NOT EXISTS ema_t_cycles (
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
        );

        CREATE TABLE IF NOT EXISTS ema_t_order_events (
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
        );

        CREATE TABLE IF NOT EXISTS ema_t_scan_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            account_names TEXT NOT NULL,
            success INTEGER NOT NULL,
            processed_quotes INTEGER NOT NULL DEFAULT 0,
            skipped_quotes INTEGER NOT NULL DEFAULT 0,
            n_actions INTEGER NOT NULL DEFAULT 0,
            n_success INTEGER NOT NULL DEFAULT 0,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            result_json TEXT
        );

        CREATE TABLE IF NOT EXISTS ema_t_quote_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_run_id INTEGER,
            account_id INTEGER,
            account_name TEXT,
            code TEXT NOT NULL,
            status TEXT NOT NULL,
            fresh INTEGER NOT NULL DEFAULT 0,
            quote_datetime TEXT,
            quote_age_seconds INTEGER,
            price REAL,
            market_session INTEGER NOT NULL DEFAULT 0,
            skipped_reason TEXT,
            source TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ema_t_acceptance_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            window_minutes INTEGER NOT NULL,
            status TEXT NOT NULL,
            ready INTEGER NOT NULL DEFAULT 0,
            market_session INTEGER NOT NULL DEFAULT 0,
            scan_runs INTEGER NOT NULL DEFAULT 0,
            min_required_runs INTEGER NOT NULL DEFAULT 0,
            scan_success_rate REAL,
            quote_fresh_rate REAL,
            p95_interval_seconds REAL,
            actions INTEGER NOT NULL DEFAULT 0,
            successful_actions INTEGER NOT NULL DEFAULT 0,
            generated_at TEXT NOT NULL,
            result_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ema_t_go_live_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            status TEXT NOT NULL,
            shadow_ready INTEGER NOT NULL DEFAULT 0,
            live_ready INTEGER NOT NULL DEFAULT 0,
            market_session INTEGER NOT NULL DEFAULT 0,
            shadow_account TEXT,
            live_account TEXT,
            champion_account TEXT,
            session_status TEXT,
            admission_status TEXT,
            checks INTEGER NOT NULL DEFAULT 0,
            passed INTEGER NOT NULL DEFAULT 0,
            held INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            generated_at TEXT NOT NULL,
            result_json TEXT NOT NULL
        );
        """
    )
    _ensure_columns(conn, "ema_t_states", {
        "last_quote_datetime": "TEXT",
        "last_quote_price": "REAL",
        "last_quote_source": "TEXT",
    })
    _ensure_columns(conn, "ema_t_order_events", {
        "client_order_id": "TEXT",
    })
    conn.commit()
    conn.close()


def _connect(row_factory: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    if row_factory:
        conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def normalize_codes(codes: Iterable[str] | None) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in codes or DEFAULT_CODES:
        code = "".join(ch for ch in str(raw) if ch.isdigit())[:6]
        if len(code) == 6 and code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized or DEFAULT_CODES.copy()


def _normalize_code_subset(raw_codes: Iterable[str] | None, allowed_codes: list[str]) -> list[str]:
    seen: set[str] = set()
    allowed = set(allowed_codes)
    normalized: list[str] = []
    for raw in raw_codes or []:
        code = "".join(ch for ch in str(raw) if ch.isdigit())[:6]
        if len(code) == 6 and code in allowed and code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized


def _tv_cache_files(root: Path) -> list[Path]:
    candidates = [
        root / "Cache" / "Cache_Data",
        root / "Local Storage" / "leveldb",
        root / "Session Storage",
        root / "TVUserStorage",
    ]
    files: list[tuple[float, Path]] = []
    for base in candidates:
        if not base.exists():
            continue
        try:
            for path in base.rglob("*"):
                if not path.is_file():
                    continue
                mtime = _safe_path_mtime(path)
                if mtime is not None:
                    files.append((mtime, path))
        except OSError:
            continue
    return [path for _mtime, path in sorted(files, key=lambda item: item[0], reverse=True)]


def _safe_path_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _extract_json_lists(text: str) -> list[Any]:
    decoder = json.JSONDecoder()
    results: list[Any] = []
    start = 0
    while True:
        idx = text.find('[{"id":', start)
        if idx < 0:
            break
        try:
            payload, end = decoder.raw_decode(text[idx:])
            results.append(payload)
            start = idx + end
        except json.JSONDecodeError:
            start = idx + 1
    return results


def _codes_from_tv_symbols(symbols: list[str], section_name: str = "A股") -> list[str]:
    active = False
    codes: list[str] = []
    for symbol in symbols:
        if symbol.startswith("###"):
            active = section_name in symbol
            continue
        if not active:
            continue
        match = re.fullmatch(r"(?:SSE|SZSE):(\d{6})", symbol)
        if match:
            codes.append(match.group(1))
    return normalize_codes(codes)


def discover_tradingview_a_share_watchlist(root: str | Path | None = None) -> dict[str, Any]:
    """Read TradingView's local cache and extract the A-share watchlist section."""
    storage_root = Path(root or os.getenv("TRADINGVIEW_USER_DATA_DIR") or TRADINGVIEW_USER_DATA_DIR)
    if not storage_root.exists():
        return {"success": False, "codes": [], "error": f"TradingView storage not found: {storage_root}"}

    scanned = 0
    errors: list[str] = []
    for path in _tv_cache_files(storage_root):
        scanned += 1
        try:
            data = path.read_bytes()
        except OSError as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if b"symbols_list/custom" not in data and b"###A" not in data and "###A股".encode() not in data:
            continue
        text = data.decode("utf-8", errors="ignore")
        for payload in _extract_json_lists(text):
            if not isinstance(payload, list):
                continue
            for item in payload:
                if not isinstance(item, dict):
                    continue
                symbols = item.get("symbols") or []
                if not isinstance(symbols, list):
                    continue
                codes = _codes_from_tv_symbols([str(symbol) for symbol in symbols])
                if codes:
                    return {
                        "success": True,
                        "codes": codes,
                        "source": "tradingview_cache",
                        "storage_root": str(storage_root),
                        "source_file": str(path),
                        "watchlist_id": item.get("id"),
                        "watchlist_name": item.get("name"),
                        "modified": item.get("modified"),
                        "scanned_files": scanned,
                    }
    return {
        "success": False,
        "codes": [],
        "source": "tradingview_cache",
        "storage_root": str(storage_root),
        "scanned_files": scanned,
        "errors": errors[-10:],
        "error": "No ###A股 section found in TradingView local cache",
    }


def params_from_dict(raw: dict[str, Any] | None) -> EmaTParams:
    raw = raw or {}
    codes = normalize_codes(raw.get("codes"))
    t_enabled_raw = raw.get("t_enabled_codes")
    t_enabled_codes = None if t_enabled_raw is None else _normalize_code_subset(t_enabled_raw, codes)
    return EmaTParams(
        codes=codes,
        ema_span=max(2, int(raw.get("ema_span", 20))),
        threshold_pct=max(0.1, float(raw.get("threshold_pct", 3.0))),
        required_crosses=max(1, int(raw.get("required_crosses", 2))),
        t_lot=max(100, int(raw.get("t_lot", 100)) // 100 * 100),
        initial_lots=max(1, int(raw.get("initial_lots", 5))),
        max_daily_t=max(1, int(raw.get("max_daily_t", 5))),
        lookback_days=max(1, int(raw.get("lookback_days", 10))),
        entry_wait_minutes=max(0, int(raw.get("entry_wait_minutes", 0))),
        stop_open_before_close_minutes=max(0, int(raw.get("stop_open_before_close_minutes", 0))),
        execution_adapter=str(raw.get("execution_adapter", PAPER_ADAPTER) or PAPER_ADAPTER).strip().lower(),
        t_enabled_codes=t_enabled_codes,
    )


def params_to_json(params: EmaTParams) -> str:
    return json.dumps(
        {
            "codes": params.codes,
            "ema_span": params.ema_span,
            "threshold_pct": params.threshold_pct,
            "required_crosses": params.required_crosses,
            "t_lot": params.t_lot,
            "initial_lots": params.initial_lots,
            "max_daily_t": params.max_daily_t,
            "lookback_days": params.lookback_days,
            "entry_wait_minutes": params.entry_wait_minutes,
            "stop_open_before_close_minutes": params.stop_open_before_close_minutes,
            "execution_adapter": params.execution_adapter,
            "t_enabled_codes": params.active_t_codes,
        },
        ensure_ascii=False,
    )


def market_now() -> datetime:
    return datetime.now(MARKET_TZ)


def market_today() -> date:
    return market_now().date()


def _as_market_dt(item: datetime) -> datetime:
    if item.tzinfo is None:
        return item.replace(tzinfo=MARKET_TZ)
    return item.astimezone(MARKET_TZ)


def _parse_market_dt(raw: Any) -> datetime | None:
    raw_text = str(raw or "").strip()
    if not raw_text:
        return None
    for parser in (
        lambda value: datetime.fromisoformat(value),
        lambda value: datetime.strptime(value, "%Y-%m-%d %H:%M:%S"),
    ):
        try:
            return _as_market_dt(parser(raw_text))
        except ValueError:
            continue
    return None


def _now_iso() -> str:
    return market_now().isoformat()


def month_start(today: date | None = None) -> str:
    today = today or market_today()
    return today.replace(day=1).isoformat()


def _tc_code(code: str) -> str:
    prefix = "sh" if code.startswith(("6", "9")) else "sz"
    return f"{prefix}{code}"


def _parse_raw_dt(raw: str) -> datetime:
    return datetime.strptime(str(raw), "%Y%m%d%H%M")


def _format_dt(item: datetime) -> str:
    return item.strftime("%Y-%m-%d %H:%M:00")


def _format_quote_dt(item: datetime) -> str:
    return _as_market_dt(item).strftime("%Y-%m-%d %H:%M:%S")


def _parse_quote_dt(raw: str) -> datetime | None:
    raw = str(raw or "").strip()
    for fmt in ("%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=MARKET_TZ)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _as_market_dt(parsed)


def _is_trading_quote_time(item: datetime) -> bool:
    item = _as_market_dt(item)
    if item.weekday() >= 5:
        return False
    t = item.time()
    return any(start <= t <= end for start, end in TRADING_SESSION_WINDOWS)


def _is_market_session_now(now: datetime | None = None) -> bool:
    return _is_trading_quote_time(now or market_now())


def _is_opening_signal_allowed(bar_dt: datetime, params: EmaTParams) -> bool:
    bar_dt = _as_market_dt(bar_dt)
    wait_minutes = int(params.entry_wait_minutes or 0)
    if wait_minutes > 0:
        for session_start, _ in TRADING_SESSION_WINDOWS:
            start_dt = datetime.combine(bar_dt.date(), session_start, tzinfo=MARKET_TZ)
            if start_dt <= bar_dt < start_dt + timedelta(minutes=wait_minutes):
                return False

    stop_minutes = int(params.stop_open_before_close_minutes or 0)
    if stop_minutes > 0:
        close_dt = datetime.combine(bar_dt.date(), TRADING_SESSION_WINDOWS[-1][1], tzinfo=MARKET_TZ)
        if bar_dt >= close_dt - timedelta(minutes=stop_minutes):
            return False
    return True


def _scan_health(last_run: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    now = _as_market_dt(now) if now else market_now()
    market_session = _is_market_session_now(now)
    base = {
        "market_session": market_session,
        "now": _format_quote_dt(now),
        "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
        "fresh_quote_max_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
        "stale_after_seconds": SCAN_STALE_AFTER_SECONDS,
        "last_run_id": last_run.get("id") if last_run else None,
        "last_run_age_seconds": None,
    }

    if not last_run:
        return {
            **base,
            "ok": not market_session,
            "status": "no_run" if market_session else "off_session",
            "message": "No scan has run yet" if market_session else "Outside A-share trading session",
        }

    try:
        finished_at = _as_market_dt(datetime.fromisoformat(str(last_run.get("finished_at"))))
        age_seconds = max(0, int((now - finished_at).total_seconds()))
    except (TypeError, ValueError):
        age_seconds = None
    base["last_run_age_seconds"] = age_seconds

    if not market_session:
        return {
            **base,
            "ok": True,
            "status": "off_session",
            "message": "Outside A-share trading session",
        }
    if not last_run.get("success"):
        return {
            **base,
            "ok": False,
            "status": "error",
            "message": last_run.get("error") or "Last scan failed",
        }
    if age_seconds is None or age_seconds > SCAN_STALE_AFTER_SECONDS:
        return {
            **base,
            "ok": False,
            "status": "stale",
            "message": "Last scan is stale during trading session",
        }
    return {
        **base,
        "ok": True,
        "status": "ok",
        "message": "5s scan loop is healthy",
    }


def _quote_freshness_check(
    code: str,
    quote: dict[str, Any] | None,
    now: datetime | None = None,
    last_quote_datetime: str | None = None,
) -> dict[str, Any]:
    now = _as_market_dt(now) if now else market_now()
    base = {
        "code": code,
        "status": "missing",
        "fresh": False,
        "quote_datetime": None,
        "quote_age_seconds": None,
        "price": None,
        "market_session": _is_market_session_now(now),
        "skipped_reason": "missing_quote",
        "source": None,
    }
    if not quote:
        return base

    quote_dt = _as_market_dt(quote["quote_dt"])
    age_seconds = max(0, int((now - quote_dt).total_seconds()))
    in_session_quote = _is_trading_quote_time(quote_dt)
    check = {
        **base,
        "status": "fresh",
        "fresh": True,
        "quote_datetime": quote["datetime"],
        "quote_age_seconds": age_seconds,
        "price": float(quote["price"]),
        "skipped_reason": None,
        "source": quote.get("source"),
    }
    if not in_session_quote:
        check.update({"status": "off_session_quote", "fresh": False, "skipped_reason": "quote_outside_trading_session"})
    elif age_seconds > FRESH_QUOTE_MAX_AGE_SECONDS:
        check.update({"status": "stale", "fresh": False, "skipped_reason": "quote_age_exceeded"})
    elif last_quote_datetime and quote["datetime"] <= str(last_quote_datetime):
        check.update({"status": "duplicate", "fresh": False, "skipped_reason": "duplicate_quote_datetime"})
    return check


def current_quote_provider(provider: str | None = None) -> str:
    return (provider or os.getenv(QUOTE_PROVIDER_ENV) or DEFAULT_QUOTE_PROVIDER).strip().lower()


def quote_provider_status(provider: str | None = None) -> dict[str, Any]:
    provider_name = current_quote_provider(provider)
    quote_cmd = os.getenv(QUOTE_CMD_ENV)
    if provider_name == DEFAULT_QUOTE_PROVIDER:
        return {
            "provider": provider_name,
            "ready": True,
            "status": "tencent_snapshot",
            "mode": "public_snapshot",
            "source": "tencent_realtime",
            "message": "Tencent public snapshot quotes are enabled; quote timestamps are still checked before any signal.",
            "supported_providers": SUPPORTED_QUOTE_PROVIDERS,
            "quote_cmd_configured": bool(quote_cmd),
            "required_env": {
                "provider": QUOTE_PROVIDER_ENV,
                "quote_cmd": QUOTE_CMD_ENV,
            },
            "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "fresh_quote_max_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "quote_update_max_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
        }

    if provider_name == BRIDGE_QUOTE_PROVIDER:
        ready = bool(quote_cmd)
        return {
            "provider": provider_name,
            "ready": ready,
            "status": "ready" if ready else "quote_cmd_missing",
            "mode": "external_bridge",
            "source": "bridge_realtime",
            "message": (
                "External quote bridge command is configured."
                if ready
                else f"{QUOTE_CMD_ENV} is not configured for bridge quote provider."
            ),
            "supported_providers": SUPPORTED_QUOTE_PROVIDERS,
            "quote_cmd_configured": ready,
            "required_env": {
                "provider": QUOTE_PROVIDER_ENV,
                "quote_cmd": QUOTE_CMD_ENV,
            },
            "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "fresh_quote_max_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "quote_update_max_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
        }

    return {
        "provider": provider_name,
        "ready": False,
        "status": "unknown_provider",
        "mode": "unsupported",
        "source": provider_name,
        "message": f"Quote provider '{provider_name}' is not implemented.",
        "supported_providers": SUPPORTED_QUOTE_PROVIDERS,
        "quote_cmd_configured": bool(quote_cmd),
        "required_env": {
            "provider": QUOTE_PROVIDER_ENV,
            "quote_cmd": QUOTE_CMD_ENV,
        },
        "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
        "fresh_quote_max_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
        "quote_update_max_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
    }


def _join_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _quote_feed_base_url() -> str | None:
    return os.getenv(QUOTE_FEED_BASE_URL_ENV) or os.getenv(HTTP_BRIDGE_BASE_URL_ENV)


def quote_feed_status(codes: list[str] | None = None) -> dict[str, Any]:
    """Return lightweight health for a local HTTP quote feed, if configured."""
    provider_status = quote_provider_status(BRIDGE_QUOTE_PROVIDER)
    normalized_codes = normalize_codes(codes or [])
    if not normalized_codes:
        normalized_codes = _preflight_codes()

    base_url = _quote_feed_base_url()
    health_url = os.getenv(QUOTE_FEED_HEALTH_URL_ENV) or (_join_url(base_url, "health") if base_url else None)
    snapshot_url = os.getenv(QUOTE_FEED_SNAPSHOT_URL_ENV) or (_join_url(base_url, "snapshot") if base_url else None)
    result: dict[str, Any] = {
        "success": True,
        "configured": bool(health_url or snapshot_url),
        "ready": False,
        "status": "not_configured",
        "market_session": _is_market_session_now(),
        "provider_status": provider_status,
        "base_url": base_url,
        "health_url": health_url,
        "snapshot_url": snapshot_url,
        "codes": normalized_codes,
        "expected_codes": len(normalized_codes),
        "quote_count": 0,
        "missing_codes": normalized_codes,
        "publisher_alive": False,
        "last_push_at": None,
        "last_push_age_seconds": None,
        "fresh_quotes": 0,
        "fresh_rate": None,
        "max_age_seconds": None,
        "latest_quote_datetime": None,
        "quote_data_status": "unknown",
        "health": None,
        "snapshot": None,
        "message": "Quote feed status URLs are not configured.",
    }
    if not result["configured"]:
        return result

    health_payload = None
    snapshot_payload = None
    errors: list[str] = []
    if health_url:
        try:
            response = requests.get(health_url, timeout=2)
            response.raise_for_status()
            health_payload = response.json()
        except Exception as exc:
            errors.append(f"health: {exc}")
    if snapshot_url:
        try:
            response = requests.get(
                snapshot_url,
                params={"codes": ",".join(normalized_codes)} if normalized_codes else None,
                timeout=2,
            )
            response.raise_for_status()
            snapshot_payload = response.json()
        except Exception as exc:
            errors.append(f"snapshot: {exc}")

    quotes = []
    if isinstance(snapshot_payload, dict):
        raw_quotes = snapshot_payload.get("quotes")
        if isinstance(raw_quotes, list):
            quotes = [item for item in raw_quotes if isinstance(item, dict)]
        elif isinstance(raw_quotes, dict):
            quotes = [item for item in raw_quotes.values() if isinstance(item, dict)]
    seen_codes = []
    fresh_quotes = 0
    max_age_seconds = None
    latest_quote_dt = None
    now = market_now()
    for quote in quotes:
        code = normalize_codes([str(quote.get("code") or "")])
        if code and code[0] not in seen_codes:
            seen_codes.append(code[0])
        quote_dt = _parse_quote_dt(str(quote.get("datetime") or quote.get("quote_datetime") or quote.get("timestamp") or ""))
        if quote_dt is None:
            continue
        age_seconds = max(0, int((now - quote_dt).total_seconds()))
        max_age_seconds = age_seconds if max_age_seconds is None else max(max_age_seconds, age_seconds)
        if latest_quote_dt is None or quote_dt > latest_quote_dt:
            latest_quote_dt = quote_dt
        if age_seconds <= FRESH_QUOTE_MAX_AGE_SECONDS:
            fresh_quotes += 1
    missing_codes = [code for code in normalized_codes if code not in seen_codes]

    health_ok = isinstance(health_payload, dict) and health_payload.get("success") is not False
    snapshot_ok = isinstance(snapshot_payload, dict) and snapshot_payload.get("success") is not False
    last_push_at = health_payload.get("last_push_at") if isinstance(health_payload, dict) else None
    last_push_age_seconds = None
    if last_push_at:
        push_dt = _parse_quote_dt(str(last_push_at))
        if push_dt is not None:
            last_push_age_seconds = max(0, int((now - push_dt).total_seconds()))
    publisher_alive = last_push_age_seconds is not None and last_push_age_seconds <= max(15, REALTIME_SCAN_INTERVAL_SECONDS * 3)
    fresh_rate = round(fresh_quotes / len(seen_codes) * 100, 2) if seen_codes else None
    market_session = _is_market_session_now()
    if not seen_codes:
        quote_data_status = "missing"
    elif not market_session:
        quote_data_status = "off_session"
    elif fresh_rate == 100.0:
        quote_data_status = "fresh"
    else:
        quote_data_status = "stale"
    ready = health_ok and snapshot_ok and (not normalized_codes or not missing_codes)
    result.update({
        "ready": ready,
        "status": "ready" if ready else ("partial" if snapshot_ok or health_ok else "unreachable"),
        "quote_count": len(seen_codes),
        "missing_codes": missing_codes,
        "publisher_alive": publisher_alive,
        "last_push_at": last_push_at,
        "last_push_age_seconds": last_push_age_seconds,
        "fresh_quotes": fresh_quotes,
        "fresh_rate": fresh_rate,
        "max_age_seconds": max_age_seconds,
        "latest_quote_datetime": _format_quote_dt(latest_quote_dt) if latest_quote_dt else None,
        "quote_data_status": quote_data_status,
        "health": health_payload,
        "snapshot": {
            "success": snapshot_payload.get("success"),
            "quote_count": snapshot_payload.get("quote_count"),
            "feed": snapshot_payload.get("feed"),
            "last_push_at": snapshot_payload.get("last_push_at"),
        } if isinstance(snapshot_payload, dict) else None,
        "errors": errors,
        "message": (
            "Quote feed is reachable and covers the configured codes."
            if ready
            else "Quote feed is reachable but missing codes." if snapshot_ok or health_ok
            else "Quote feed could not be reached."
        ),
    })
    return result


def _compact_live_evidence_sample(sample: dict[str, Any]) -> dict[str, Any]:
    feed = sample.get("quote_feed") if isinstance(sample.get("quote_feed"), dict) else {}
    probe = sample.get("quote_preflight") if isinstance(sample.get("quote_preflight"), dict) else {}
    diagnostics = sample.get("realtime_diagnostics") if isinstance(sample.get("realtime_diagnostics"), dict) else {}
    session = sample.get("session_acceptance") if isinstance(sample.get("session_acceptance"), dict) else {}
    admission = sample.get("live_admission") if isinstance(sample.get("live_admission"), dict) else {}
    diag_summary = diagnostics.get("summary") if isinstance(diagnostics.get("summary"), dict) else {}
    session_summary = session.get("summary") if isinstance(session.get("summary"), dict) else {}
    return {
        "sample_at": sample.get("sample_at"),
        "feed_ready": feed.get("ready"),
        "feed_codes": f"{feed.get('quote_count', 0)}/{feed.get('expected_codes', 0)}",
        "publisher_alive": feed.get("publisher_alive"),
        "last_push_age_seconds": feed.get("last_push_age_seconds"),
        "quote_data_status": feed.get("quote_data_status"),
        "quote_max_age_seconds": feed.get("max_age_seconds"),
        "quote_latest": feed.get("latest_quote_datetime"),
        "probe_status": probe.get("status"),
        "probe_ready": probe.get("ready"),
        "diagnostics_status": diagnostics.get("status"),
        "diagnostics_ready": diagnostics.get("ready"),
        "diagnostics_quote_fresh_rate": diag_summary.get("quote_fresh_rate"),
        "diagnostics_quote_update_rate": diag_summary.get("quote_update_rate"),
        "session_status": session.get("status"),
        "session_ready": session.get("ready"),
        "session_scan_runs": session_summary.get("scan_runs"),
        "session_min_required_runs": session_summary.get("min_required_runs"),
        "admission_status": admission.get("status"),
        "admission_allowed": admission.get("allowed"),
        "admission_action": admission.get("action"),
    }


def _summarize_live_evidence_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    latest = samples[-1].get("compact") if samples else {}
    if not isinstance(latest, dict):
        latest = {}
    ready_samples = sum(1 for item in samples if (item.get("compact") or {}).get("session_ready") is True)
    fresh_samples = sum(1 for item in samples if (item.get("compact") or {}).get("quote_data_status") == "fresh")
    publisher_alive_samples = sum(1 for item in samples if (item.get("compact") or {}).get("publisher_alive") is True)
    return {
        "success": True,
        "generated_at": _now_iso(),
        "samples": len(samples),
        "publisher_alive_samples": publisher_alive_samples,
        "fresh_quote_samples": fresh_samples,
        "session_ready_samples": ready_samples,
        "latest": latest,
        "ready": bool(
            latest.get("session_ready")
            and latest.get("publisher_alive")
            and latest.get("quote_data_status") == "fresh"
        ),
    }


def _read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _read_live_evidence_file(path: Path, limit: int) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return samples
    for line in lines[-max(1, limit):]:
        if not line.strip():
            continue
        try:
            sample = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(sample, dict):
            continue
        compact = sample.get("compact")
        if not isinstance(compact, dict):
            sample["compact"] = _compact_live_evidence_sample(sample)
        samples.append(sample)
    return samples


def _latest_live_evidence_file() -> Path | None:
    files = [path for path in DATA_DIR.glob("ema_t_live_evidence*.jsonl") if path.is_file()]
    if not files:
        return None
    return max(files, key=lambda path: path.stat().st_mtime)


def live_evidence_status(
    limit: int = 20,
    window_minutes: int = 5,
    adapter: str = "broker",
    include_current: bool = True,
) -> dict[str, Any]:
    """Return current and persisted 5s evidence for the EMA-T paper/live gate."""
    safe_limit = max(1, min(limit, 200))
    evidence_path = _latest_live_evidence_file()
    samples = _read_live_evidence_file(evidence_path, safe_limit) if evidence_path else []
    summary_path = evidence_path.with_suffix(evidence_path.suffix + ".summary.json") if evidence_path else None
    persisted_summary = _read_json_file(summary_path) if summary_path and summary_path.exists() else None
    current_sample: dict[str, Any] | None = None
    current_error = None
    if include_current:
        try:
            current_sample = {
                "sample_at": _now_iso(),
                "quote_feed": quote_feed_status(),
                "quote_preflight": quote_provider_preflight(provider=BRIDGE_QUOTE_PROVIDER),
                "realtime_diagnostics": realtime_diagnostics(limit=limit),
                "session_acceptance": rolling_session_acceptance(window_minutes=window_minutes, limit=1000),
                "live_admission": live_admission_status(adapter=adapter, quote_audit_limit=limit),
            }
            current_sample["compact"] = _compact_live_evidence_sample(current_sample)
        except Exception as exc:
            current_error = str(exc)
    sample_compacts = [
        sample.get("compact")
        for sample in samples
        if isinstance(sample.get("compact"), dict)
    ]
    current_compact = current_sample.get("compact") if isinstance(current_sample, dict) else None
    active_summary = _summarize_live_evidence_samples([current_sample] if current_sample else samples)
    return {
        "success": current_error is None,
        "generated_at": _now_iso(),
        "data_dir": str(DATA_DIR),
        "evidence_path": str(evidence_path) if evidence_path else None,
        "summary_path": str(summary_path) if summary_path and summary_path.exists() else None,
        "sample_count": len(samples),
        "samples": sample_compacts,
        "latest_file_sample": sample_compacts[-1] if sample_compacts else None,
        "persisted_summary": persisted_summary,
        "current_sample": current_compact,
        "summary": active_summary,
        "ready": bool(active_summary.get("ready")),
        "message": (
            "Live evidence is ready for this 5s window."
            if active_summary.get("ready")
            else "Live evidence is collecting or blocked by the current gate."
        ),
        "error": current_error,
    }


def _quote_request_payload(codes: list[str], provider: str) -> dict[str, Any]:
    return {
        "schema": "ema_t_quote_request.v1",
        "strategy": "ema_t",
        "provider": provider,
        "created_at": _now_iso(),
        "codes": normalize_codes(codes),
        "requirements": {
            "timestamp_timezone": MARKET_TIMEZONE,
            "max_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "max_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
        },
    }


def _normalize_external_quote(item: dict[str, Any]) -> dict[str, Any] | None:
    code = normalize_codes([str(item.get("code") or "")])
    if not code:
        return None
    stock_code = code[0]
    try:
        price = float(item.get("price"))
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None

    raw_dt = item.get("datetime") or item.get("quote_datetime") or item.get("timestamp") or item.get("time")
    quote_dt = _parse_quote_dt(str(raw_dt or ""))
    if quote_dt is None:
        return None

    return {
        "code": stock_code,
        "name": str(item.get("name") or stock_code),
        "price": price,
        "datetime": _format_quote_dt(quote_dt),
        "date": quote_dt.strftime("%Y-%m-%d"),
        "time": quote_dt.strftime("%H:%M:%S"),
        "quote_dt": quote_dt,
        "source": str(item.get("source") or "bridge_realtime"),
    }


def _run_quote_bridge_command(quote_cmd: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            shlex.split(quote_cmd),
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=QUOTE_CMD_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception as exc:
        return {
            "success": False,
            "returncode": None,
            "quote_response": {},
            "stderr": "",
            "error": f"Quote bridge execution failed: {exc}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    try:
        quote_response = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        quote_response = {"raw_stdout": stdout}

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "quote_response": quote_response,
        "stderr": stderr,
        "error": quote_response.get("error") or stderr or (
            None if proc.returncode == 0 else f"Quote bridge exited with code {proc.returncode}"
        ),
    }


def _fetch_bridge_realtime_quotes(codes: list[str]) -> dict[str, dict[str, Any]]:
    status = quote_provider_status(BRIDGE_QUOTE_PROVIDER)
    quote_cmd = os.getenv(QUOTE_CMD_ENV)
    if not quote_cmd:
        logger.warning(status["message"])
        return {}

    payload = _quote_request_payload(codes, BRIDGE_QUOTE_PROVIDER)
    bridge = _run_quote_bridge_command(quote_cmd, payload)
    response = bridge["quote_response"]
    if not bridge["success"] or response.get("success") is False:
        logger.warning(f"EMA T quote bridge failed: {response.get('error') or bridge['error']}")
        return {}

    raw_quotes = response.get("quotes")
    if isinstance(raw_quotes, dict):
        raw_iterable = raw_quotes.values()
    elif isinstance(raw_quotes, list):
        raw_iterable = raw_quotes
    else:
        raw_iterable = []

    normalized_codes = set(normalize_codes(codes))
    quotes: dict[str, dict[str, Any]] = {}
    for raw_item in raw_iterable:
        if not isinstance(raw_item, dict):
            continue
        quote = _normalize_external_quote(raw_item)
        if quote and quote["code"] in normalized_codes:
            quotes[quote["code"]] = quote
    return quotes


def _mkline_page(code: str, cursor: str, count: int = 800) -> list[list[Any]]:
    tc = _tc_code(code)
    url = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
    resp = requests.get(
        url,
        params={"param": f"{tc},m1,{cursor},{count}"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    return payload.get("data", {}).get(tc, {}).get("m1", []) or []


def fetch_realtime_quotes(codes: list[str], provider: str | None = None) -> dict[str, dict[str, Any]]:
    """Fetch realtime quotes from the configured provider with second-level timestamps."""
    provider_name = current_quote_provider(provider)
    if provider_name == BRIDGE_QUOTE_PROVIDER:
        return _fetch_bridge_realtime_quotes(codes)
    if provider_name != DEFAULT_QUOTE_PROVIDER:
        logger.warning(f"EMA T realtime quote provider is unsupported: {provider_name}")
        return {}

    normalized = normalize_codes(codes)
    if not normalized:
        return {}

    tc_codes = [_tc_code(code) for code in normalized]
    quotes: dict[str, dict[str, Any]] = {}
    try:
        resp = requests.get(
            f"https://qt.gtimg.cn/q={','.join(tc_codes)}",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=3,
        )
        resp.raise_for_status()
    except Exception as exc:
        logger.warning(f"EMA T realtime quote fetch failed: {exc}")
        return {}

    for line in resp.text.strip().splitlines():
        if "~" not in line:
            continue
        parts = line.split("~")
        if len(parts) < 31:
            continue
        code = "".join(ch for ch in parts[2] if ch.isdigit())[:6]
        if code not in normalized:
            continue
        try:
            price = float(parts[3])
        except (TypeError, ValueError):
            continue
        quote_dt = _parse_quote_dt(parts[30])
        if price <= 0 or quote_dt is None:
            continue
        quotes[code] = {
            "code": code,
            "name": parts[1] or code,
            "price": price,
            "datetime": _format_quote_dt(quote_dt),
            "date": quote_dt.strftime("%Y-%m-%d"),
            "time": quote_dt.strftime("%H:%M:%S"),
            "quote_dt": quote_dt,
            "source": "tencent_realtime",
        }
    return quotes


def _preflight_codes(codes: list[str] | None = None, account_name: str = DEFAULT_ACCOUNT_NAME) -> list[str]:
    normalized = normalize_codes(codes or [])
    if normalized:
        return normalized

    account_id = _find_ema_account(account_name)
    if account_id is not None:
        account = pt.get_account(account_id)
        if account:
            params = params_from_dict(json.loads(account["strategy_params"] or "{}"))
            if params.codes:
                return params.codes

    watchlist = discover_tradingview_a_share_watchlist()
    return watchlist.get("codes") or DEFAULT_CODES.copy()


def quote_provider_preflight(
    codes: list[str] | None = None,
    provider: str | None = None,
    account_name: str = DEFAULT_ACCOUNT_NAME,
) -> dict[str, Any]:
    init_ema_t_tables()
    selected_codes = _preflight_codes(codes, account_name)
    provider_status = quote_provider_status(provider)
    now = market_now()
    market_session = _is_market_session_now(now)
    reasons: list[str] = []
    warnings: list[str] = []
    status = "pass"
    action = "quote_ready"

    def set_status(next_status: str, reason: str) -> None:
        nonlocal status, action
        order = {"pass": 0, "hold": 1, "fail": 2}
        if order[next_status] >= order[status]:
            status = next_status
            action = "fix_quote_provider" if next_status == "fail" else "wait_market_session"
        reasons.append(reason)

    if not selected_codes:
        set_status("fail", "No stock codes are available for quote provider preflight.")
        return {
            "success": True,
            "ready": False,
            "status": status,
            "action": action,
            "provider_status": provider_status,
            "market_session": market_session,
            "generated_at": _now_iso(),
            "codes": [],
            "fresh_quotes": 0,
            "total_quotes": 0,
            "summary": _quote_audit_summary_from_rows([]),
            "checks": [],
            "reasons": reasons,
            "warnings": warnings,
            "thresholds": {
                "max_quote_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
                "scan_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
                "max_quote_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
            },
        }

    quotes: dict[str, dict[str, Any]] = {}
    if not provider_status.get("ready"):
        set_status("fail", provider_status.get("message") or "Quote provider is not ready.")
    else:
        quotes = fetch_realtime_quotes(selected_codes, provider_status["provider"])

    checks = [_quote_freshness_check(code, quotes.get(code), now) for code in selected_codes]
    summary = _quote_audit_summary_from_rows(checks)
    fresh_count = int(summary.get("fresh") or 0)
    total = len(selected_codes)

    if not market_session:
        set_status("hold", "Outside A-share trading session; live quote freshness cannot be proven now.")
        if summary.get("status_counts"):
            warnings.append("Off-session quote checks are informational only.")
    elif provider_status.get("ready") and fresh_count < total:
        missing = total - fresh_count
        set_status("fail", f"Quote provider returned {fresh_count}/{total} fresh quotes; {missing} need attention.")

    if status == "pass":
        reasons.append("Quote provider returned fresh second-level timestamps for the full preflight universe.")

    return {
        "success": True,
        "ready": status == "pass",
        "status": status,
        "action": action,
        "provider_status": provider_status,
        "market_session": market_session,
        "generated_at": _now_iso(),
        "codes": selected_codes,
        "fresh_quotes": fresh_count,
        "total_quotes": total,
        "summary": summary,
        "checks": checks,
        "reasons": reasons,
        "warnings": warnings,
        "thresholds": {
            "max_quote_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "scan_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "max_quote_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
        },
    }


def fetch_minute_bars(
    code: str,
    start_date: str,
    end_date: str | None = None,
    max_pages: int = 12,
) -> list[dict[str, Any]]:
    """Fetch Tencent historical 1-minute bars, paginating backwards by cursor."""
    stock_code = normalize_codes([code])[0]
    start = datetime.strptime(start_date, "%Y-%m-%d").date()
    end = datetime.strptime(end_date or market_today().isoformat(), "%Y-%m-%d").date()
    cursor_dt = datetime.combine(end, datetime.strptime("15:00", "%H:%M").time())

    rows_by_dt: dict[str, dict[str, Any]] = {}
    for _ in range(max_pages):
        cursor = cursor_dt.strftime("%Y%m%d%H%M")
        try:
            rows = _mkline_page(stock_code, cursor)
        except Exception as exc:
            logger.warning(f"EMA T minute fetch failed for {stock_code}: {exc}")
            break
        if not rows:
            break

        parsed_dts: list[datetime] = []
        for item in rows:
            if len(item) < 6:
                continue
            try:
                item_dt = _parse_raw_dt(item[0])
                item_date = item_dt.date()
                if item_date < start or item_date > end:
                    parsed_dts.append(item_dt)
                    continue
                parsed_dts.append(item_dt)
                rows_by_dt[_format_dt(item_dt)] = {
                    "code": stock_code,
                    "date": item_dt.strftime("%Y-%m-%d"),
                    "time": item_dt.strftime("%H:%M"),
                    "datetime": _format_dt(item_dt),
                    "open": float(item[1]),
                    "close": float(item[2]),
                    "high": float(item[3]),
                    "low": float(item[4]),
                    "volume": float(item[5]),
                }
            except (TypeError, ValueError):
                continue

        if not parsed_dts:
            break
        oldest = min(parsed_dts)
        if oldest.date() <= start or len(rows) < 800:
            break
        cursor_dt = oldest - timedelta(minutes=1)

    bars = sorted(rows_by_dt.values(), key=lambda row: row["datetime"])
    return bars


def _fetch_minute_bars_cached(
    code: str,
    start_date: str,
    end_date: str,
    cache: MinuteCache | None = None,
    max_pages: int = 12,
) -> list[dict[str, Any]]:
    if cache is None:
        return fetch_minute_bars(code, start_date, end_date, max_pages=max_pages)
    key = (normalize_codes([code])[0], start_date, end_date, max_pages)
    if key not in cache:
        cache[key] = fetch_minute_bars(code, start_date, end_date, max_pages=max_pages)
    return [row.copy() for row in cache[key]]


def add_ema_columns(bars: list[dict[str, Any]], params: EmaTParams) -> list[dict[str, Any]]:
    if not bars:
        return []
    df = pd.DataFrame(bars).sort_values("datetime").copy()
    df["ema"] = df["close"].ewm(span=params.ema_span, adjust=False, min_periods=1).mean()
    df["upper"] = df["ema"] * (1 + params.threshold_pct / 100)
    df["lower"] = df["ema"] * (1 - params.threshold_pct / 100)
    return df.to_dict("records")


def _zone(price: float, upper: float, lower: float) -> str:
    if price >= upper:
        return "above_upper"
    if price <= lower:
        return "below_lower"
    return "mid"


def _empty_state(account_id: int, code: str) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "code": code,
        "phase": "neutral",
        "high_cross_count": 0,
        "low_cross_count": 0,
        "last_zone": None,
        "opened_side": None,
        "opened_cycle_id": None,
        "opened_price": None,
        "opened_datetime": None,
        "last_bar_datetime": None,
        "last_quote_datetime": None,
        "last_quote_price": None,
        "last_quote_source": None,
        "updated_at": _now_iso(),
    }


def _load_states(conn: sqlite3.Connection, account_id: int, codes: list[str]) -> dict[str, dict[str, Any]]:
    states = {code: _empty_state(account_id, code) for code in codes}
    cursor = conn.execute(
            f"""SELECT account_id, code, phase, high_cross_count, low_cross_count, last_zone,
                   opened_side, opened_cycle_id, opened_price, opened_datetime,
                   last_bar_datetime, last_quote_datetime, last_quote_price,
                   last_quote_source, updated_at
            FROM ema_t_states
            WHERE account_id = ? AND code IN ({','.join(['?'] * len(codes))})""",
        [account_id, *codes],
    )
    cols = [d[0] for d in cursor.description]
    for row in cursor.fetchall():
        states[row[1]] = dict(zip(cols, row))
    return states


def _save_state(conn: sqlite3.Connection, state: dict[str, Any]) -> None:
    state["updated_at"] = _now_iso()
    conn.execute(
        """INSERT OR REPLACE INTO ema_t_states (
               account_id, code, phase, high_cross_count, low_cross_count, last_zone,
               opened_side, opened_cycle_id, opened_price, opened_datetime,
               last_bar_datetime, last_quote_datetime, last_quote_price,
               last_quote_source, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            state["account_id"],
            state["code"],
            state["phase"],
            state["high_cross_count"],
            state["low_cross_count"],
            state["last_zone"],
            state["opened_side"],
            state["opened_cycle_id"],
            state["opened_price"],
            state["opened_datetime"],
            state["last_bar_datetime"],
            state.get("last_quote_datetime"),
            state.get("last_quote_price"),
            state.get("last_quote_source"),
            state["updated_at"],
        ),
    )


def _load_limit(conn: sqlite3.Connection, account_id: int, trade_date: str) -> dict[str, int]:
    row = conn.execute(
        """SELECT opened_cycles, completed_cycles, orders
           FROM ema_t_daily_limits
           WHERE account_id = ? AND trade_date = ?""",
        (account_id, trade_date),
    ).fetchone()
    if row:
        return {"opened_cycles": row[0], "completed_cycles": row[1], "orders": row[2]}
    return {"opened_cycles": 0, "completed_cycles": 0, "orders": 0}


def _save_limit(conn: sqlite3.Connection, account_id: int, trade_date: str, limit: dict[str, int]) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO ema_t_daily_limits (
               account_id, trade_date, opened_cycles, completed_cycles, orders
           ) VALUES (?, ?, ?, ?, ?)""",
        (
            account_id,
            trade_date,
            limit["opened_cycles"],
            limit["completed_cycles"],
            limit["orders"],
        ),
    )


def _stock_name(conn: sqlite3.Connection, code: str) -> str:
    row = conn.execute("SELECT name FROM stocks WHERE code = ? LIMIT 1", (code,)).fetchone()
    return row[0] if row else code


def _create_cycle(
    conn: sqlite3.Connection,
    account_id: int,
    code: str,
    side: str,
    shares: int,
    price: float,
    dt: str,
    reason: str,
) -> int:
    now = _now_iso()
    conn.execute(
        """INSERT INTO ema_t_cycles (
               account_id, code, name, side, shares, open_price, open_datetime,
               status, open_reason, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)""",
        (account_id, code, _stock_name(conn, code), side, shares, price, dt, reason, now, now),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _close_cycle(conn: sqlite3.Connection, cycle_id: int, close_price: float, close_dt: str, reason: str) -> float:
    row = conn.execute(
        "SELECT side, shares, open_price FROM ema_t_cycles WHERE id = ?",
        (cycle_id,),
    ).fetchone()
    if not row:
        return 0.0
    side, shares, open_price = row
    gross_pnl = (open_price - close_price) * shares if side == "high_sell" else (close_price - open_price) * shares
    conn.execute(
        """UPDATE ema_t_cycles
           SET close_price = ?, close_datetime = ?, gross_pnl = ?, status = 'closed',
               close_reason = ?, updated_at = ?
           WHERE id = ?""",
        (close_price, close_dt, gross_pnl, reason, _now_iso(), cycle_id),
    )
    return gross_pnl


def _record_order_event(
    conn: sqlite3.Connection,
    account_id: int,
    state_before: dict[str, Any],
    state_after: dict[str, Any],
    bar: dict[str, Any],
    signal: str,
    direction: str,
    shares: int,
    result: dict[str, Any],
    reason: str,
    cycle_id: int | None = None,
    adapter: str = "paper",
) -> None:
    event_status = _order_event_status(result)
    conn.execute(
        """INSERT INTO ema_t_order_events (
               account_id, code, signal, direction, shares, price, trade_datetime,
               ema, upper, lower, phase_before, phase_after, status, adapter,
               client_order_id, reason, error, response_json, cycle_id, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            account_id,
            state_before["code"],
            signal,
            direction,
            shares,
            round(float(bar["close"]), 3),
            bar["datetime"],
            float(bar["ema"]),
            float(bar["upper"]),
            float(bar["lower"]),
            state_before.get("phase"),
            state_after.get("phase"),
            event_status,
            adapter,
            result.get("client_order_id"),
            reason,
            result.get("error"),
            json.dumps(result, ensure_ascii=False, default=str),
            cycle_id,
            _now_iso(),
        ),
    )


def _order_event_status(result: dict[str, Any]) -> str:
    if result.get("cycle_effective"):
        return "success"
    if result.get("accepted") and not result.get("filled"):
        return "pending"
    return "failed"


def _is_live_adapter(adapter: str | None) -> bool:
    return (adapter or PAPER_ADAPTER).strip().lower() in LIVE_ADAPTERS


def _pending_order_from_row(row: sqlite3.Row) -> dict[str, Any]:
    response: dict[str, Any] = _safe_json_loads(row["response_json"], {})
    if not isinstance(response, dict):
        response = {}
    return {
        "id": row["id"],
        "code": row["code"],
        "signal": row["signal"],
        "direction": row["direction"],
        "shares": row["shares"],
        "price": row["price"],
        "trade_datetime": row["trade_datetime"],
        "ema": row["ema"],
        "upper": row["upper"],
        "lower": row["lower"],
        "phase_before": row["phase_before"],
        "phase_after": row["phase_after"],
        "adapter": row["adapter"],
        "client_order_id": row["client_order_id"],
        "reason": row["reason"],
        "cycle_id": row["cycle_id"],
        "broker_order_id": response.get("broker_order_id"),
        "order_status": response.get("order_status"),
        "response": response,
        "created_at": row["created_at"],
    }


def _pending_live_orders(
    conn: sqlite3.Connection,
    account_id: int,
    adapter: str | None,
    codes: list[str] | None = None,
    trade_date: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if not _is_live_adapter(adapter):
        return []
    clauses = [
        "account_id = ?",
        "status = 'pending'",
        f"adapter IN ({','.join('?' for _ in LIVE_ADAPTERS)})",
    ]
    params: list[Any] = [account_id, *sorted(LIVE_ADAPTERS)]
    clean_codes = normalize_codes(codes or [])
    if clean_codes:
        clauses.append(f"code IN ({','.join('?' for _ in clean_codes)})")
        params.extend(clean_codes)
    if trade_date:
        clauses.append("substr(trade_datetime, 1, 10) = ?")
        params.append(trade_date)

    rows = conn.execute(
        f"""SELECT id, code, signal, direction, shares, price, trade_datetime,
                   ema, upper, lower, phase_before, phase_after, adapter,
                   client_order_id, reason, response_json, cycle_id, created_at
            FROM ema_t_order_events
            WHERE {' AND '.join(clauses)}
            ORDER BY id DESC
            LIMIT ?""",
        (*params, max(1, int(limit))),
    ).fetchall()
    return [_pending_order_from_row(row) for row in rows]


def _pending_live_order_summary(
    adapter: str = "broker",
    account_names: list[str] | None = None,
    trade_date: str | None = None,
    limit_per_account: int = 50,
) -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    names = account_names or MANAGED_ACCOUNT_NAMES
    init_ema_t_tables()
    conn = _connect(row_factory=True)
    accounts: list[dict[str, Any]] = []
    total_pending = 0
    try:
        for account_name in names:
            account_id = _find_ema_account(account_name)
            if account_id is None:
                accounts.append(
                    {
                        "account_name": account_name,
                        "account_id": None,
                        "exists": False,
                        "pending_count": 0,
                        "codes": [],
                        "orders": [],
                    }
                )
                continue
            _, params = _live_account_params(account_name)
            codes = params.active_t_codes
            orders = _pending_live_orders(
                conn,
                account_id,
                adapter_name,
                codes=codes,
                trade_date=trade_date,
                limit=limit_per_account,
            )
            by_code: dict[str, int] = {}
            for order in orders:
                code = str(order.get("code") or "")
                by_code[code] = by_code.get(code, 0) + 1
            total_pending += len(orders)
            accounts.append(
                {
                    "account_name": account_name,
                    "account_id": account_id,
                    "exists": True,
                    "pending_count": len(orders),
                    "codes": codes,
                    "by_code": by_code,
                    "orders": orders,
                }
            )
    finally:
        conn.close()
    return {
        "success": True,
        "adapter": adapter_name,
        "trade_date": trade_date,
        "pending_count": total_pending,
        "accounts": accounts,
    }


def _latest_pending_live_order(
    conn: sqlite3.Connection,
    account_id: int,
    code: str,
    trade_date: str,
    adapter: str | None,
) -> dict[str, Any] | None:
    rows = _pending_live_orders(conn, account_id, adapter, codes=[code], trade_date=trade_date, limit=1)
    if not rows:
        return None
    return rows[0]


def _pending_order_block_result(pending_order: dict[str, Any], adapter: str | None) -> dict[str, Any]:
    return {
        "success": False,
        "accepted": False,
        "filled": False,
        "filled_shares": 0,
        "cycle_effective": False,
        "adapter": (adapter or PAPER_ADAPTER).strip().lower(),
        "order_status": "blocked_pending_order",
        "pending_order": pending_order,
        "error": "Live pending order exists for this stock; skip new EMA-T order until it is resolved.",
    }


def _trade_time_from_dt(dt: str) -> str:
    return dt.split(" ", 1)[1] if " " in dt else "09:30:00"


def _paper_buy_with_conn(
    conn: sqlite3.Connection,
    account_id: int,
    code: str,
    price: float,
    shares: int,
    trade_date: str,
    reason: str,
    trade_time: str,
) -> dict[str, Any]:
    account = conn.execute("SELECT cash FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
    if not account:
        return {"success": False, "error": "Account not found"}

    amount = price * shares
    commission = max(amount * 0.0003, 5.0)
    total_cost = amount + commission
    if total_cost > float(account["cash"]):
        return {"success": False, "error": f"Insufficient cash. Need {total_cost:.2f}, have {float(account['cash']):.2f}"}

    stock_name = _stock_name(conn, code)
    conn.execute("UPDATE paper_accounts SET cash = cash - ? WHERE id = ?", (total_cost, account_id))

    existing = conn.execute(
        "SELECT shares, avg_cost FROM paper_positions WHERE account_id = ? AND code = ?",
        (account_id, code),
    ).fetchone()
    if existing:
        old_shares, old_cost = int(existing["shares"]), float(existing["avg_cost"])
        new_shares = old_shares + shares
        new_avg = (old_cost * old_shares + price * shares) / new_shares
        conn.execute(
            "UPDATE paper_positions SET shares = ?, avg_cost = ?, target_price = NULL, stop_price = NULL WHERE account_id = ? AND code = ?",
            (new_shares, new_avg, account_id, code),
        )
    else:
        conn.execute(
            """INSERT INTO paper_positions (
                   account_id, code, name, shares, avg_cost, buy_date, target_price, stop_price
               ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)""",
            (account_id, code, stock_name, shares, price, trade_date),
        )

    conn.execute(
        """INSERT INTO paper_trades (
               account_id, code, name, direction, price, shares, amount, commission,
               trade_date, trade_time, reason
           ) VALUES (?, ?, ?, 'buy', ?, ?, ?, ?, ?, ?, ?)""",
        (account_id, code, stock_name, price, shares, amount, commission, trade_date, trade_time, reason),
    )
    trade_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    return {"success": True, "cost": total_cost, "commission": commission, "trade_id": trade_id}


def _paper_sell_with_conn(
    conn: sqlite3.Connection,
    account_id: int,
    code: str,
    price: float,
    shares: int,
    trade_date: str,
    reason: str,
    trade_time: str,
) -> dict[str, Any]:
    pos = conn.execute(
        "SELECT shares, avg_cost, name, buy_date FROM paper_positions WHERE account_id = ? AND code = ?",
        (account_id, code),
    ).fetchone()
    if not pos:
        return {"success": False, "error": f"No position in {code}"}

    buy_date = pos["buy_date"]
    if buy_date and buy_date >= trade_date:
        return {"success": False, "error": f"T+1: cannot sell {code} bought on {buy_date} (today={trade_date})"}

    pos_shares = int(pos["shares"])
    if shares == 0:
        shares = pos_shares
    if shares > pos_shares:
        return {"success": False, "error": f"Only have {pos_shares} shares"}

    amount = price * shares
    commission = max(amount * 0.0003, 5.0)
    stamp_tax = amount * 0.0005
    net_proceeds = amount - commission - stamp_tax
    conn.execute("UPDATE paper_accounts SET cash = cash + ? WHERE id = ?", (net_proceeds, account_id))

    remaining = pos_shares - shares
    if remaining == 0:
        conn.execute("DELETE FROM paper_positions WHERE account_id = ? AND code = ?", (account_id, code))
    else:
        conn.execute(
            "UPDATE paper_positions SET shares = ? WHERE account_id = ? AND code = ?",
            (remaining, account_id, code),
        )

    stock_name = pos["name"] or _stock_name(conn, code)
    pnl = (price - float(pos["avg_cost"])) * shares
    conn.execute(
        """INSERT INTO paper_trades (
               account_id, code, name, direction, price, shares, amount, commission,
               trade_date, trade_time, reason
           ) VALUES (?, ?, ?, 'sell', ?, ?, ?, ?, ?, ?, ?)""",
        (account_id, code, stock_name, price, shares, amount, commission + stamp_tax, trade_date, trade_time, reason),
    )
    trade_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    return {"success": True, "proceeds": net_proceeds, "pnl": pnl, "trade_id": trade_id}


def _live_trading_enabled() -> bool:
    return (
        os.getenv(LIVE_TRADING_ENABLED_ENV) == "1"
        and os.getenv(LIVE_TRADING_CONFIRM_ENV) == LIVE_TRADING_CONFIRM_VALUE
    )


def execution_adapter_status(adapter: str | None = None) -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    supported_adapters = [PAPER_ADAPTER, *sorted(LIVE_ADAPTERS)]
    live_enabled = _live_trading_enabled()
    broker_cmd_configured = bool(os.getenv(BROKER_ORDER_CMD_ENV))
    broker_account_cmd_configured = bool(os.getenv(BROKER_ACCOUNT_CMD_ENV))
    broker_order_status_cmd_configured = bool(os.getenv(BROKER_ORDER_STATUS_CMD_ENV))
    risk_limits = {
        "max_order_shares": max(100, _env_int(LIVE_MAX_ORDER_SHARES_ENV, LIVE_DEFAULT_MAX_ORDER_SHARES)),
        "max_order_notional": max(0.0, _env_float(LIVE_MAX_ORDER_NOTIONAL_ENV, LIVE_DEFAULT_MAX_ORDER_NOTIONAL)),
        "env": {
            "max_order_shares": LIVE_MAX_ORDER_SHARES_ENV,
            "max_order_notional": LIVE_MAX_ORDER_NOTIONAL_ENV,
        },
    }

    if adapter_name == PAPER_ADAPTER:
        return {
            "adapter": adapter_name,
            "ready": True,
            "status": "paper",
            "mode": "paper",
            "message": "Paper execution only; no broker orders are sent.",
            "supported_adapters": supported_adapters,
            "live_trading_enabled": live_enabled,
            "broker_order_cmd_configured": broker_cmd_configured,
            "broker_account_cmd_configured": broker_account_cmd_configured,
            "broker_order_status_cmd_configured": broker_order_status_cmd_configured,
            "runtime_guard_enabled": False,
            "allowed_runtime_advice_levels": sorted(LIVE_ALLOWED_ADVICE_LEVELS),
            "risk_limits": risk_limits,
            "required_env": {
                "enable": LIVE_TRADING_ENABLED_ENV,
                "confirm": LIVE_TRADING_CONFIRM_ENV,
                "broker_order_cmd": BROKER_ORDER_CMD_ENV,
                "broker_account_cmd": BROKER_ACCOUNT_CMD_ENV,
                "broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV,
            },
        }

    if adapter_name not in LIVE_ADAPTERS:
        return {
            "adapter": adapter_name,
            "ready": False,
            "status": "unknown_adapter",
            "mode": "unsupported",
            "message": f"Execution adapter '{adapter_name}' is not implemented.",
            "supported_adapters": supported_adapters,
            "live_trading_enabled": live_enabled,
            "broker_order_cmd_configured": broker_cmd_configured,
            "broker_account_cmd_configured": broker_account_cmd_configured,
            "broker_order_status_cmd_configured": broker_order_status_cmd_configured,
            "runtime_guard_enabled": False,
            "allowed_runtime_advice_levels": sorted(LIVE_ALLOWED_ADVICE_LEVELS),
            "risk_limits": risk_limits,
            "required_env": {
                "enable": LIVE_TRADING_ENABLED_ENV,
                "confirm": LIVE_TRADING_CONFIRM_ENV,
                "broker_order_cmd": BROKER_ORDER_CMD_ENV,
                "broker_account_cmd": BROKER_ACCOUNT_CMD_ENV,
                "broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV,
            },
        }

    if not live_enabled:
        status = "live_env_disabled"
        message = (
            f"Live trading disabled. Set {LIVE_TRADING_ENABLED_ENV}=1 and "
            f"{LIVE_TRADING_CONFIRM_ENV}={LIVE_TRADING_CONFIRM_VALUE} only after broker integration is ready."
        )
    elif not broker_cmd_configured:
        status = "broker_cmd_missing"
        message = f"Live trading enabled but {BROKER_ORDER_CMD_ENV} is not configured."
    else:
        status = "ready"
        message = "Broker bridge command is configured and live trading gates are enabled."

    return {
        "adapter": adapter_name,
        "ready": status == "ready",
        "status": status,
        "mode": "live",
        "message": message,
        "supported_adapters": supported_adapters,
        "live_trading_enabled": live_enabled,
        "broker_order_cmd_configured": broker_cmd_configured,
        "broker_account_cmd_configured": broker_account_cmd_configured,
        "broker_order_status_cmd_configured": broker_order_status_cmd_configured,
        "runtime_guard_enabled": True,
        "allowed_runtime_advice_levels": sorted(LIVE_ALLOWED_ADVICE_LEVELS),
        "risk_limits": risk_limits,
        "required_env": {
            "enable": LIVE_TRADING_ENABLED_ENV,
            "confirm": LIVE_TRADING_CONFIRM_ENV,
            "broker_order_cmd": BROKER_ORDER_CMD_ENV,
            "broker_account_cmd": BROKER_ACCOUNT_CMD_ENV,
            "broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV,
        },
    }


def _live_runtime_guard() -> dict[str, Any]:
    advice = runtime_advice()
    level = str(advice.get("level") or "")
    return {
        "allowed": level in LIVE_ALLOWED_ADVICE_LEVELS,
        "level": level,
        "action": advice.get("action"),
        "message": advice.get("message"),
        "reasons": list(advice.get("reasons") or [])[:5],
        "warnings": list(advice.get("warnings") or [])[:5],
        "allowed_levels": sorted(LIVE_ALLOWED_ADVICE_LEVELS),
    }


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _intent_risk_review(intent: EmaTOrderIntent) -> dict[str, Any]:
    max_shares = max(100, _env_int(LIVE_MAX_ORDER_SHARES_ENV, LIVE_DEFAULT_MAX_ORDER_SHARES))
    max_notional = max(0.0, _env_float(LIVE_MAX_ORDER_NOTIONAL_ENV, LIVE_DEFAULT_MAX_ORDER_NOTIONAL))
    notional = float(intent.price) * int(intent.shares)
    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool, message: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "message": message})

    add_check("valid_code", bool(re.fullmatch(r"\d{6}", intent.code)), "Stock code must be a 6-digit A-share code.")
    add_check("valid_direction", intent.direction in {"buy", "sell"}, "Direction must be buy or sell.")
    add_check("valid_signal", intent.signal in {"sell_high", "buy_low", "rebuy_avg", "resell_avg"}, "Signal must be an EMA-T signal.")
    add_check("direction_matches_signal", (
        (intent.signal in {"sell_high", "resell_avg"} and intent.direction == "sell")
        or (intent.signal in {"buy_low", "rebuy_avg"} and intent.direction == "buy")
    ), "Order direction must match the EMA-T signal.")
    add_check("board_lot", intent.shares > 0 and intent.shares % 100 == 0, "Shares must be a positive 100-share board lot.")
    add_check("max_shares", intent.shares <= max_shares, f"Shares must not exceed {max_shares}.")
    add_check("positive_price", intent.price > 0, "Order price must be positive.")
    add_check("max_notional", max_notional <= 0 or notional <= max_notional, f"Order notional must not exceed {max_notional:.2f}.")
    add_check("trade_date_today", intent.trade_date == market_today().isoformat(), "Live order trade_date must match current market date.")
    trade_dt = _parse_quote_dt(f"{intent.trade_date} {intent.trade_time}")
    add_check("trade_time_session", bool(trade_dt and _is_trading_quote_time(trade_dt)), "Live order time must be inside A-share trading session.")

    broker_required_checks = [
        "available_cash" if intent.direction == "buy" else "available_sellable_position",
        "price_limit_band",
        "account_login_and_order_route",
        "duplicate_order_idempotency",
    ]
    return {
        "passed": all(item["passed"] for item in checks),
        "notional": round(notional, 2),
        "checks": checks,
        "broker_required_checks": broker_required_checks,
        "limits": {
            "max_order_shares": max_shares,
            "max_order_notional": max_notional,
            "env": {
                "max_order_shares": LIVE_MAX_ORDER_SHARES_ENV,
                "max_order_notional": LIVE_MAX_ORDER_NOTIONAL_ENV,
            },
        },
    }


def _intent_payload(intent: EmaTOrderIntent, adapter: str, account_id: int | None = None) -> dict[str, Any]:
    client_order_id = _client_order_id(intent, account_id)
    return {
        "schema": "ema_t_order_intent.v1",
        "strategy": "ema_t",
        "adapter": adapter,
        "account_id": account_id,
        "client_order_id": client_order_id,
        "created_at": _now_iso(),
        "intent": intent.__dict__,
        "risk": _intent_risk_review(intent),
    }


def _client_order_id(intent: EmaTOrderIntent, account_id: int | None = None) -> str:
    date_part = "".join(ch for ch in str(intent.trade_date) if ch.isdigit())[:8]
    time_part = "".join(ch for ch in str(intent.trade_time) if ch.isdigit())[:6] or "000000"
    account_part = str(account_id if account_id is not None else 0)
    return (
        f"EMAT-{account_part}-{intent.code}-{intent.signal}-{intent.direction}-"
        f"{date_part}{time_part}-{int(intent.shares)}"
    )


def _preflight_payload(adapter: str, account_id: int | None = None) -> dict[str, Any]:
    return {
        "schema": "ema_t_broker_preflight.v1",
        "strategy": "ema_t",
        "adapter": adapter,
        "account_id": account_id,
        "created_at": _now_iso(),
        "checks": {
            "transport": "stdin_json_stdout_json",
            "order_schema": "ema_t_order_intent.v1",
            "order_payload_includes_risk_review": True,
            "broker_must_validate": [
                "available_cash",
                "available_sellable_position",
                "price_limit_band",
                "duplicate_order_idempotency",
            ],
            "dry_run_only": True,
        },
    }


def _run_broker_bridge_command(broker_cmd: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            shlex.split(broker_cmd),
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=BROKER_ORDER_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception as exc:
        return {
            "success": False,
            "returncode": None,
            "broker_response": {},
            "stderr": "",
            "error": f"Broker bridge execution failed: {exc}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    try:
        broker_response = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        broker_response = {"raw_stdout": stdout}

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "broker_response": broker_response,
        "stderr": stderr,
        "error": broker_response.get("error") or stderr or (
            None if proc.returncode == 0 else f"Broker bridge exited with code {proc.returncode}"
        ),
    }


def _order_status_payload(adapter: str, account_id: int, pending_orders: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "ema_t_broker_order_status.v1",
        "strategy": "ema_t",
        "adapter": adapter,
        "account_id": account_id,
        "created_at": _now_iso(),
        "pending_orders": [
            {
                "event_id": item["id"],
                "code": item["code"],
                "signal": item["signal"],
                "direction": item["direction"],
                "shares": item["shares"],
                "price": item["price"],
                "trade_datetime": item["trade_datetime"],
                "client_order_id": item.get("client_order_id"),
                "broker_order_id": item.get("broker_order_id"),
                "order_status": item.get("order_status"),
            }
            for item in pending_orders
        ],
    }


def _run_broker_order_status_command(status_cmd: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            shlex.split(status_cmd),
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=BROKER_ORDER_STATUS_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception as exc:
        return {
            "success": False,
            "returncode": None,
            "broker_response": {},
            "stderr": "",
            "error": f"Broker order status bridge execution failed: {exc}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    try:
        broker_response = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        broker_response = {"raw_stdout": stdout}

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "broker_response": broker_response,
        "stderr": stderr,
        "error": broker_response.get("error") or stderr or (
            None if proc.returncode == 0 else f"Broker order status bridge exited with code {proc.returncode}"
        ),
    }


def broker_order_status_status(adapter: str = "broker") -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    configured = bool(os.getenv(BROKER_ORDER_STATUS_CMD_ENV))
    if adapter_name not in LIVE_ADAPTERS:
        return {
            "success": False,
            "adapter": adapter_name,
            "ready": False,
            "status": "unsupported_adapter",
            "message": f"Order status reconciliation is only used by live adapters: {sorted(LIVE_ADAPTERS)}.",
            "broker_order_status_cmd_configured": configured,
            "required_env": {"broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV},
        }
    return {
        "success": True,
        "adapter": adapter_name,
        "ready": configured,
        "status": "ready" if configured else "order_status_cmd_missing",
        "message": (
            "Broker order status bridge is configured."
            if configured
            else f"{BROKER_ORDER_STATUS_CMD_ENV} is not configured; pending live orders cannot be reconciled."
        ),
        "broker_order_status_cmd_configured": configured,
        "required_env": {"broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV},
        "timeout_seconds": BROKER_ORDER_STATUS_TIMEOUT_SECONDS,
    }


FILLED_ORDER_STATUSES = {"filled", "all_filled", "completed", "done"}
REJECTED_ORDER_STATUSES = {"rejected", "cancelled", "canceled", "expired", "failed"}


def _normalize_broker_order_status_update(raw: dict[str, Any], expected_shares: int) -> dict[str, Any]:
    status = str(raw.get("order_status") or raw.get("status") or "").strip().lower()
    filled_shares = _optional_int(
        raw.get("filled_shares", raw.get("filled_qty", raw.get("executed_qty", raw.get("cum_qty"))))
    )
    fill_price = _optional_float(raw.get("avg_fill_price", raw.get("fill_price", raw.get("price"))))
    filled = bool(raw.get("filled")) or status in FILLED_ORDER_STATUSES
    rejected = status in REJECTED_ORDER_STATUSES or bool(raw.get("rejected"))
    if filled_shares is not None and filled_shares >= expected_shares:
        filled = True
        rejected = False
    partial = filled_shares is not None and 0 < filled_shares < expected_shares and not filled
    if not status:
        if filled:
            status = "filled"
        elif rejected:
            status = "rejected"
        elif partial:
            status = "partial_filled"
        else:
            status = "accepted"
    return {
        "order_status": status,
        "filled": filled,
        "rejected": rejected,
        "partial": partial,
        "filled_shares": filled_shares,
        "fill_price": fill_price,
        "filled_at": raw.get("filled_at") or raw.get("updated_at") or raw.get("trade_datetime"),
        "error": raw.get("error") or raw.get("message") if rejected else raw.get("error"),
        "raw": raw,
    }


def _merged_pending_response(pending_order: dict[str, Any], normalized: dict[str, Any]) -> dict[str, Any]:
    response = dict(pending_order.get("response") or {})
    response["status_update"] = normalized["raw"]
    response["order_status"] = normalized["order_status"]
    response["filled"] = normalized["filled"]
    response["filled_shares"] = normalized["filled_shares"]
    if normalized.get("fill_price") is not None:
        response["avg_fill_price"] = normalized["fill_price"]
    if normalized.get("filled_at"):
        response["filled_at"] = normalized["filled_at"]
    if normalized.get("error"):
        response["error"] = normalized["error"]
    return response


def _update_pending_event(
    conn: sqlite3.Connection,
    pending_order: dict[str, Any],
    *,
    status: str,
    response_json: dict[str, Any],
    error: str | None = None,
    cycle_id: int | None = None,
    phase_after: str | None = None,
    price: float | None = None,
) -> None:
    conn.execute(
        """UPDATE ema_t_order_events
           SET status = ?, response_json = ?, error = ?, cycle_id = ?,
               phase_after = COALESCE(?, phase_after), price = COALESCE(?, price)
           WHERE id = ? AND status = 'pending'""",
        (
            status,
            json.dumps(response_json, ensure_ascii=False, default=str),
            error,
            cycle_id if cycle_id is not None else pending_order.get("cycle_id"),
            phase_after,
            price,
            pending_order["id"],
        ),
    )


def _apply_pending_order_update(
    conn: sqlite3.Connection,
    account_id: int,
    pending_order: dict[str, Any],
    update: dict[str, Any],
) -> dict[str, Any]:
    normalized = _normalize_broker_order_status_update(update, int(pending_order["shares"]))
    merged_response = _merged_pending_response(pending_order, normalized)
    base_result = {
        "event_id": pending_order["id"],
        "code": pending_order["code"],
        "signal": pending_order["signal"],
        "client_order_id": pending_order.get("client_order_id"),
        "broker_order_id": pending_order.get("broker_order_id") or update.get("broker_order_id"),
        "order_status": normalized["order_status"],
        "filled": normalized["filled"],
        "filled_shares": normalized["filled_shares"],
    }

    if normalized["rejected"]:
        _update_pending_event(
            conn,
            pending_order,
            status="failed",
            response_json=merged_response,
            error=normalized.get("error") or f"Broker order ended as {normalized['order_status']}.",
        )
        return {**base_result, "success": True, "applied": True, "cycle_effective": False, "final_status": "failed"}

    if not normalized["filled"]:
        _update_pending_event(
            conn,
            pending_order,
            status="pending",
            response_json=merged_response,
            error=normalized.get("error"),
        )
        return {**base_result, "success": True, "applied": False, "cycle_effective": False, "final_status": "pending"}

    signal = str(pending_order["signal"])
    code = str(pending_order["code"])
    fill_price = float(normalized["fill_price"] if normalized["fill_price"] is not None else pending_order["price"])
    fill_dt = str(normalized.get("filled_at") or pending_order["trade_datetime"])
    trade_date = fill_dt[:10] if len(fill_dt) >= 10 else str(pending_order["trade_datetime"])[:10]
    reason = f"{pending_order.get('reason') or 'ema_t:pending'}:broker_fill"
    states = _load_states(conn, account_id, [code])
    state = states[code]
    limit = _load_limit(conn, account_id, trade_date)
    cycle_id = pending_order.get("cycle_id")
    cycle_pnl = None

    if signal == "sell_high":
        cycle_id = _create_cycle(conn, account_id, code, "high_sell", int(pending_order["shares"]), fill_price, fill_dt, reason)
        state.update({
            "phase": "wait_rebuy",
            "opened_side": "high_sell",
            "opened_cycle_id": cycle_id,
            "opened_price": fill_price,
            "opened_datetime": fill_dt,
            "high_cross_count": 0,
            "low_cross_count": 0,
        })
        limit["opened_cycles"] += 1
        limit["orders"] += 1
    elif signal == "buy_low":
        cycle_id = _create_cycle(conn, account_id, code, "low_buy", int(pending_order["shares"]), fill_price, fill_dt, reason)
        state.update({
            "phase": "wait_resell",
            "opened_side": "low_buy",
            "opened_cycle_id": cycle_id,
            "opened_price": fill_price,
            "opened_datetime": fill_dt,
            "high_cross_count": 0,
            "low_cross_count": 0,
        })
        limit["opened_cycles"] += 1
        limit["orders"] += 1
    elif signal in {"rebuy_avg", "resell_avg"}:
        close_cycle_id = int(cycle_id or state.get("opened_cycle_id") or 0)
        if close_cycle_id <= 0:
            _update_pending_event(
                conn,
                pending_order,
                status="pending",
                response_json={**merged_response, "state_error": "missing_open_cycle_id"},
                error="Broker fill reported, but no open EMA-T cycle was available to close.",
            )
            return {**base_result, "success": False, "applied": False, "cycle_effective": False, "final_status": "pending"}
        cycle_id = close_cycle_id
        cycle_pnl = _close_cycle(conn, close_cycle_id, fill_price, fill_dt, reason)
        state.update({
            "phase": "neutral",
            "opened_side": None,
            "opened_cycle_id": None,
            "opened_price": None,
            "opened_datetime": None,
            "high_cross_count": 0,
            "low_cross_count": 0,
        })
        limit["completed_cycles"] += 1
        limit["orders"] += 1
    else:
        _update_pending_event(
            conn,
            pending_order,
            status="failed",
            response_json={**merged_response, "state_error": "unknown_signal"},
            error=f"Unknown EMA-T pending signal '{signal}'.",
        )
        return {**base_result, "success": False, "applied": True, "cycle_effective": False, "final_status": "failed"}

    _save_state(conn, state)
    _save_limit(conn, account_id, trade_date, limit)
    _update_pending_event(
        conn,
        pending_order,
        status="success",
        response_json={**merged_response, "cycle_effective": True, "cycle_pnl": cycle_pnl},
        cycle_id=int(cycle_id) if cycle_id is not None else None,
        phase_after=state["phase"],
        price=fill_price,
    )
    return {
        **base_result,
        "success": True,
        "applied": True,
        "cycle_effective": True,
        "final_status": "success",
        "cycle_id": cycle_id,
        "cycle_pnl": cycle_pnl,
        "fill_price": fill_price,
        "filled_at": fill_dt,
    }


def _status_update_key(update: dict[str, Any]) -> tuple[str, str]:
    return (
        str(update.get("client_order_id") or "").strip(),
        str(update.get("broker_order_id") or "").strip(),
    )


def _reconcile_pending_live_orders_with_conn(
    conn: sqlite3.Connection,
    account_id: int,
    adapter: str,
    codes: list[str] | None = None,
) -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    pending_orders = _pending_live_orders(conn, account_id, adapter_name, codes=codes, limit=100)
    if not pending_orders:
        return {
            "success": True,
            "adapter": adapter_name,
            "account_id": account_id,
            "pending_count": 0,
            "checked": 0,
            "applied": 0,
            "message": "No pending live EMA-T orders to reconcile.",
            "results": [],
        }

    status_cmd = os.getenv(BROKER_ORDER_STATUS_CMD_ENV)
    if not status_cmd:
        return {
            "success": False,
            "adapter": adapter_name,
            "account_id": account_id,
            "pending_count": len(pending_orders),
            "checked": 0,
            "applied": 0,
            "required_env": {"broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV},
            "error": f"{BROKER_ORDER_STATUS_CMD_ENV} is not configured.",
            "results": [],
        }

    payload = _order_status_payload(adapter_name, account_id, pending_orders)
    bridge = _run_broker_order_status_command(status_cmd, payload)
    broker_response = bridge["broker_response"]
    if not bridge["success"] or broker_response.get("success") is False:
        return {
            "success": False,
            "adapter": adapter_name,
            "account_id": account_id,
            "pending_count": len(pending_orders),
            "checked": 0,
            "applied": 0,
            "payload": payload,
            "broker_response": broker_response,
            "returncode": bridge["returncode"],
            "error": broker_response.get("error") or bridge["error"],
            "results": [],
        }

    raw_updates = broker_response.get("statuses", broker_response.get("orders", []))
    if not isinstance(raw_updates, list):
        raw_updates = []
    updates_by_client: dict[str, dict[str, Any]] = {}
    updates_by_broker: dict[str, dict[str, Any]] = {}
    for item in raw_updates:
        if not isinstance(item, dict):
            continue
        client_key, broker_key = _status_update_key(item)
        if client_key:
            updates_by_client[client_key] = item
        if broker_key:
            updates_by_broker[broker_key] = item

    results: list[dict[str, Any]] = []
    for pending in sorted(pending_orders, key=lambda item: int(item["id"])):
        update = updates_by_client.get(str(pending.get("client_order_id") or ""))
        if update is None:
            update = updates_by_broker.get(str(pending.get("broker_order_id") or ""))
        if update is None:
            results.append({
                "event_id": pending["id"],
                "code": pending["code"],
                "client_order_id": pending.get("client_order_id"),
                "broker_order_id": pending.get("broker_order_id"),
                "success": True,
                "applied": False,
                "final_status": "pending",
                "order_status": "missing_status_update",
            })
            continue
        results.append(_apply_pending_order_update(conn, account_id, pending, update))

    applied = sum(1 for item in results if item.get("applied"))
    return {
        "success": True,
        "adapter": adapter_name,
        "account_id": account_id,
        "pending_count": len(pending_orders),
        "checked": len(raw_updates),
        "applied": applied,
        "payload": payload,
        "broker_response": broker_response,
        "returncode": bridge["returncode"],
        "results": results,
        "message": f"Reconciled {applied} pending EMA-T live orders.",
    }


def broker_order_status_reconcile(
    adapter: str = "broker",
    account_name: str = DEFAULT_ACCOUNT_NAME,
    account_id: int | None = None,
    codes: list[str] | None = None,
) -> dict[str, Any]:
    init_ema_t_tables()
    resolved_account_id = account_id if account_id is not None else _find_ema_account(account_name)
    if resolved_account_id is None:
        return {"success": False, "adapter": adapter, "account_name": account_name, "error": "EMA-T account not found."}
    conn = _connect(row_factory=True)
    try:
        result = _reconcile_pending_live_orders_with_conn(conn, int(resolved_account_id), adapter, codes=normalize_codes(codes or []))
        conn.commit()
        return {**result, "account_name": account_name}
    finally:
        conn.close()


def _bridge_check_result(
    *,
    name: str,
    configured: bool,
    payload: dict[str, Any] | None = None,
    run_result: dict[str, Any] | None = None,
    response_key: str = "broker_response",
    skipped_reason: str | None = None,
) -> dict[str, Any]:
    response = (run_result or {}).get(response_key) if run_result else None
    if response is None:
        response = {}
    response_success = bool(run_result and run_result.get("success") and response.get("success", True) is not False)
    status = "ok" if configured and response_success else "failed"
    if not configured:
        status = "missing_cmd"
    if skipped_reason:
        status = "skipped"
    return {
        "name": name,
        "configured": configured,
        "success": bool(configured and response_success) if not skipped_reason else False,
        "status": status,
        "schema": (payload or {}).get("schema"),
        "returncode": (run_result or {}).get("returncode") if run_result else None,
        "error": skipped_reason or (run_result or {}).get("error") or (response or {}).get("error"),
        "response": response,
    }


def _rehearsal_order_payload(intent: EmaTOrderIntent, adapter: str, account_id: int | None) -> dict[str, Any]:
    payload = _intent_payload(intent, adapter, account_id)
    local_risk = payload["risk"]
    payload["rehearsal"] = True
    payload["dry_run_only"] = True
    payload["local_risk_preview"] = local_risk
    payload["risk"] = {
        **local_risk,
        "passed": True,
        "rehearsal_override": True,
        "checks": [
            *list(local_risk.get("checks") or []),
            {
                "name": "dry_run_rehearsal_override",
                "passed": True,
                "message": "Bridge contract rehearsal only; this payload must not place a real order.",
            },
        ],
    }
    return payload


def bridge_contract_rehearsal(
    adapter: str = "broker",
    account_name: str = DEFAULT_ACCOUNT_NAME,
    codes: list[str] | None = None,
    send_order: bool = False,
) -> dict[str, Any]:
    """Dry-run bridge contract checks without mutating EMA-T state."""
    init_ema_t_tables()
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    account_id, params = _live_account_params(account_name, codes)
    selected_codes = normalize_codes(codes or []) or params.codes[:2] or DEFAULT_CODES[:2]
    quote_cmd = os.getenv(QUOTE_CMD_ENV)
    broker_cmd = os.getenv(BROKER_ORDER_CMD_ENV)
    account_cmd = os.getenv(BROKER_ACCOUNT_CMD_ENV)
    status_cmd = os.getenv(BROKER_ORDER_STATUS_CMD_ENV)
    checks: dict[str, dict[str, Any]] = {}

    quote_payload = _quote_request_payload(selected_codes, BRIDGE_QUOTE_PROVIDER)
    quote_run = _run_quote_bridge_command(quote_cmd, quote_payload) if quote_cmd else None
    checks["quote"] = _bridge_check_result(
        name="quote",
        configured=bool(quote_cmd),
        payload=quote_payload,
        run_result=quote_run,
        response_key="quote_response",
    )
    quote_response = checks["quote"].get("response") or {}
    quote_items = quote_response.get("quotes") if isinstance(quote_response, dict) else []
    first_quote = quote_items[0] if isinstance(quote_items, list) and quote_items else {}
    price = _optional_float((first_quote or {}).get("price")) or 10.0

    preflight_payload = _preflight_payload(adapter_name, account_id)
    preflight_run = _run_broker_bridge_command(broker_cmd, preflight_payload) if broker_cmd else None
    checks["preflight"] = _bridge_check_result(
        name="preflight",
        configured=bool(broker_cmd),
        payload=preflight_payload,
        run_result=preflight_run,
    )

    account_payload = _broker_account_snapshot_payload(adapter_name, account_name, account_id, params)
    account_run = _run_broker_account_command(account_cmd, account_payload) if account_cmd else None
    checks["account"] = _bridge_check_result(
        name="account",
        configured=bool(account_cmd),
        payload=account_payload,
        run_result=account_run,
    )

    order_payload = None
    order_run = None
    order_allowed = (
        bool(send_order)
        and os.getenv(BRIDGE_REHEARSAL_SEND_ORDER_ENV) == "1"
        and os.getenv(BRIDGE_REHEARSAL_CONFIRM_ENV) == BRIDGE_REHEARSAL_CONFIRM_VALUE
    )
    order_skip_reason = None
    if not order_allowed:
        order_skip_reason = (
            f"Dry-run order rehearsal skipped. Set {BRIDGE_REHEARSAL_SEND_ORDER_ENV}=1 and "
            f"{BRIDGE_REHEARSAL_CONFIRM_ENV}={BRIDGE_REHEARSAL_CONFIRM_VALUE}, then pass send_order=true."
        )
    else:
        intent = EmaTOrderIntent(
            code=selected_codes[0],
            signal="sell_high",
            direction="sell",
            price=price,
            shares=params.t_lot,
            trade_date=market_today().isoformat(),
            trade_time="10:00:00",
            reason="ema_t:bridge_contract_rehearsal",
        )
        order_payload = _rehearsal_order_payload(intent, adapter_name, account_id)
        order_run = _run_broker_bridge_command(broker_cmd, order_payload) if broker_cmd else None
    checks["order"] = _bridge_check_result(
        name="order",
        configured=bool(broker_cmd),
        payload=order_payload,
        run_result=order_run,
        skipped_reason=order_skip_reason,
    )

    synthetic_pending = [
        {
            "id": 0,
            "code": selected_codes[0],
            "signal": "sell_high",
            "direction": "sell",
            "shares": params.t_lot,
            "price": price,
            "trade_datetime": f"{market_today().isoformat()} 10:00:00",
            "client_order_id": (order_payload or {}).get("client_order_id") or f"EMAT-REHEARSAL-{selected_codes[0]}",
            "broker_order_id": (checks["order"].get("response") or {}).get("broker_order_id") or "HTTP-REHEARSAL-ORDER",
            "order_status": "accepted",
        }
    ]
    status_payload = _order_status_payload(adapter_name, int(account_id or 0), synthetic_pending)
    status_payload["rehearsal"] = True
    status_payload["dry_run_only"] = True
    status_run = _run_broker_order_status_command(status_cmd, status_payload) if status_cmd else None
    checks["order_status"] = _bridge_check_result(
        name="order_status",
        configured=bool(status_cmd),
        payload=status_payload,
        run_result=status_run,
    )

    required = ["quote", "preflight", "account", "order_status"]
    required_ok = all(checks[name].get("success") for name in required)
    order_ok = checks["order"].get("success") if order_allowed else None
    return {
        "success": True,
        "ready": bool(required_ok and (order_ok is not False)),
        "adapter": adapter_name,
        "account_name": account_name,
        "account_id": account_id,
        "codes": selected_codes,
        "generated_at": _now_iso(),
        "send_order_requested": bool(send_order),
        "send_order_allowed": order_allowed,
        "required_env": {
            "quote_cmd": QUOTE_CMD_ENV,
            "broker_order_cmd": BROKER_ORDER_CMD_ENV,
            "broker_account_cmd": BROKER_ACCOUNT_CMD_ENV,
            "broker_order_status_cmd": BROKER_ORDER_STATUS_CMD_ENV,
            "send_order": BRIDGE_REHEARSAL_SEND_ORDER_ENV,
            "confirm": BRIDGE_REHEARSAL_CONFIRM_ENV,
        },
        "checks": checks,
        "summary": {
            "required_checks": required,
            "required_ok": required_ok,
            "order_check": "ok" if order_ok else "skipped" if order_ok is None else "failed",
            "ok_count": sum(1 for item in checks.values() if item.get("success")),
            "total_count": len(checks),
        },
    }


def broker_bridge_preflight(
    adapter: str = "broker",
    account_id: int | None = None,
    enforce_runtime_guard: bool = True,
) -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    status = execution_adapter_status(adapter_name)
    if adapter_name not in LIVE_ADAPTERS:
        return {
            "success": False,
            "adapter": adapter_name,
            "adapter_status": status,
            "runtime_guard": None,
            "broker_response": None,
            "error": status["message"],
        }

    broker_cmd = os.getenv(BROKER_ORDER_CMD_ENV)
    if not broker_cmd:
        return {
            "success": False,
            "adapter": adapter_name,
            "adapter_status": status,
            "runtime_guard": None,
            "broker_response": None,
            "error": f"{BROKER_ORDER_CMD_ENV} is not configured.",
        }

    runtime_guard = _live_runtime_guard() if enforce_runtime_guard else None
    if runtime_guard and not runtime_guard["allowed"]:
        return {
            "success": False,
            "adapter": adapter_name,
            "adapter_status": status,
            "runtime_guard": runtime_guard,
            "broker_response": None,
            "error": (
                "Runtime guard blocked broker preflight: "
                f"{runtime_guard['level']} - {runtime_guard.get('message') or 'runtime is not ready'}"
            ),
        }

    payload = _preflight_payload(adapter_name, account_id)
    bridge = _run_broker_bridge_command(broker_cmd, payload)
    broker_response = bridge["broker_response"]
    preflight_success = bool(bridge["success"] and broker_response.get("success", True))
    return {
        "success": preflight_success,
        "adapter": adapter_name,
        "adapter_status": status,
        "runtime_guard": runtime_guard,
        "payload": payload,
        "broker_response": broker_response,
        "returncode": bridge["returncode"],
        "error": broker_response.get("error") or bridge["error"],
    }


def _live_account_params(account_name: str = DEFAULT_ACCOUNT_NAME, codes: list[str] | None = None) -> tuple[int | None, EmaTParams]:
    account_id = _find_ema_account(account_name)
    raw_params: dict[str, Any] = {}
    if account_id is not None:
        account = pt.get_account(account_id)
        if account:
            try:
                raw_params = _safe_json_loads(account["strategy_params"], {})
            except (KeyError, TypeError, IndexError):
                raw_params = {}
    if codes is not None:
        raw_params = {**raw_params, "codes": normalize_codes(codes)}
    params = params_from_dict(raw_params)
    if not params.codes:
        params = params_from_dict({**raw_params, "codes": DEFAULT_CODES})
    return account_id, params


def _broker_account_expected_positions(params: EmaTParams) -> list[dict[str, Any]]:
    return [
        {
            "code": code,
            "expected_base_shares": params.initial_shares,
            "required_sellable_shares": params.t_lot,
            "t_lot": params.t_lot,
        }
        for code in params.codes
    ]


def _broker_account_snapshot_payload(
    adapter: str,
    account_name: str,
    account_id: int | None,
    params: EmaTParams,
) -> dict[str, Any]:
    return {
        "schema": "ema_t_broker_account_snapshot.v1",
        "strategy": "ema_t",
        "adapter": adapter,
        "account_id": account_id,
        "account_name": account_name,
        "created_at": _now_iso(),
        "codes": params.codes,
        "requirements": {
            "base_shares_per_code": params.initial_shares,
            "t_lot": params.t_lot,
            "cash_for_one_low_buy": True,
            "sellable_for_one_high_sell": True,
            "timestamp_timezone": MARKET_TIMEZONE,
        },
    }


def _run_broker_account_command(account_cmd: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            shlex.split(account_cmd),
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=BROKER_ACCOUNT_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception as exc:
        return {
            "success": False,
            "returncode": None,
            "broker_response": {},
            "stderr": "",
            "error": f"Broker account bridge execution failed: {exc}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    try:
        broker_response = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        broker_response = {"raw_stdout": stdout}

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "broker_response": broker_response,
        "stderr": stderr,
        "error": broker_response.get("error") or stderr or (
            None if proc.returncode == 0 else f"Broker account bridge exited with code {proc.returncode}"
        ),
    }


def _optional_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def _optional_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _normalize_broker_positions(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []

    positions: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_code = row.get("code") or row.get("symbol") or row.get("stock_code")
        code = "".join(ch for ch in str(raw_code or "") if ch.isdigit())[:6]
        if len(code) != 6:
            continue
        shares = _optional_int(row.get("shares", row.get("quantity", row.get("current_amount")))) or 0
        sellable = _optional_int(row.get("sellable_shares", row.get("available_shares", row.get("enable_amount"))))
        price = _optional_float(row.get("price", row.get("last_price", row.get("market_price"))))
        positions.append(
            {
                "code": code,
                "name": row.get("name") or row.get("stock_name"),
                "shares": shares,
                "sellable_shares": sellable,
                "price": price,
                "market_value": _optional_float(row.get("market_value")),
                "raw": row,
            }
        )
    return positions


def broker_account_status(adapter: str = "broker") -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    account_cmd_configured = bool(os.getenv(BROKER_ACCOUNT_CMD_ENV))
    if adapter_name not in LIVE_ADAPTERS:
        return {
            "success": False,
            "adapter": adapter_name,
            "ready": False,
            "status": "unsupported_adapter",
            "message": f"Broker account snapshot is only used by live adapters: {', '.join(sorted(LIVE_ADAPTERS))}.",
            "broker_account_cmd_configured": account_cmd_configured,
            "required_env": {"broker_account_cmd": BROKER_ACCOUNT_CMD_ENV},
        }
    if not account_cmd_configured:
        return {
            "success": False,
            "adapter": adapter_name,
            "ready": False,
            "status": "account_cmd_missing",
            "message": f"{BROKER_ACCOUNT_CMD_ENV} is not configured.",
            "broker_account_cmd_configured": False,
            "required_env": {"broker_account_cmd": BROKER_ACCOUNT_CMD_ENV},
        }
    return {
        "success": True,
        "adapter": adapter_name,
        "ready": True,
        "status": "ready",
        "message": "Broker account snapshot bridge is configured.",
        "broker_account_cmd_configured": True,
        "timeout_seconds": BROKER_ACCOUNT_TIMEOUT_SECONDS,
        "required_env": {"broker_account_cmd": BROKER_ACCOUNT_CMD_ENV},
    }


def broker_account_reconcile(
    adapter: str = "broker",
    account_name: str = DEFAULT_ACCOUNT_NAME,
    codes: list[str] | None = None,
) -> dict[str, Any]:
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    account_id, params = _live_account_params(account_name, codes)
    bridge_status = broker_account_status(adapter_name)
    if not bridge_status.get("ready"):
        return {
            "success": False,
            "ready": False,
            "status": bridge_status.get("status"),
            "adapter": adapter_name,
            "account_name": account_name,
            "account_id": account_id,
            "params": {
                "codes": params.codes,
                "initial_shares": params.initial_shares,
                "t_lot": params.t_lot,
            },
            "bridge_status": bridge_status,
            "expected_positions": _broker_account_expected_positions(params),
            "issues": [],
            "warnings": [],
            "message": bridge_status.get("message"),
        }

    account_cmd = os.getenv(BROKER_ACCOUNT_CMD_ENV)
    payload = _broker_account_snapshot_payload(adapter_name, account_name, account_id, params)
    bridge = _run_broker_account_command(account_cmd or "", payload)
    broker_response = bridge["broker_response"]
    response_success = bool(bridge["success"] and broker_response.get("success", True))
    if not response_success:
        return {
            "success": False,
            "ready": False,
            "status": "error",
            "adapter": adapter_name,
            "account_name": account_name,
            "account_id": account_id,
            "params": {
                "codes": params.codes,
                "initial_shares": params.initial_shares,
                "t_lot": params.t_lot,
            },
            "bridge_status": bridge_status,
            "payload": payload,
            "broker_response": broker_response,
            "returncode": bridge["returncode"],
            "expected_positions": _broker_account_expected_positions(params),
            "issues": [{"severity": "block", "name": "account_bridge_error", "message": bridge["error"] or "Broker account bridge failed."}],
            "warnings": [],
            "message": bridge["error"] or broker_response.get("error") or "Broker account bridge failed.",
        }

    cash = _optional_float(broker_response.get("cash", broker_response.get("available_cash")))
    positions = _normalize_broker_positions(broker_response.get("positions", broker_response.get("holdings", [])))
    positions_by_code = {position["code"]: position for position in positions}
    issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    expected_positions: list[dict[str, Any]] = []
    reference_prices: list[float] = []

    def add_issue(severity: str, name: str, message: str, code: str | None = None) -> None:
        issues.append({"severity": severity, "name": name, "code": code, "message": message})

    for expected in _broker_account_expected_positions(params):
        code = expected["code"]
        position = positions_by_code.get(code)
        actual_shares = int(position.get("shares") or 0) if position else 0
        actual_sellable = position.get("sellable_shares") if position else None
        price = position.get("price") if position else None
        if price and price > 0:
            reference_prices.append(float(price))
        expected_positions.append(
            {
                **expected,
                "actual_shares": actual_shares,
                "actual_sellable_shares": actual_sellable,
                "price": price,
                "aligned": bool(
                    position
                    and actual_shares >= params.initial_shares
                    and actual_sellable is not None
                    and int(actual_sellable) >= params.t_lot
                ),
            }
        )
        if not position:
            add_issue("block", "missing_position", f"{code} is missing from the broker account snapshot.", code)
            continue
        if actual_shares < params.initial_shares:
            add_issue(
                "block",
                "base_position_short",
                f"{code} broker shares {actual_shares} are below required base shares {params.initial_shares}.",
                code,
            )
        if actual_sellable is None:
            add_issue("block", "sellable_missing", f"{code} sellable shares are missing from the broker snapshot.", code)
        elif int(actual_sellable) < params.t_lot:
            add_issue(
                "block",
                "sellable_short",
                f"{code} sellable shares {actual_sellable} are below one T lot {params.t_lot}.",
                code,
            )

    required_cash = None
    if cash is None:
        add_issue("block", "cash_missing", "Broker account snapshot must include cash or available_cash.")
    elif reference_prices:
        required_cash = round(max(reference_prices) * params.t_lot * 1.003 + 10, 2)
        if cash < required_cash:
            add_issue(
                "block",
                "cash_short",
                f"Available cash {cash:.2f} is below one low-buy T lot estimate {required_cash:.2f}.",
            )
    else:
        warnings.append({
            "severity": "watch",
            "name": "reference_price_missing",
            "message": "No broker position price is available; low-buy cash capacity could not be estimated.",
        })

    blocking_issues = [issue for issue in issues if issue.get("severity") == "block"]
    status = "ready" if not blocking_issues and not warnings else "watch"
    message = (
        "Broker account holdings and cash are aligned with EMA-T requirements."
        if status == "ready"
        else "Broker account snapshot needs review before live EMA-T trading."
    )
    return {
        "success": True,
        "ready": status == "ready",
        "status": status,
        "adapter": adapter_name,
        "account_name": account_name,
        "account_id": account_id,
        "generated_at": _now_iso(),
        "params": {
            "codes": params.codes,
            "initial_shares": params.initial_shares,
            "t_lot": params.t_lot,
        },
        "bridge_status": bridge_status,
        "payload": payload,
        "broker_response": broker_response,
        "returncode": bridge["returncode"],
        "cash": cash,
        "required_cash_for_one_low_buy": required_cash,
        "positions": positions,
        "expected_positions": expected_positions,
        "issues": issues,
        "warnings": warnings,
        "summary": {
            "expected_codes": len(params.codes),
            "matched_codes": sum(1 for item in expected_positions if item.get("actual_shares", 0) > 0),
            "aligned_codes": sum(1 for item in expected_positions if item.get("aligned")),
            "blocking_issues": len(blocking_issues),
            "warnings": len(warnings),
        },
        "message": message,
    }


def _broker_fill_fields(broker_response: dict[str, Any], *, accepted: bool, success: bool) -> dict[str, Any]:
    raw_status = str(broker_response.get("order_status") or broker_response.get("status") or "").strip().lower()
    filled_shares = _optional_int(broker_response.get("filled_shares"))
    filled = bool(broker_response.get("filled"))

    if raw_status in {"filled", "all_filled", "completed", "done"}:
        filled = True
    if filled_shares is not None and filled_shares > 0 and raw_status in {"filled", "all_filled", "completed", "done"}:
        filled = True

    if not raw_status:
        if filled:
            raw_status = "filled"
        elif accepted:
            raw_status = "accepted"
        elif success:
            raw_status = "success_unaccepted"
        else:
            raw_status = "rejected"

    return {
        "filled": filled,
        "filled_shares": filled_shares if filled_shares is not None else (0 if not filled else None),
        "order_status": raw_status,
    }


def _order_filled_for_cycle(result: dict[str, Any], adapter: str, expected_shares: int) -> bool:
    if not _is_live_adapter(adapter):
        return bool(result.get("success"))
    if not result.get("success"):
        return False

    filled_shares = _optional_int(result.get("filled_shares"))
    broker_response = result.get("broker_response") if isinstance(result.get("broker_response"), dict) else {}
    if filled_shares is None:
        filled_shares = _optional_int(broker_response.get("filled_shares"))
    if filled_shares is not None:
        return filled_shares >= expected_shares

    return bool(result.get("filled") or broker_response.get("filled"))


def _submit_live_broker_order(
    intent: EmaTOrderIntent,
    adapter: str,
    account_id: int | None = None,
    enforce_runtime_guard: bool = True,
) -> dict[str, Any]:
    status = execution_adapter_status(adapter)
    client_order_id = _client_order_id(intent, account_id)
    if not _live_trading_enabled():
        return {
            "success": False,
            "adapter": adapter,
            "accepted": False,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": False,
            "filled_shares": 0,
            "order_status": "blocked",
            "adapter_status": status,
            "error": status["message"],
        }

    broker_cmd = os.getenv(BROKER_ORDER_CMD_ENV)
    if not broker_cmd:
        return {
            "success": False,
            "adapter": adapter,
            "accepted": False,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": False,
            "filled_shares": 0,
            "order_status": "blocked",
            "adapter_status": status,
            "error": status["message"],
        }

    risk_review = _intent_risk_review(intent)
    if not risk_review["passed"]:
        return {
            "success": False,
            "adapter": adapter,
            "accepted": False,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": False,
            "filled_shares": 0,
            "order_status": "risk_blocked",
            "adapter_status": status,
            "intent": intent.__dict__,
            "risk": risk_review,
            "error": "Local risk review blocked live order.",
        }

    runtime_guard = _live_runtime_guard() if enforce_runtime_guard else None
    if runtime_guard and not runtime_guard["allowed"]:
        return {
            "success": False,
            "adapter": adapter,
            "accepted": False,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": False,
            "filled_shares": 0,
            "order_status": "runtime_blocked",
            "adapter_status": status,
            "runtime_guard": runtime_guard,
            "intent": intent.__dict__,
            "risk": risk_review,
            "error": (
                "Runtime guard blocked live order: "
                f"{runtime_guard['level']} - {runtime_guard.get('message') or 'runtime is not ready'}"
            ),
        }

    payload = _intent_payload(intent, adapter, account_id)
    bridge = _run_broker_bridge_command(broker_cmd, payload)
    if bridge["returncode"] is None:
        return {
            "success": False,
            "adapter": adapter,
            "accepted": False,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": False,
            "filled_shares": 0,
            "order_status": "bridge_error",
            "adapter_status": status,
            "runtime_guard": runtime_guard,
            "intent": intent.__dict__,
            "risk": risk_review,
            "error": bridge["error"],
        }

    broker_response = bridge["broker_response"]

    if bridge["returncode"] != 0:
        accepted = bool(broker_response.get("accepted"))
        return {
            "success": False,
            "adapter": adapter,
            "accepted": accepted,
            "broker_order_id": broker_response.get("broker_order_id"),
            "client_order_id": client_order_id,
            **_broker_fill_fields(broker_response, accepted=accepted, success=False),
            "adapter_status": status,
            "runtime_guard": runtime_guard,
            "intent": intent.__dict__,
            "broker_response": broker_response,
            "error": bridge["error"],
        }

    success = bool(broker_response.get("success"))
    accepted = bool(broker_response.get("accepted", broker_response.get("success")))
    return {
        "success": success,
        "adapter": adapter,
        "accepted": accepted,
        "broker_order_id": broker_response.get("broker_order_id"),
        "client_order_id": broker_response.get("client_order_id") or client_order_id,
        **_broker_fill_fields(broker_response, accepted=accepted, success=success),
        "adapter_status": status,
        "runtime_guard": runtime_guard,
        "intent": intent.__dict__,
        "risk": risk_review,
        "broker_response": broker_response,
        "error": broker_response.get("error"),
    }


def _submit_order_with_conn(
    conn: sqlite3.Connection,
    account_id: int,
    intent: EmaTOrderIntent,
    adapter: str = "paper",
) -> dict[str, Any]:
    adapter = (adapter or PAPER_ADAPTER).strip().lower()
    client_order_id = _client_order_id(intent, account_id)
    if adapter in LIVE_ADAPTERS:
        return _submit_live_broker_order(intent, adapter, account_id)
    if adapter != PAPER_ADAPTER:
        return {
            "success": False,
            "error": f"Execution adapter '{adapter}' is not implemented",
            "adapter": adapter,
            "client_order_id": client_order_id,
            "accepted": False,
            "broker_order_id": None,
            "filled": False,
            "filled_shares": 0,
            "order_status": "unsupported_adapter",
        }
    if intent.direction == "buy":
        result = _paper_buy_with_conn(
            conn,
            account_id,
            intent.code,
            intent.price,
            intent.shares,
            intent.trade_date,
            intent.reason,
            intent.trade_time,
        )
        paper_success = bool(result.get("success"))
        return {
            "adapter": PAPER_ADAPTER,
            **result,
            "accepted": paper_success,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": paper_success,
            "filled_shares": intent.shares if paper_success else 0,
            "order_status": "filled" if paper_success else "rejected",
        }
    if intent.direction == "sell":
        result = _paper_sell_with_conn(
            conn,
            account_id,
            intent.code,
            intent.price,
            intent.shares,
            intent.trade_date,
            intent.reason,
            intent.trade_time,
        )
        paper_success = bool(result.get("success"))
        return {
            "adapter": PAPER_ADAPTER,
            **result,
            "accepted": paper_success,
            "broker_order_id": None,
            "client_order_id": client_order_id,
            "filled": paper_success,
            "filled_shares": intent.shares if paper_success else 0,
            "order_status": "filled" if paper_success else "rejected",
        }
    return {
        "success": False,
        "error": f"Unknown order direction '{intent.direction}'",
        "adapter": adapter,
        "client_order_id": client_order_id,
        "accepted": False,
        "broker_order_id": None,
        "filled": False,
        "filled_shares": 0,
        "order_status": "invalid_direction",
    }


def _evaluate_signal(
    state: dict[str, Any],
    bar: dict[str, Any],
    params: EmaTParams,
    limit: dict[str, int],
) -> str | None:
    price = float(bar["close"])
    zone = _zone(price, float(bar["upper"]), float(bar["lower"]))
    phase = state["phase"]
    signal: str | None = None
    t_enabled = state["code"] in set(params.active_t_codes)

    if phase == "wait_rebuy":
        if price <= float(bar["ema"]):
            signal = "rebuy_avg"
    elif phase == "wait_resell":
        if price >= float(bar["ema"]):
            signal = "resell_avg"
    elif not t_enabled:
        state["high_cross_count"] = 0
        state["low_cross_count"] = 0
    else:
        if state.get("last_zone") != "above_upper" and zone == "above_upper":
            state["high_cross_count"] = int(state.get("high_cross_count") or 0) + 1
            state["low_cross_count"] = 0
        elif state.get("last_zone") != "below_lower" and zone == "below_lower":
            state["low_cross_count"] = int(state.get("low_cross_count") or 0) + 1
            state["high_cross_count"] = 0

        if state["high_cross_count"] >= params.required_crosses:
            signal = "sell_high"
        elif state["low_cross_count"] >= params.required_crosses:
            signal = "buy_low"

        if signal in {"sell_high", "buy_low"} and limit["opened_cycles"] >= params.max_daily_t:
            signal = None
        if signal in {"sell_high", "buy_low"}:
            bar_dt = _parse_quote_dt(bar["datetime"]) or datetime.strptime(bar["datetime"][:19], "%Y-%m-%d %H:%M:%S")
            if not _is_opening_signal_allowed(bar_dt, params):
                signal = None

    state["last_zone"] = zone
    state["last_bar_datetime"] = bar["datetime"]
    return signal


def _execute_signal(
    conn: sqlite3.Connection,
    account_id: int,
    state: dict[str, Any],
    bar: dict[str, Any],
    signal: str,
    params: EmaTParams,
    limit: dict[str, int],
) -> dict[str, Any]:
    code = state["code"]
    price = round(float(bar["close"]), 3)
    trade_date = bar["date"]
    trade_time = _trade_time_from_dt(bar["datetime"])
    reason = f"ema_t:{signal}:ema={float(bar['ema']):.3f}:thr={params.threshold_pct:.2f}"
    state_before = dict(state)
    pending_order = _latest_pending_live_order(conn, account_id, code, trade_date, params.execution_adapter)
    if pending_order:
        if signal == "sell_high":
            state["high_cross_count"] = 0
        elif signal == "buy_low":
            state["low_cross_count"] = 0
        return {"code": code, "signal": signal, "price": price, **_pending_order_block_result(pending_order, params.execution_adapter)}

    if signal == "sell_high":
        intent = EmaTOrderIntent(code, signal, "sell", price, params.t_lot, trade_date, trade_time, reason)
        result = _submit_order_with_conn(conn, account_id, intent, params.execution_adapter)
        cycle_id = None
        filled = _order_filled_for_cycle(result, params.execution_adapter, params.t_lot)
        result["cycle_effective"] = filled
        if filled:
            cycle_id = _create_cycle(conn, account_id, code, "high_sell", params.t_lot, price, bar["datetime"], reason)
            state.update(
                {
                    "phase": "wait_rebuy",
                    "opened_side": "high_sell",
                    "opened_cycle_id": cycle_id,
                    "opened_price": price,
                    "opened_datetime": bar["datetime"],
                    "high_cross_count": 0,
                    "low_cross_count": 0,
                }
            )
            limit["opened_cycles"] += 1
            limit["orders"] += 1
        else:
            state["high_cross_count"] = 0
        _record_order_event(conn, account_id, state_before, state, bar, signal, "sell", params.t_lot, result, reason, cycle_id, params.execution_adapter)
        return {"code": code, "signal": signal, "price": price, **result}

    if signal == "buy_low":
        intent = EmaTOrderIntent(code, signal, "buy", price, params.t_lot, trade_date, trade_time, reason)
        result = _submit_order_with_conn(conn, account_id, intent, params.execution_adapter)
        cycle_id = None
        filled = _order_filled_for_cycle(result, params.execution_adapter, params.t_lot)
        result["cycle_effective"] = filled
        if filled:
            cycle_id = _create_cycle(conn, account_id, code, "low_buy", params.t_lot, price, bar["datetime"], reason)
            state.update(
                {
                    "phase": "wait_resell",
                    "opened_side": "low_buy",
                    "opened_cycle_id": cycle_id,
                    "opened_price": price,
                    "opened_datetime": bar["datetime"],
                    "high_cross_count": 0,
                    "low_cross_count": 0,
                }
            )
            limit["opened_cycles"] += 1
            limit["orders"] += 1
        else:
            state["low_cross_count"] = 0
        _record_order_event(conn, account_id, state_before, state, bar, signal, "buy", params.t_lot, result, reason, cycle_id, params.execution_adapter)
        return {"code": code, "signal": signal, "price": price, **result}

    if signal == "rebuy_avg":
        intent = EmaTOrderIntent(code, signal, "buy", price, params.t_lot, trade_date, trade_time, reason)
        result = _submit_order_with_conn(conn, account_id, intent, params.execution_adapter)
        cycle_id = int(state_before["opened_cycle_id"]) if state_before.get("opened_cycle_id") else None
        filled = _order_filled_for_cycle(result, params.execution_adapter, params.t_lot)
        result["cycle_effective"] = filled
        if filled:
            pnl = _close_cycle(conn, int(state["opened_cycle_id"]), price, bar["datetime"], reason)
            state.update(
                {
                    "phase": "neutral",
                    "opened_side": None,
                    "opened_cycle_id": None,
                    "opened_price": None,
                    "opened_datetime": None,
                    "high_cross_count": 0,
                    "low_cross_count": 0,
                }
            )
            limit["completed_cycles"] += 1
            limit["orders"] += 1
            result["cycle_pnl"] = pnl
        _record_order_event(conn, account_id, state_before, state, bar, signal, "buy", params.t_lot, result, reason, cycle_id, params.execution_adapter)
        return {"code": code, "signal": signal, "price": price, **result}

    if signal == "resell_avg":
        intent = EmaTOrderIntent(code, signal, "sell", price, params.t_lot, trade_date, trade_time, reason)
        result = _submit_order_with_conn(conn, account_id, intent, params.execution_adapter)
        cycle_id = int(state_before["opened_cycle_id"]) if state_before.get("opened_cycle_id") else None
        filled = _order_filled_for_cycle(result, params.execution_adapter, params.t_lot)
        result["cycle_effective"] = filled
        if filled:
            pnl = _close_cycle(conn, int(state["opened_cycle_id"]), price, bar["datetime"], reason)
            state.update(
                {
                    "phase": "neutral",
                    "opened_side": None,
                    "opened_cycle_id": None,
                    "opened_price": None,
                    "opened_datetime": None,
                    "high_cross_count": 0,
                    "low_cross_count": 0,
                }
            )
            limit["completed_cycles"] += 1
            limit["orders"] += 1
            result["cycle_pnl"] = pnl
        _record_order_event(conn, account_id, state_before, state, bar, signal, "sell", params.t_lot, result, reason, cycle_id, params.execution_adapter)
        return {"code": code, "signal": signal, "price": price, **result}

    return {"code": code, "signal": signal, "price": price, "success": False, "error": "Unknown signal"}


def _bars_for_codes(
    codes: list[str],
    start_date: str,
    end_date: str,
    params: EmaTParams,
    cache: MinuteCache | None = None,
) -> list[dict[str, Any]]:
    all_bars: list[dict[str, Any]] = []
    for code in codes:
        bars = add_ema_columns(_fetch_minute_bars_cached(code, start_date, end_date, cache), params)
        all_bars.extend(bars)
    return sorted(all_bars, key=lambda row: (row["datetime"], row["code"]))


def _latest_ema_bar(code: str, params: EmaTParams, cache: LatestEmaCache | None = None) -> dict[str, Any] | None:
    # One Tencent mkline page gives roughly three trading days of 1m bars, enough
    # to warm the intraday EMA without polling the full historical range every 5s.
    stock_code = normalize_codes([code])[0]
    now = market_now()
    end_date = now.date().isoformat()
    start_date = (now.date() - timedelta(days=7)).isoformat()
    minute_bucket = now.strftime("%Y-%m-%d %H:%M")
    cache_key = (stock_code, end_date, int(params.ema_span), minute_bucket)
    if cache is not None and cache_key in cache:
        cached = cache[cache_key]
        return cached.copy() if cached else None
    if cache_key in _LATEST_EMA_BAR_CACHE:
        cached = _LATEST_EMA_BAR_CACHE[cache_key]
        if cache is not None:
            cache[cache_key] = cached.copy() if cached else None
        return cached.copy() if cached else None
    bars = add_ema_columns(fetch_minute_bars(stock_code, start_date, end_date, max_pages=1), params)
    latest = bars[-1] if bars else None
    if cache is not None:
        cache[cache_key] = latest.copy() if latest else None
    _LATEST_EMA_BAR_CACHE[cache_key] = latest.copy() if latest else None
    if len(_LATEST_EMA_BAR_CACHE) > 200:
        for key in list(_LATEST_EMA_BAR_CACHE):
            if len(key) >= 4 and key[3] != minute_bucket:
                _LATEST_EMA_BAR_CACHE.pop(key, None)
    return latest


def _quote_to_signal_bar(quote: dict[str, Any], ema_bar: dict[str, Any], params: EmaTParams) -> dict[str, Any]:
    ema = float(ema_bar["ema"])
    return {
        "code": quote["code"],
        "date": quote["date"],
        "time": quote["time"],
        "datetime": quote["datetime"],
        "open": float(ema_bar.get("open") or quote["price"]),
        "close": float(quote["price"]),
        "high": float(ema_bar.get("high") or quote["price"]),
        "low": float(ema_bar.get("low") or quote["price"]),
        "volume": float(ema_bar.get("volume") or 0),
        "ema": ema,
        "upper": ema * (1 + params.threshold_pct / 100),
        "lower": ema * (1 - params.threshold_pct / 100),
        "source": quote.get("source", "realtime"),
    }


def run_account_realtime_scan(
    account_id: int,
    shared_quotes: dict[str, dict[str, Any]] | None = None,
    provider_status_override: dict[str, Any] | None = None,
    ema_bar_cache: LatestEmaCache | None = None,
) -> dict[str, Any]:
    init_ema_t_tables()
    account = pt.get_account(account_id)
    if not account:
        return {"success": False, "error": "Account not found"}

    params = params_from_dict(json.loads(account["strategy_params"] or "{}"))
    provider_status = provider_status_override or quote_provider_status()
    quotes = shared_quotes if shared_quotes is not None else fetch_realtime_quotes(params.codes, provider_status["provider"])
    now = market_now()

    conn = _connect(row_factory=True)
    order_status_reconcile = None
    if _is_live_adapter(params.execution_adapter):
        order_status_reconcile = _reconcile_pending_live_orders_with_conn(
            conn,
            account_id,
            params.execution_adapter,
            codes=params.codes,
        )
    states = _load_states(conn, account_id, params.codes)
    limits: dict[str, dict[str, int]] = {}
    actions: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    quote_checks: list[dict[str, Any]] = []
    skipped = 0

    for code in params.codes:
        quote = quotes.get(code)
        state = states[code]
        check = _quote_freshness_check(code, quote, now, state.get("last_quote_datetime"))
        quote_checks.append(check)
        if not check["fresh"]:
            skipped += 1
            continue

        ema_bar = _latest_ema_bar(code, params, ema_bar_cache)
        if not ema_bar:
            check.update({"status": "no_ema_bar", "fresh": False, "skipped_reason": "missing_latest_ema_bar"})
            skipped += 1
            continue

        bar = _quote_to_signal_bar(quote, ema_bar, params)
        trade_date = bar["date"]
        limit = limits.setdefault(trade_date, _load_limit(conn, account_id, trade_date))
        pending_order = _latest_pending_live_order(conn, account_id, code, trade_date, params.execution_adapter)
        state["last_quote_datetime"] = quote["datetime"]
        state["last_quote_price"] = quote["price"]
        state["last_quote_source"] = quote.get("source", "realtime")
        if pending_order:
            observations.append({
                "code": code,
                "datetime": quote["datetime"],
                "price": round(float(quote["price"]), 3),
                "ema": round(float(bar["ema"]), 3),
                "upper": round(float(bar["upper"]), 3),
                "lower": round(float(bar["lower"]), 3),
                "zone": _zone(float(bar["close"]), float(bar["upper"]), float(bar["lower"])),
                "signal": None,
                "quote_age_seconds": check.get("quote_age_seconds"),
                "skipped_reason": "live_pending_order",
                "pending_order": pending_order,
            })
            _save_state(conn, state)
            continue

        signal = _evaluate_signal(state, bar, params, limit)

        observation = {
            "code": code,
            "datetime": quote["datetime"],
            "price": round(float(quote["price"]), 3),
            "ema": round(float(bar["ema"]), 3),
            "upper": round(float(bar["upper"]), 3),
            "lower": round(float(bar["lower"]), 3),
            "zone": state.get("last_zone"),
            "signal": signal,
            "quote_age_seconds": check.get("quote_age_seconds"),
        }
        observations.append(observation)

        if signal:
            action = _execute_signal(conn, account_id, state, bar, signal, params, limit)
            action.update(observation)
            actions.append(action)
        _save_state(conn, state)

    for trade_date, limit in limits.items():
        _save_limit(conn, account_id, trade_date, limit)
    conn.commit()
    conn.close()

    return {
        "success": True,
        "account_id": account_id,
        "mode": "realtime_5s",
        "quote_source": provider_status["source"],
        "quote_provider": provider_status["provider"],
        "quote_provider_status": provider_status,
        "order_status_reconcile": order_status_reconcile,
        "processed_quotes": len(observations),
        "skipped_quotes": skipped,
        "quote_checks": quote_checks,
        "observations": observations,
        "actions": actions,
        "n_actions": len(actions),
        "n_success": sum(1 for item in actions if item.get("success")),
    }


def run_account_scan(
    account_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
    only_new: bool = True,
) -> dict[str, Any]:
    init_ema_t_tables()
    account = pt.get_account(account_id)
    if not account:
        return {"success": False, "error": "Account not found"}

    params = params_from_dict(json.loads(account["strategy_params"] or "{}"))
    if _is_live_adapter(params.execution_adapter):
        return {
            "success": False,
            "account_id": account_id,
            "execution_adapter": params.execution_adapter,
            "error": "Historical EMA-T scan is disabled for live broker adapters; use realtime 5s scan only.",
        }
    end_date = end_date or market_today().isoformat()
    if start_date is None:
        if only_new:
            start_date = (datetime.strptime(end_date, "%Y-%m-%d").date() - timedelta(days=params.lookback_days)).isoformat()
        else:
            start_date = account.get("start_date") or month_start()

    conn = _connect(row_factory=True)
    states = _load_states(conn, account_id, params.codes)
    bars = _bars_for_codes(params.codes, start_date, end_date, params)
    if only_new:
        bars = [
            bar
            for bar in bars
            if not states[bar["code"]].get("last_bar_datetime")
            or bar["datetime"] > str(states[bar["code"]]["last_bar_datetime"])
        ]

    limits: dict[str, dict[str, int]] = {}
    actions: list[dict[str, Any]] = []
    processed = 0

    for bar in bars:
        processed += 1
        trade_date = bar["date"]
        limit = limits.setdefault(trade_date, _load_limit(conn, account_id, trade_date))
        state = states[bar["code"]]
        signal = _evaluate_signal(state, bar, params, limit)
        if signal:
            action = _execute_signal(conn, account_id, state, bar, signal, params, limit)
            action["datetime"] = bar["datetime"]
            action["ema"] = round(float(bar["ema"]), 3)
            action["upper"] = round(float(bar["upper"]), 3)
            action["lower"] = round(float(bar["lower"]), 3)
            actions.append(action)
        _save_state(conn, state)

    for trade_date, limit in limits.items():
        _save_limit(conn, account_id, trade_date, limit)
    conn.commit()
    conn.close()

    pt.take_snapshot(account_id, end_date)
    return {
        "success": True,
        "account_id": account_id,
        "start_date": start_date,
        "end_date": end_date,
        "processed_bars": processed,
        "actions": actions,
        "n_actions": len(actions),
        "n_success": sum(1 for item in actions if item.get("success")),
    }


def _first_trading_bar(
    code: str,
    start_date: str,
    end_date: str,
    params: EmaTParams,
    cache: MinuteCache | None = None,
) -> dict[str, Any] | None:
    bars = add_ema_columns(_fetch_minute_bars_cached(code, start_date, end_date, cache), params)
    return bars[0] if bars else None


def _estimate_initial_cash(
    codes: list[str],
    start_date: str,
    end_date: str,
    params: EmaTParams,
    cache: MinuteCache | None = None,
) -> tuple[float, list[dict[str, Any]]]:
    seed_bars: list[dict[str, Any]] = []
    base_value = 0.0
    for code in codes:
        bar = _first_trading_bar(code, start_date, end_date, params, cache)
        if not bar:
            continue
        seed_bars.append(bar)
        base_value += float(bar["close"]) * params.initial_shares
    cash_buffer = max(50000.0, base_value * 0.35)
    return math.ceil(base_value + cash_buffer + len(seed_bars) * 10), seed_bars


def _find_ema_account(name: str = DEFAULT_ACCOUNT_NAME) -> int | None:
    for account in pt.get_accounts():
        if account["name"] == name and account["strategy"] == "ema_t":
            return int(account["id"])
    return None


def current_account_status(account_name: str = DEFAULT_ACCOUNT_NAME) -> dict[str, Any]:
    account_id = _find_ema_account(account_name)
    if account_id is None:
        return {"success": False, "error": "EMA T account not found"}
    return account_status(account_id)


def run_current_account_live(account_name: str = DEFAULT_ACCOUNT_NAME) -> dict[str, Any]:
    account_id = _find_ema_account(account_name)
    if account_id is None:
        return {"success": False, "error": "EMA T account not found"}
    return run_account_realtime_scan(account_id)


def _record_scan_run(
    trigger: str,
    account_names: list[str],
    result: dict[str, Any],
    started_at: datetime,
    finished_at: datetime,
) -> int:
    conn = _connect()
    conn.execute(
        """INSERT INTO ema_t_scan_runs (
               trigger, account_names, success, processed_quotes, skipped_quotes,
               n_actions, n_success, started_at, finished_at, duration_ms, error,
               result_json
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            trigger,
            json.dumps(account_names, ensure_ascii=False),
            1 if result.get("success") else 0,
            int(result.get("processed_quotes") or 0),
            int(result.get("skipped_quotes") or 0),
            int(result.get("n_actions") or 0),
            int(result.get("n_success") or 0),
            started_at.isoformat(),
            finished_at.isoformat(),
            int((finished_at - started_at).total_seconds() * 1000),
            result.get("error"),
            json.dumps(result, ensure_ascii=False, default=str),
        ),
    )
    run_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.commit()
    conn.close()
    return run_id


def _flatten_quote_checks(scan_run_id: int | None, results: list[dict[str, Any]], created_at: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in results:
        account_id = item.get("account_id")
        account_name = item.get("account_name")
        for check in item.get("quote_checks") or []:
            rows.append(
                {
                    "scan_run_id": scan_run_id,
                    "account_id": account_id,
                    "account_name": account_name,
                    "code": check.get("code"),
                    "status": check.get("status") or "unknown",
                    "fresh": bool(check.get("fresh")),
                    "quote_datetime": check.get("quote_datetime"),
                    "quote_age_seconds": check.get("quote_age_seconds"),
                    "price": check.get("price"),
                    "market_session": bool(check.get("market_session")),
                    "skipped_reason": check.get("skipped_reason"),
                    "source": check.get("source"),
                    "created_at": created_at.isoformat(),
                }
            )
    return rows


def _quote_audit_summary_from_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    fresh_count = 0
    age_values: list[int] = []
    code_counts: dict[str, dict[str, int]] = {}
    for row in rows:
        status = str(row.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        fresh = bool(row.get("fresh"))
        if fresh:
            fresh_count += 1
        age = row.get("quote_age_seconds")
        if age is not None:
            age_values.append(int(age))
        code = str(row.get("code") or "")
        if code:
            code_entry = code_counts.setdefault(code, {"total": 0, "fresh": 0})
            code_entry["total"] += 1
            if fresh:
                code_entry["fresh"] += 1
    total = len(rows)
    return {
        "total": total,
        "fresh": fresh_count,
        "fresh_rate": round(fresh_count / total * 100, 2) if total else None,
        "status_counts": status_counts,
        "max_age_seconds": max(age_values) if age_values else None,
        "avg_age_seconds": round(sum(age_values) / len(age_values), 2) if age_values else None,
        "code_fresh_rates": {
            code: round(item["fresh"] / item["total"] * 100, 2) if item["total"] else None
            for code, item in code_counts.items()
        },
    }


def _quote_update_cadence_summary_from_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure whether quote timestamps keep advancing at the 5s scan cadence."""
    grouped: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        quote_dt = _parse_market_dt(row.get("quote_datetime") or row.get("datetime"))
        created_at = _parse_market_dt(row.get("created_at")) or quote_dt
        if not code or quote_dt is None or created_at is None:
            continue
        scan_key = row.get("scan_run_id")
        sample_key = str(scan_key) if scan_key is not None else _format_quote_dt(created_at)
        sample = {
            "scan_key": sample_key,
            "created_at": created_at,
            "quote_dt": quote_dt,
            "quote_datetime": _format_quote_dt(quote_dt),
            "fresh": bool(row.get("fresh")),
            "status": str(row.get("status") or "unknown"),
        }
        code_samples = grouped.setdefault(code, {})
        existing = code_samples.get(sample_key)
        if existing is None or (not existing.get("fresh") and sample["fresh"]):
            code_samples[sample_key] = sample

    per_code: dict[str, dict[str, Any]] = {}
    min_update_rate: float | None = None
    all_update_gaps: list[float] = []
    lagging_codes: list[dict[str, Any]] = []
    total_samples = 0
    total_possible_advances = 0
    total_advances = 0

    for code, sample_map in sorted(grouped.items()):
        samples = sorted(sample_map.values(), key=lambda item: (item["created_at"], item["scan_key"]))
        total_samples += len(samples)
        possible_advances = max(0, len(samples) - 1)
        total_possible_advances += possible_advances
        advances = 0
        duplicates = 0
        regressions = 0
        update_gaps: list[float] = []
        last_quote_dt = samples[0]["quote_dt"] if samples else None
        last_update_seen_at = samples[0]["created_at"] if samples else None

        for sample in samples[1:]:
            quote_dt = sample["quote_dt"]
            if last_quote_dt is None or last_update_seen_at is None:
                last_quote_dt = quote_dt
                last_update_seen_at = sample["created_at"]
                continue
            if quote_dt > last_quote_dt:
                advances += 1
                update_gaps.append(round(max(0.0, (sample["created_at"] - last_update_seen_at).total_seconds()), 2))
                last_quote_dt = quote_dt
                last_update_seen_at = sample["created_at"]
            elif quote_dt == last_quote_dt:
                duplicates += 1
            else:
                regressions += 1

        total_advances += advances
        update_rate = round(advances / possible_advances * 100, 2) if possible_advances else None
        if update_rate is not None:
            min_update_rate = update_rate if min_update_rate is None else min(min_update_rate, update_rate)
        all_update_gaps.extend(update_gaps)
        max_gap = max(update_gaps) if update_gaps else None
        code_ok = bool(
            possible_advances
            and update_rate is not None
            and update_rate >= QUOTE_UPDATE_MIN_ADVANCE_RATE
            and (max_gap is None or max_gap <= QUOTE_UPDATE_MAX_GAP_SECONDS)
            and regressions == 0
        )
        code_summary = {
            "samples": len(samples),
            "possible_advances": possible_advances,
            "advances": advances,
            "duplicates": duplicates,
            "regressions": regressions,
            "update_rate": update_rate,
            "max_update_gap_seconds": max_gap,
            "p95_update_gap_seconds": _percentile(update_gaps, 95),
            "latest_quote_datetime": samples[-1]["quote_datetime"] if samples else None,
            "ok": code_ok,
        }
        per_code[code] = code_summary
        if not code_ok:
            lagging_codes.append({"code": code, **code_summary})

    max_update_gap = max(all_update_gaps) if all_update_gaps else None
    overall_update_rate = (
        round(total_advances / total_possible_advances * 100, 2)
        if total_possible_advances
        else None
    )
    sample_codes = len(per_code)
    ok_codes = sum(1 for item in per_code.values() if item.get("ok"))
    ok = bool(sample_codes and ok_codes == sample_codes)
    return {
        "ok": ok,
        "sample_codes": sample_codes,
        "ok_codes": ok_codes,
        "total_samples": total_samples,
        "overall_update_rate": overall_update_rate,
        "min_code_update_rate": min_update_rate,
        "max_update_gap_seconds": max_update_gap,
        "p95_update_gap_seconds": _percentile(all_update_gaps, 95),
        "lagging_codes": lagging_codes,
        "per_code": per_code,
        "thresholds": {
            "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "max_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
            "min_update_rate": QUOTE_UPDATE_MIN_ADVANCE_RATE,
        },
    }


def _record_quote_audit(scan_run_id: int, results: list[dict[str, Any]], created_at: datetime) -> dict[str, Any]:
    rows = _flatten_quote_checks(scan_run_id, results, created_at)
    if not rows:
        return _quote_audit_summary_from_rows([])
    conn = _connect()
    conn.executemany(
        """INSERT INTO ema_t_quote_audit (
               scan_run_id, account_id, account_name, code, status, fresh,
               quote_datetime, quote_age_seconds, price, market_session,
               skipped_reason, source, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                row["scan_run_id"],
                row["account_id"],
                row["account_name"],
                row["code"],
                row["status"],
                1 if row["fresh"] else 0,
                row["quote_datetime"],
                row["quote_age_seconds"],
                row["price"],
                1 if row["market_session"] else 0,
                row["skipped_reason"],
                row["source"],
                row["created_at"],
            )
            for row in rows
        ],
    )
    conn.commit()
    conn.close()
    return _quote_audit_summary_from_rows(rows)


def quote_audit_status(limit: int = 200) -> dict[str, Any]:
    init_ema_t_tables()
    row_limit = max(1, min(limit, 2000))
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, scan_run_id, account_id, account_name, code, status,
                      fresh, quote_datetime, quote_age_seconds, price,
                      market_session, skipped_reason, source, created_at
               FROM ema_t_quote_audit
               ORDER BY id DESC
               LIMIT ?""",
            (row_limit,),
        )
    ]
    conn.close()
    for row in rows:
        row["fresh"] = bool(row["fresh"])
        row["market_session"] = bool(row["market_session"])
    return {
        "success": True,
        "summary": _quote_audit_summary_from_rows(rows),
        "update_cadence": _quote_update_cadence_summary_from_rows(rows),
        "checks": rows,
    }


def run_managed_accounts_live(account_names: list[str] | None = None, trigger: str = "manual") -> dict[str, Any]:
    init_ema_t_tables()
    started_at = market_now()
    names = account_names or MANAGED_ACCOUNT_NAMES
    account_refs: list[tuple[str, int | None, EmaTParams | None]] = []
    shared_codes: list[str] = []
    for name in names:
        account_id = _find_ema_account(name)
        params = None
        if account_id is not None:
            account = pt.get_account(account_id)
            params = params_from_dict(json.loads(account["strategy_params"] or "{}")) if account else None
            if params:
                shared_codes.extend(params.codes)
        account_refs.append((name, account_id, params))

    provider_status = quote_provider_status()
    shared_quotes = (
        fetch_realtime_quotes(normalize_codes(shared_codes), provider_status["provider"])
        if shared_codes and provider_status.get("ready")
        else {}
    )
    ema_bar_cache: LatestEmaCache = {}
    results: list[dict[str, Any]] = []
    for name, account_id, _params in account_refs:
        if account_id is None:
            results.append({"success": False, "account_name": name, "error": "EMA T account not found"})
            continue
        try:
            result = run_account_realtime_scan(
                account_id,
                shared_quotes=shared_quotes,
                provider_status_override=provider_status,
                ema_bar_cache=ema_bar_cache,
            )
            result["account_name"] = name
        except Exception as exc:
            result = {"success": False, "account_id": account_id, "account_name": name, "error": str(exc)}
        results.append(result)
    aggregate = {
        "success": any(item.get("success") for item in results),
        "accounts": results,
        "n_accounts": len(results),
        "processed_quotes": sum(int(item.get("processed_quotes") or 0) for item in results),
        "skipped_quotes": sum(int(item.get("skipped_quotes") or 0) for item in results),
        "n_actions": sum(int(item.get("n_actions") or 0) for item in results),
        "n_success": sum(int(item.get("n_success") or 0) for item in results),
        "trigger": trigger,
        "started_at": started_at.isoformat(),
        "shared_quote_fetch": {
            "provider": provider_status.get("provider"),
            "source": provider_status.get("source"),
            "codes": normalize_codes(shared_codes) if shared_codes else [],
            "quotes": len(shared_quotes),
            "ema_cache_entries": len(ema_bar_cache),
        },
    }
    errors = [str(item.get("error")) for item in results if item.get("error")]
    if errors:
        aggregate["error"] = "; ".join(errors[:3])
    finished_at = market_now()
    aggregate["finished_at"] = finished_at.isoformat()
    aggregate["duration_ms"] = int((finished_at - started_at).total_seconds() * 1000)
    aggregate["scan_run_id"] = _record_scan_run(trigger, names, aggregate, started_at, finished_at)
    aggregate["quote_audit_summary"] = _record_quote_audit(aggregate["scan_run_id"], results, finished_at)
    return aggregate


def scan_runtime_status(limit: int = 20) -> dict[str, Any]:
    init_ema_t_tables()
    now = market_now()
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, trigger, account_names, success, processed_quotes,
                      skipped_quotes, n_actions, n_success, started_at,
                      finished_at, duration_ms, error
               FROM ema_t_scan_runs
               ORDER BY id DESC
               LIMIT ?""",
            (max(1, min(limit, 100)),),
        )
    ]
    conn.close()
    for row in rows:
        try:
            row["account_names"] = json.loads(row["account_names"])
        except (TypeError, json.JSONDecodeError):
            row["account_names"] = []
        row["success"] = bool(row["success"])
    last_run = rows[0] if rows else None
    return {
        "success": True,
        "last_run": last_run,
        "runs": rows,
        "health": _scan_health(last_run, now),
    }


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100) * len(ordered)) - 1))
    return round(ordered[rank], 2)


def _scan_interval_summary(scan_rows: list[dict[str, Any]]) -> dict[str, Any]:
    dated_rows: list[tuple[datetime, dict[str, Any]]] = []
    for row in scan_rows:
        started_at = _parse_market_dt(row.get("started_at"))
        if started_at is not None:
            dated_rows.append((started_at, row))
    dated_rows.sort(key=lambda item: item[0])

    intervals: list[float] = []
    for (prev_dt, _), (next_dt, _) in zip(dated_rows, dated_rows[1:]):
        intervals.append(round(max(0.0, (next_dt - prev_dt).total_seconds()), 2))

    duration_values = [
        float(row.get("duration_ms") or 0)
        for _, row in dated_rows
        if row.get("duration_ms") is not None
    ]
    return {
        "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
        "stale_after_seconds": SCAN_STALE_AFTER_SECONDS,
        "sample_runs": len(dated_rows),
        "interval_count": len(intervals),
        "avg_interval_seconds": round(sum(intervals) / len(intervals), 2) if intervals else None,
        "max_interval_seconds": max(intervals) if intervals else None,
        "p95_interval_seconds": _percentile(intervals, 95),
        "latest_intervals_seconds": list(reversed(intervals[-10:])),
        "avg_duration_ms": round(sum(duration_values) / len(duration_values), 2) if duration_values else None,
        "max_duration_ms": max(duration_values) if duration_values else None,
    }


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    try:
        return json.loads(raw) if raw else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback


def _scan_runs_for_report(trade_date: str, limit: int) -> list[dict[str, Any]]:
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, trigger, account_names, success, processed_quotes,
                      skipped_quotes, n_actions, n_success, started_at,
                      finished_at, duration_ms, error, result_json
               FROM ema_t_scan_runs
               WHERE substr(started_at, 1, 10) = ?
               ORDER BY id DESC
               LIMIT ?""",
            (trade_date, max(1, min(limit, 1000))),
        )
    ]
    conn.close()
    for row in rows:
        row["success"] = bool(row["success"])
        row["account_names"] = _safe_json_loads(row.get("account_names"), [])
        row["result"] = _safe_json_loads(row.pop("result_json", None), {})
    return rows


def _quote_audit_for_report(trade_date: str, limit: int) -> list[dict[str, Any]]:
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, scan_run_id, account_id, account_name, code, status,
                      fresh, quote_datetime, quote_age_seconds, price,
                      market_session, skipped_reason, source, created_at
               FROM ema_t_quote_audit
               WHERE substr(created_at, 1, 10) = ?
               ORDER BY id DESC
               LIMIT ?""",
            (trade_date, max(1, min(limit, 5000))),
        )
    ]
    conn.close()
    for row in rows:
        row["fresh"] = bool(row["fresh"])
        row["market_session"] = bool(row["market_session"])
    return rows


def shadow_report(
    trade_date: str | None = None,
    account_names: list[str] | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """Aggregate shadow/paper live-scan evidence for pre-live review."""
    init_ema_t_tables()
    report_date = trade_date or market_today().isoformat()
    scan_rows = _scan_runs_for_report(report_date, limit)
    quote_rows = _quote_audit_for_report(report_date, limit * max(1, len(account_names or MANAGED_ACCOUNT_NAMES)) * 6)
    quote_summary = _quote_audit_summary_from_rows(quote_rows)
    quote_update_summary = _quote_update_cadence_summary_from_rows(quote_rows)

    action_items: list[dict[str, Any]] = []
    observation_items: list[dict[str, Any]] = []
    for run in scan_rows:
        result = run.get("result") or {}
        for account_result in result.get("accounts") or []:
            account_name = account_result.get("account_name")
            for action in account_result.get("actions") or []:
                action_items.append({"scan_run_id": run["id"], "account_name": account_name, **action})
            for observation in account_result.get("observations") or []:
                observation_items.append({"scan_run_id": run["id"], "account_name": account_name, **observation})

    skipped_reason_counts: dict[str, int] = {}
    for row in quote_rows:
        if row.get("fresh"):
            continue
        reason = str(row.get("skipped_reason") or row.get("status") or "unknown")
        skipped_reason_counts[reason] = skipped_reason_counts.get(reason, 0) + 1

    account_report: list[dict[str, Any]] = []
    for name in account_names or MANAGED_ACCOUNT_NAMES:
        account_id = _find_ema_account(name)
        if account_id is None:
            account_report.append({"account_name": name, "success": False, "error": "EMA T account not found"})
            continue
        status = account_status(account_id)
        params = status.get("params") or {}
        today_limit = status.get("today_limit") or {}
        cycle_summary = status.get("cycle_summary") or {}
        open_states = [
            state for state in status.get("states", [])
            if state.get("phase") in {"wait_rebuy", "wait_resell"}
        ]
        account_report.append(
            {
                "account_name": name,
                "success": bool(status.get("success")),
                "account_id": account_id,
                "params": {
                    "threshold_pct": params.get("threshold_pct"),
                    "required_crosses": params.get("required_crosses"),
                    "entry_wait_minutes": params.get("entry_wait_minutes"),
                    "max_daily_t": params.get("max_daily_t"),
                },
                "today_opened": int(today_limit.get("opened_cycles") or 0),
                "today_completed": int(today_limit.get("completed_cycles") or 0),
                "open_cycles": len(open_states),
                "net_win_rate": cycle_summary.get("net_win_rate"),
                "net_pnl": cycle_summary.get("net_pnl"),
            }
        )

    total_scans = len(scan_rows)
    successful_scans = sum(1 for row in scan_rows if row.get("success"))
    total_actions = sum(int(row.get("n_actions") or 0) for row in scan_rows)
    total_successful_actions = sum(int(row.get("n_success") or 0) for row in scan_rows)
    total_processed = sum(int(row.get("processed_quotes") or 0) for row in scan_rows)
    total_skipped = sum(int(row.get("skipped_quotes") or 0) for row in scan_rows)
    advice = runtime_advice(account_names)
    admission = live_admission_status(adapter="broker", account_names=account_names, quote_audit_limit=240)

    readiness = "ready"
    reasons: list[str] = []
    market_session = _is_market_session_now()
    if not total_scans:
        readiness = "no_data"
        reasons.append(f"No EMA-T 5s scan runs recorded for {report_date}.")
    if not market_session and readiness == "ready":
        readiness = "hold"
        reasons.append("Outside A-share trading session; shadow evidence is informational until the market opens.")
    if market_session and quote_summary.get("total") and (quote_summary.get("fresh_rate") or 0) < LIVE_MIN_QUOTE_FRESH_RATE:
        readiness = "watch" if readiness == "ready" else readiness
        reasons.append(f"Quote fresh rate is {quote_summary.get('fresh_rate')}%, below {LIVE_MIN_QUOTE_FRESH_RATE}%.")
    if market_session and quote_summary.get("total") and not quote_update_summary.get("sample_codes"):
        readiness = "watch" if readiness == "ready" else readiness
        reasons.append("Quote timestamp advance cadence could not be measured from shadow scan evidence.")
    if market_session and quote_update_summary.get("sample_codes") and not quote_update_summary.get("ok"):
        readiness = "watch" if readiness == "ready" else readiness
        lagging_codes = [
            str(item.get("code"))
            for item in quote_update_summary.get("lagging_codes", [])[:5]
            if item.get("code")
        ]
        gap = quote_update_summary.get("max_update_gap_seconds")
        rate = quote_update_summary.get("overall_update_rate")
        detail = f" max gap {gap}s" if gap is not None else ""
        rate_detail = f", advance rate {rate}%" if rate is not None else ""
        codes_detail = f"; lagging {', '.join(lagging_codes)}" if lagging_codes else ""
        reasons.append(f"Quote timestamps are not advancing at 5s-class cadence{detail}{rate_detail}{codes_detail}.")
    if any(not row.get("success") for row in scan_rows[:5]):
        readiness = "watch" if readiness == "ready" else readiness
        reasons.append("One or more recent scan runs failed.")
    if not reasons:
        reasons.append("Shadow scan evidence is healthy for the selected date.")

    return {
        "success": True,
        "trade_date": report_date,
        "generated_at": _now_iso(),
        "market_session": market_session,
        "readiness": readiness,
        "reasons": reasons,
        "summary": {
            "scan_runs": total_scans,
            "successful_scans": successful_scans,
            "scan_success_rate": round(successful_scans / total_scans * 100, 2) if total_scans else None,
            "processed_quotes": total_processed,
            "skipped_quotes": total_skipped,
            "actions": total_actions,
            "successful_actions": total_successful_actions,
            "quote_fresh_rate": quote_summary.get("fresh_rate"),
            "quote_max_age_seconds": quote_summary.get("max_age_seconds"),
            "quote_update_rate": quote_update_summary.get("overall_update_rate"),
            "quote_max_update_gap_seconds": quote_update_summary.get("max_update_gap_seconds"),
        },
        "quote_summary": quote_summary,
        "quote_update_summary": quote_update_summary,
        "skipped_reason_counts": dict(sorted(skipped_reason_counts.items(), key=lambda item: item[1], reverse=True)),
        "recent_actions": action_items[:20],
        "recent_observations": observation_items[:20],
        "scan_runs": scan_rows[:20],
        "accounts": account_report,
        "runtime_advice": {
            "level": advice.get("level"),
            "action": advice.get("action"),
            "message": advice.get("message"),
        },
        "live_admission": {
            "status": admission.get("status"),
            "action": admission.get("action"),
            "allowed": admission.get("allowed"),
            "message": (admission.get("reasons") or [None])[0],
        },
    }


def realtime_diagnostics(
    trade_date: str | None = None,
    account_names: list[str] | None = None,
    limit: int = 120,
) -> dict[str, Any]:
    """Read-only evidence pack for 5s EMA-T scan cadence, quote SLA, and signals."""
    init_ema_t_tables()
    report_date = trade_date or market_today().isoformat()
    row_limit = max(5, min(limit, 1000))
    scan_rows = _scan_runs_for_report(report_date, row_limit)
    quote_rows = _quote_audit_for_report(
        report_date,
        row_limit * max(1, len(account_names or MANAGED_ACCOUNT_NAMES)) * max(1, len(DEFAULT_CODES)),
    )
    scan_status = scan_runtime_status(min(row_limit, 100))
    quote_summary = _quote_audit_summary_from_rows(quote_rows)
    quote_update_summary = _quote_update_cadence_summary_from_rows(quote_rows)
    interval_summary = _scan_interval_summary(scan_rows)
    runtime = runtime_advice(account_names)
    admission = live_admission_status(adapter="broker", account_names=account_names, quote_audit_limit=240)

    recent_actions: list[dict[str, Any]] = []
    recent_observations: list[dict[str, Any]] = []
    for row in scan_rows:
        result = row.get("result") or {}
        for account in result.get("accounts") or []:
            account_name = account.get("account_name")
            for action_item in account.get("actions") or []:
                recent_actions.append({**action_item, "account_name": account_name, "scan_run_id": row.get("id")})
            for observation in account.get("observations") or []:
                recent_observations.append({**observation, "account_name": account_name, "scan_run_id": row.get("id")})

    skipped_reason_counts: dict[str, int] = {}
    for row in quote_rows:
        reason = str(row.get("skipped_reason") or row.get("status") or "unknown")
        skipped_reason_counts[reason] = skipped_reason_counts.get(reason, 0) + 1

    total_scans = len(scan_rows)
    successful_scans = sum(1 for row in scan_rows if row.get("success"))
    total_processed = sum(int(row.get("processed_quotes") or 0) for row in scan_rows)
    total_skipped = sum(int(row.get("skipped_quotes") or 0) for row in scan_rows)
    total_actions = sum(int(row.get("n_actions") or 0) for row in scan_rows)
    total_successful_actions = sum(int(row.get("n_success") or 0) for row in scan_rows)
    market_session = _is_market_session_now()
    max_interval = interval_summary.get("max_interval_seconds")
    scan_interval_ok = (
        True
        if not market_session
        else bool(scan_status.get("health", {}).get("ok"))
        and (max_interval is None or float(max_interval) <= SCAN_STALE_AFTER_SECONDS)
    )
    quote_sla_ok = (
        True
        if not market_session
        else bool(quote_summary.get("total"))
        and (quote_summary.get("fresh_rate") or 0) >= LIVE_MIN_QUOTE_FRESH_RATE
        and (
            quote_summary.get("max_age_seconds") is None
            or int(quote_summary.get("max_age_seconds") or 0) <= FRESH_QUOTE_MAX_AGE_SECONDS
        )
    )
    quote_update_ok = True if not market_session else bool(quote_update_summary.get("ok"))

    if not market_session:
        status = "off_session"
        message = "Outside A-share trading session; diagnostics are based on latest recorded scans."
    elif not total_scans:
        status = "no_scan"
        message = "No EMA-T 5s scan runs recorded for the selected date."
    elif scan_interval_ok and quote_sla_ok and quote_update_ok:
        status = "ready"
        message = "5s scan cadence, quote freshness, and quote timestamp updates are healthy."
    elif not scan_interval_ok:
        status = "scan_gap"
        message = "5s scan cadence is not healthy enough for live trading."
    elif not quote_sla_ok:
        status = "quote_sla_gap"
        message = "Quote freshness SLA is not healthy enough for live trading."
    else:
        status = "quote_update_gap"
        message = "Quote timestamps are not advancing fast enough for 5s live decisions."

    return {
        "success": True,
        "trade_date": report_date,
        "generated_at": _now_iso(),
        "market_session": market_session,
        "status": status,
        "ready": status == "ready",
        "message": message,
        "summary": {
            "scan_runs": total_scans,
            "successful_scans": successful_scans,
            "scan_success_rate": round(successful_scans / total_scans * 100, 2) if total_scans else None,
            "processed_quotes": total_processed,
            "skipped_quotes": total_skipped,
            "actions": total_actions,
            "successful_actions": total_successful_actions,
            "quote_fresh_rate": quote_summary.get("fresh_rate"),
            "quote_max_age_seconds": quote_summary.get("max_age_seconds"),
            "scan_interval_ok": scan_interval_ok,
            "quote_sla_ok": quote_sla_ok,
            "quote_update_ok": quote_update_ok,
            "quote_update_rate": quote_update_summary.get("overall_update_rate"),
            "quote_max_update_gap_seconds": quote_update_summary.get("max_update_gap_seconds"),
        },
        "scan_interval_summary": interval_summary,
        "scan_health": scan_status.get("health"),
        "quote_summary": quote_summary,
        "quote_update_summary": quote_update_summary,
        "skipped_reason_counts": dict(sorted(skipped_reason_counts.items(), key=lambda item: item[1], reverse=True)),
        "recent_actions": recent_actions[:20],
        "recent_observations": recent_observations[:20],
        "runtime_advice": {
            "level": runtime.get("level"),
            "action": runtime.get("action"),
            "message": runtime.get("message"),
        },
        "live_admission": {
            "status": admission.get("status"),
            "action": admission.get("action"),
            "allowed": admission.get("allowed"),
            "message": (admission.get("reasons") or [None])[0],
        },
    }


def rolling_session_acceptance(
    window_minutes: int = 5,
    account_names: list[str] | None = None,
    trade_date: str | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    """Rolling in-session acceptance for proving the 5s paper run is alive."""
    init_ema_t_tables()
    names = account_names or MANAGED_ACCOUNT_NAMES
    now = market_now()
    report_date = trade_date or now.date().isoformat()
    market_session = _is_market_session_now(now)
    minutes = max(1, min(int(window_minutes or 5), 60))

    session_start_dt = None
    for start, end in TRADING_SESSION_WINDOWS:
        if start <= now.time() <= end:
            session_start_dt = datetime.combine(now.date(), start, tzinfo=MARKET_TZ)
            break
    window_start = now - timedelta(minutes=minutes)
    effective_start = max(window_start, session_start_dt) if session_start_dt else window_start

    scan_rows = _scan_runs_for_report(report_date, limit)
    recent_scans: list[dict[str, Any]] = []
    for row in scan_rows:
        started_at = _parse_market_dt(row.get("started_at"))
        if started_at is not None and effective_start <= started_at <= now:
            recent_scans.append(row)

    quote_rows = _quote_audit_for_report(
        report_date,
        max(1, min(limit, 1000)) * max(1, len(names)) * max(1, len(DEFAULT_CODES)),
    )
    recent_quotes: list[dict[str, Any]] = []
    for row in quote_rows:
        created_at = _parse_market_dt(row.get("created_at"))
        if created_at is not None and effective_start <= created_at <= now:
            recent_quotes.append(row)

    interval_summary = _scan_interval_summary(recent_scans)
    quote_summary = _quote_audit_summary_from_rows(recent_quotes)
    quote_update_summary = _quote_update_cadence_summary_from_rows(recent_quotes)
    observation_seconds = max(0.0, (now - effective_start).total_seconds())
    expected_runs = int(observation_seconds // REALTIME_SCAN_INTERVAL_SECONDS) if market_session else 0
    min_required_runs = max(1, int(math.floor(expected_runs * 0.8))) if expected_runs else 0
    successful_scans = sum(1 for row in recent_scans if row.get("success"))
    scan_success_rate = round(successful_scans / len(recent_scans) * 100, 2) if recent_scans else None
    p95_interval = interval_summary.get("p95_interval_seconds")
    max_interval = interval_summary.get("max_interval_seconds")
    scan_count_ok = len(recent_scans) >= min_required_runs if market_session else True
    scan_success_ok = (scan_success_rate or 0.0) >= 95.0 if market_session and recent_scans else not market_session
    scan_gap_ok = (
        True
        if not market_session or len(recent_scans) < 2
        else (p95_interval is None or float(p95_interval) <= 8.0)
        and (max_interval is None or float(max_interval) <= SCAN_STALE_AFTER_SECONDS)
    )
    quote_sla_ok = (
        True
        if not market_session
        else bool(quote_summary.get("total"))
        and (quote_summary.get("fresh_rate") or 0.0) >= LIVE_MIN_QUOTE_FRESH_RATE
        and (
            quote_summary.get("max_age_seconds") is None
            or int(quote_summary.get("max_age_seconds") or 0) <= FRESH_QUOTE_MAX_AGE_SECONDS
        )
    )
    quote_update_ok = True if not market_session else bool(quote_update_summary.get("ok"))

    action_items: list[dict[str, Any]] = []
    observation_items: list[dict[str, Any]] = []
    for row in recent_scans:
        result = row.get("result") or {}
        for account in result.get("accounts") or []:
            account_name = account.get("account_name")
            for action in account.get("actions") or []:
                action_items.append({"scan_run_id": row.get("id"), "account_name": account_name, **action})
            for observation in account.get("observations") or []:
                observation_items.append({"scan_run_id": row.get("id"), "account_name": account_name, **observation})

    checks = [
        {
            "key": "scan_count",
            "status": "pass" if scan_count_ok else "fail",
            "message": f"{len(recent_scans)}/{min_required_runs} recent scans observed in the rolling window.",
        },
        {
            "key": "scan_success",
            "status": "pass" if scan_success_ok else "fail",
            "message": f"Recent scan success rate is {scan_success_rate if scan_success_rate is not None else '-'}%.",
        },
        {
            "key": "scan_interval",
            "status": "pass" if scan_gap_ok else "fail",
            "message": f"Recent p95 interval is {p95_interval if p95_interval is not None else '-'}s.",
        },
        {
            "key": "quote_sla",
            "status": "pass" if quote_sla_ok else "fail",
            "message": f"Recent quote fresh rate is {quote_summary.get('fresh_rate') if quote_summary.get('fresh_rate') is not None else '-'}%.",
        },
        {
            "key": "quote_update_cadence",
            "status": "pass" if quote_update_ok else "fail",
            "message": (
                "Recent quote timestamps are advancing within the 5s SLA."
                if quote_update_ok
                else f"Recent quote max update gap is {quote_update_summary.get('max_update_gap_seconds') if quote_update_summary.get('max_update_gap_seconds') is not None else '-'}s."
            ),
        },
    ]

    if not market_session:
        status = "hold"
        message = "Outside A-share trading session; rolling acceptance will activate at market open."
        for check in checks:
            check["status"] = "hold"
    elif observation_seconds < 30:
        status = "warmup"
        message = "Market session just started; waiting for enough 5s scans."
    elif not scan_count_ok or not scan_success_ok or not scan_gap_ok:
        status = "scan_gap"
        message = "Recent 5s scan evidence is not healthy enough."
    elif not quote_sla_ok:
        status = "quote_gap"
        message = "Recent quote freshness is not healthy enough."
    elif not quote_update_ok:
        status = "quote_update_gap"
        message = "Recent quote timestamps are not advancing fast enough."
    else:
        status = "ready"
        message = "Recent 5s paper run and quote-update evidence are healthy."

    return {
        "success": True,
        "trade_date": report_date,
        "generated_at": _now_iso(),
        "window_minutes": minutes,
        "window_start": effective_start.isoformat(),
        "window_end": now.isoformat(),
        "market_session": market_session,
        "status": status,
        "ready": status == "ready",
        "message": message,
        "thresholds": {
            "target_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
            "min_scan_coverage_pct": 80,
            "min_scan_success_rate": 95.0,
            "max_p95_interval_seconds": 8.0,
            "max_scan_gap_seconds": SCAN_STALE_AFTER_SECONDS,
            "min_quote_fresh_rate": LIVE_MIN_QUOTE_FRESH_RATE,
            "max_quote_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "max_quote_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
            "min_quote_update_rate": QUOTE_UPDATE_MIN_ADVANCE_RATE,
        },
        "summary": {
            "observation_seconds": round(observation_seconds, 2),
            "expected_runs": expected_runs,
            "min_required_runs": min_required_runs,
            "scan_runs": len(recent_scans),
            "successful_scans": successful_scans,
            "scan_success_rate": scan_success_rate,
            "actions": sum(int(row.get("n_actions") or 0) for row in recent_scans),
            "successful_actions": sum(int(row.get("n_success") or 0) for row in recent_scans),
            "processed_quotes": sum(int(row.get("processed_quotes") or 0) for row in recent_scans),
            "skipped_quotes": sum(int(row.get("skipped_quotes") or 0) for row in recent_scans),
        },
        "checks": checks,
        "scan_interval_summary": interval_summary,
        "quote_summary": quote_summary,
        "quote_update_summary": quote_update_summary,
        "recent_scan_runs": recent_scans[:20],
        "recent_actions": action_items[:20],
        "recent_observations": observation_items[:20],
    }


def record_session_acceptance_snapshot(
    trigger: str = "manual",
    window_minutes: int = 5,
    account_names: list[str] | None = None,
) -> dict[str, Any]:
    """Persist one rolling acceptance snapshot for post-open evidence."""
    result = rolling_session_acceptance(window_minutes=window_minutes, account_names=account_names)
    summary = result.get("summary") or {}
    interval_summary = result.get("scan_interval_summary") or {}
    quote_summary = result.get("quote_summary") or {}
    conn = _connect()
    conn.execute(
        """INSERT INTO ema_t_acceptance_snapshots (
               trigger, trade_date, window_minutes, status, ready, market_session,
               scan_runs, min_required_runs, scan_success_rate, quote_fresh_rate,
               p95_interval_seconds, actions, successful_actions, generated_at,
               result_json
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            trigger,
            result.get("trade_date"),
            int(result.get("window_minutes") or window_minutes),
            result.get("status"),
            1 if result.get("ready") else 0,
            1 if result.get("market_session") else 0,
            int(summary.get("scan_runs") or 0),
            int(summary.get("min_required_runs") or 0),
            summary.get("scan_success_rate"),
            quote_summary.get("fresh_rate"),
            interval_summary.get("p95_interval_seconds"),
            int(summary.get("actions") or 0),
            int(summary.get("successful_actions") or 0),
            result.get("generated_at") or _now_iso(),
            json.dumps(result, ensure_ascii=False, default=str),
        ),
    )
    snapshot_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.commit()
    conn.close()
    return {
        "success": True,
        "snapshot_id": snapshot_id,
        "trigger": trigger,
        "acceptance": result,
    }


def session_acceptance_snapshots(
    trade_date: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Read persisted rolling acceptance snapshots."""
    init_ema_t_tables()
    report_date = trade_date or market_today().isoformat()
    row_limit = max(1, min(int(limit or 50), 500))
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, trigger, trade_date, window_minutes, status, ready,
                      market_session, scan_runs, min_required_runs,
                      scan_success_rate, quote_fresh_rate, p95_interval_seconds,
                      actions, successful_actions, generated_at, result_json
               FROM ema_t_acceptance_snapshots
               WHERE trade_date = ?
               ORDER BY id DESC
               LIMIT ?""",
            (report_date, row_limit),
        )
    ]
    conn.close()
    for row in rows:
        row["ready"] = bool(row["ready"])
        row["market_session"] = bool(row["market_session"])
        row["result"] = _safe_json_loads(row.pop("result_json", None), {})
    latest = rows[0] if rows else None
    ready_count = sum(1 for row in rows if row.get("ready"))
    fail_count = sum(1 for row in rows if row.get("status") in {"scan_gap", "quote_gap", "quote_update_gap", "fail"})
    hold_count = sum(1 for row in rows if row.get("status") in {"hold", "warmup"})
    return {
        "success": True,
        "trade_date": report_date,
        "latest": latest,
        "snapshots": rows,
        "summary": {
            "total": len(rows),
            "ready": ready_count,
            "hold": hold_count,
            "fail": fail_count,
        },
    }


def realtime_paper_audit(
    trade_date: str | None = None,
    account_names: list[str] | None = None,
    scheduler_status: dict[str, Any] | None = None,
    limit: int = 160,
) -> dict[str, Any]:
    """Goal-oriented read-only audit for the EMA20 paper live run."""
    init_ema_t_tables()
    names = account_names or MANAGED_ACCOUNT_NAMES
    report_date = trade_date or market_today().isoformat()
    watchlist = discover_tradingview_a_share_watchlist()
    watchlist_codes = normalize_codes(watchlist.get("codes") or DEFAULT_CODES)
    managed = managed_accounts_status(names, compact=True)
    diagnostics = realtime_diagnostics(trade_date=report_date, account_names=names, limit=limit)
    session_gate_for_audit = (
        rolling_session_acceptance(window_minutes=5, account_names=names, trade_date=report_date)
        if diagnostics.get("market_session")
        else None
    )
    runtime = runtime_advice(names)
    admission = live_admission_status(adapter="broker", account_names=names, quote_audit_limit=240)
    if scheduler_status is None:
        try:
            from app.core.scheduler import get_ema_t_scheduler_status

            scheduler_status = get_ema_t_scheduler_status()
        except Exception as exc:
            scheduler_status = {"success": False, "error": str(exc), "running": False, "enabled": False}

    checks: list[dict[str, Any]] = []

    def add_check(
        key: str,
        label: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
        required: bool = True,
    ) -> None:
        checks.append({
            "key": key,
            "label": label,
            "status": status,
            "required": required,
            "message": message,
            "details": details or {},
        })

    account_items = managed.get("accounts") or []
    found_accounts = [item for item in account_items if item.get("success")]
    missing_accounts = [item.get("account_name") for item in account_items if not item.get("success")]
    add_check(
        "managed_accounts",
        "Managed paper accounts",
        "pass" if len(found_accounts) == len(names) else "fail",
        f"{len(found_accounts)}/{len(names)} managed accounts are available.",
        {"missing_accounts": missing_accounts, "account_names": names},
    )

    baseline = next((item for item in account_items if item.get("account_name") == DEFAULT_ACCOUNT_NAME), None)
    baseline_status = (baseline or {}).get("status") or {}
    baseline_params = baseline_status.get("params") or {}
    strict_ok = bool(
        baseline
        and baseline.get("success")
        and int(baseline_params.get("ema_span") or 0) == 20
        and float(baseline_params.get("threshold_pct") or 0.0) == 3.0
        and int(baseline_params.get("required_crosses") or 0) == 2
        and int(baseline_params.get("initial_lots") or 0) == 5
        and int(baseline_params.get("max_daily_t") or 0) == 5
        and int(baseline_params.get("t_lot") or 0) == 100
    )
    add_check(
        "baseline_params",
        "Baseline EMA20 rule",
        "pass" if strict_ok else "fail",
        "Baseline uses EMA20, +/-3%, two crosses, five lots, and max five T cycles/day."
        if strict_ok
        else "Baseline account parameters do not match the requested EMA20 rule.",
        {"account_name": DEFAULT_ACCOUNT_NAME, "params": baseline_params},
    )

    account_evidence: list[dict[str, Any]] = []
    watchlist_ok = bool(watchlist_codes)
    seed_ok = True
    daily_limit_ok = True
    state_machine_ok = True
    paper_execution_ok = True
    watchlist_mismatches: list[dict[str, Any]] = []
    seed_mismatches: list[dict[str, Any]] = []
    state_issues: list[dict[str, Any]] = []
    daily_limit_issues: list[dict[str, Any]] = []
    paper_issues: list[dict[str, Any]] = []

    for item in account_items:
        account_name = str(item.get("account_name") or "")
        status = item.get("status") or {}
        params = status.get("params") or {}
        codes = normalize_codes(params.get("codes"))
        if item.get("success") and set(codes) != set(watchlist_codes):
            watchlist_ok = False
            watchlist_mismatches.append({
                "account_name": account_name,
                "account_codes": codes,
                "watchlist_codes": watchlist_codes,
            })
        if item.get("success") and str(params.get("execution_adapter") or PAPER_ADAPTER).lower() != PAPER_ADAPTER:
            paper_execution_ok = False
            paper_issues.append({"account_name": account_name, "execution_adapter": params.get("execution_adapter")})

        positions_by_code = {str(pos.get("code")): pos for pos in status.get("positions") or []}
        states_by_code = {str(state.get("code")): state for state in status.get("states") or []}
        initial_shares = int(params.get("initial_lots") or 0) * 100
        t_lot = int(params.get("t_lot") or 0)
        expected_positions: list[dict[str, Any]] = []
        for code in codes:
            position = positions_by_code.get(code) or {}
            state = states_by_code.get(code) or {"phase": "neutral"}
            phase = str(state.get("phase") or "neutral")
            opened_side = state.get("opened_side")
            expected_shares = initial_shares
            if phase == "wait_rebuy":
                expected_shares = max(0, initial_shares - t_lot)
                if opened_side != "high_sell":
                    state_machine_ok = False
                    state_issues.append({"account_name": account_name, "code": code, "phase": phase, "opened_side": opened_side})
            elif phase == "wait_resell":
                expected_shares = initial_shares + t_lot
                if opened_side != "low_buy":
                    state_machine_ok = False
                    state_issues.append({"account_name": account_name, "code": code, "phase": phase, "opened_side": opened_side})
            elif phase != "neutral":
                state_machine_ok = False
                state_issues.append({"account_name": account_name, "code": code, "phase": phase, "opened_side": opened_side})

            actual_shares = int(position.get("shares") or 0)
            ok = actual_shares == expected_shares
            if not ok:
                seed_ok = False
                seed_mismatches.append({
                    "account_name": account_name,
                    "code": code,
                    "phase": phase,
                    "actual_shares": actual_shares,
                    "expected_shares": expected_shares,
                })
            expected_positions.append({
                "code": code,
                "shares": actual_shares,
                "expected_shares": expected_shares,
                "phase": phase,
                "ok": ok,
            })

        today_limit = status.get("today_limit") or {}
        opened_cycles = int(today_limit.get("opened_cycles") or 0)
        max_daily_t = int(params.get("max_daily_t") or 0)
        if max_daily_t and opened_cycles > max_daily_t:
            daily_limit_ok = False
            daily_limit_issues.append({"account_name": account_name, "opened_cycles": opened_cycles, "max_daily_t": max_daily_t})

        cycle_summary = status.get("cycle_summary") or {}
        account_evidence.append({
            "account_name": account_name,
            "success": bool(item.get("success")),
            "account_id": (status.get("account") or {}).get("id"),
            "params": {
                "ema_span": params.get("ema_span"),
                "threshold_pct": params.get("threshold_pct"),
                "required_crosses": params.get("required_crosses"),
                "initial_lots": params.get("initial_lots"),
                "max_daily_t": params.get("max_daily_t"),
                "t_enabled_codes": params.get("t_enabled_codes"),
            },
            "today_opened": opened_cycles,
            "today_max": max_daily_t,
            "positions": expected_positions,
            "open_cycles": sum(1 for row in expected_positions if row.get("phase") != "neutral"),
            "net_win_rate": cycle_summary.get("net_win_rate"),
            "net_pnl": cycle_summary.get("net_pnl"),
        })

    add_check(
        "watchlist_sync",
        "TradingView A-share watchlist",
        "pass" if watchlist_ok else "fail",
        f"Managed accounts track {len(watchlist_codes)} A-share watchlist codes."
        if watchlist_ok
        else "One or more accounts do not match the TradingView A-share watchlist.",
        {"watchlist_codes": watchlist_codes, "mismatches": watchlist_mismatches},
    )
    add_check(
        "seed_positions",
        "Five-lot base inventory",
        "pass" if seed_ok else "fail",
        "Positions match five-lot base inventory, adjusted only for currently open T cycles."
        if seed_ok
        else "One or more positions do not match the expected base/open-cycle inventory.",
        {"mismatches": seed_mismatches},
    )
    add_check(
        "state_machine",
        "Wait-before-next-leg rule",
        "pass" if state_machine_ok else "fail",
        "Open cycles are waiting for their matching close leg."
        if state_machine_ok
        else "One or more open cycle phases do not match the required opposite close leg.",
        {"issues": state_issues},
    )
    add_check(
        "daily_t_limit",
        "Daily T limit",
        "pass" if daily_limit_ok else "fail",
        "No account exceeds max five opened T cycles today."
        if daily_limit_ok
        else "One or more accounts exceeded the daily opened T-cycle limit.",
        {"issues": daily_limit_issues},
    )
    add_check(
        "paper_execution",
        "Paper execution",
        "pass" if paper_execution_ok else "fail",
        "Managed accounts are running in paper mode."
        if paper_execution_ok
        else "One or more managed accounts are not configured for paper execution.",
        {"issues": paper_issues},
    )

    scheduler_jobs = scheduler_status.get("jobs") or []
    scheduler_ok = bool(
        scheduler_status.get("success", True)
        and scheduler_status.get("running")
        and scheduler_status.get("enabled")
        and int(scheduler_status.get("interval_seconds") or 0) == REALTIME_SCAN_INTERVAL_SECONDS
        and scheduler_jobs
        and all(job.get("exists") and job.get("enabled") for job in scheduler_jobs)
    )
    add_check(
        "scheduler_5s",
        "Backend 5s scheduler",
        "pass" if scheduler_ok else "fail",
        "Backend scheduler is enabled for A-share sessions at 5-second cadence."
        if scheduler_ok
        else "Backend 5-second scheduler is not fully enabled.",
        {
            "running": scheduler_status.get("running"),
            "enabled": scheduler_status.get("enabled"),
            "interval_seconds": scheduler_status.get("interval_seconds"),
            "jobs": [{"id": job.get("id"), "enabled": job.get("enabled"), "next_run": job.get("next_run")} for job in scheduler_jobs],
        },
    )

    market_session = bool((session_gate_for_audit or {}).get("market_session") or diagnostics.get("market_session"))
    session_checks = {
        str(item.get("key")): item
        for item in (session_gate_for_audit or {}).get("checks") or []
    }
    scan_interval_ok = (
        all((session_checks.get(key) or {}).get("status") == "pass" for key in ("scan_count", "scan_success", "scan_interval"))
        if session_checks
        else bool((diagnostics.get("summary") or {}).get("scan_interval_ok"))
    )
    quote_sla_ok = (
        (session_checks.get("quote_sla") or {}).get("status") == "pass"
        if session_checks
        else bool((diagnostics.get("summary") or {}).get("quote_sla_ok"))
    )
    quote_update_ok = (
        (session_checks.get("quote_update_cadence") or {}).get("status") == "pass"
        if session_checks
        else bool((diagnostics.get("summary") or {}).get("quote_update_ok"))
    )
    interval_details = (
        (session_gate_for_audit or {}).get("scan_interval_summary")
        if session_gate_for_audit
        else diagnostics.get("scan_interval_summary")
    )
    quote_details = (
        (session_gate_for_audit or {}).get("quote_summary")
        if session_gate_for_audit
        else diagnostics.get("quote_summary")
    )
    quote_update_details = (
        (session_gate_for_audit or {}).get("quote_update_summary")
        if session_gate_for_audit
        else diagnostics.get("quote_update_summary")
    )
    add_check(
        "scan_cadence",
        "Live scan evidence",
        "pass" if market_session and scan_interval_ok else ("hold" if not market_session else "fail"),
        diagnostics.get("message") or "5s scan cadence evidence is available.",
        {
            "status": (session_gate_for_audit or {}).get("status") or diagnostics.get("status"),
            "scan_interval_summary": interval_details,
            "session_checks": {
                key: session_checks.get(key)
                for key in ("scan_count", "scan_success", "scan_interval")
                if key in session_checks
            },
        },
    )
    add_check(
        "quote_sla",
        "Realtime quote SLA",
        "pass" if market_session and quote_sla_ok else ("hold" if not market_session else "fail"),
        "Realtime quotes are fresh enough during the A-share session."
        if market_session and quote_sla_ok
        else "Outside trading session; quote freshness is informational until the market opens."
        if not market_session
        else "Realtime quotes are not fresh enough for live decisions.",
        {"quote_summary": quote_details},
    )
    add_check(
        "quote_update_cadence",
        "Quote 5s update evidence",
        "pass" if market_session and quote_update_ok else ("hold" if not market_session else "fail"),
        "Quote timestamps are advancing fast enough for 5s decisions."
        if market_session and quote_update_ok
        else "Outside trading session; quote update cadence is informational until the market opens."
        if not market_session
        else "Quote timestamps are not advancing fast enough for 5s decisions.",
        {"quote_update_summary": quote_update_details},
    )

    best_net = max(
        (row for row in account_evidence if row.get("success") and row.get("net_pnl") is not None),
        key=lambda row: float(row.get("net_pnl") or 0.0),
        default=None,
    )
    best_win = max(
        (row for row in account_evidence if row.get("success") and row.get("net_win_rate") is not None),
        key=lambda row: float(row.get("net_win_rate") or 0.0),
        default=None,
    )
    add_check(
        "optimization_variants",
        "Optimization variants",
        "pass" if len(found_accounts) >= 3 and best_net else "hold",
        f"Best net account is {best_net.get('account_name')} with {round(float(best_net.get('net_pnl') or 0.0), 2)} net P&L."
        if best_net
        else "Optimization variants are waiting for enough account evidence.",
        {
            "best_net": best_net,
            "best_win_rate": best_win,
        },
        required=False,
    )

    add_check(
        "live_bridge",
        "Broker bridge admission",
        "pass" if admission.get("allowed") else "hold",
        "Broker bridge is ready for live admission."
        if admission.get("allowed")
        else (admission.get("reasons") or ["Broker bridge remains gated until configured and admitted."])[0],
        {
            "status": admission.get("status"),
            "action": admission.get("action"),
            "allowed": admission.get("allowed"),
        },
        required=False,
    )

    required_checks = [check for check in checks if check.get("required")]
    failed_required = [check for check in required_checks if check.get("status") == "fail"]
    held_required = [check for check in required_checks if check.get("status") == "hold"]
    if failed_required:
        overall_status = "fail"
        overall_message = failed_required[0]["message"]
    elif held_required:
        overall_status = "hold"
        overall_message = held_required[0]["message"]
    else:
        overall_status = "ready"
        overall_message = "EMA20 paper live run is ready."

    return {
        "success": True,
        "trade_date": report_date,
        "generated_at": _now_iso(),
        "market_session": market_session,
        "status": overall_status,
        "ready": overall_status == "ready",
        "message": overall_message,
        "summary": {
            "checks": len(checks),
            "passed": sum(1 for check in checks if check.get("status") == "pass"),
            "held": sum(1 for check in checks if check.get("status") == "hold"),
            "failed": sum(1 for check in checks if check.get("status") == "fail"),
            "required_failed": len(failed_required),
            "required_held": len(held_required),
            "accounts": len(found_accounts),
            "watchlist_codes": len(watchlist_codes),
        },
        "checks": checks,
        "watchlist": watchlist,
        "accounts": account_evidence,
        "scheduler": {
            "running": scheduler_status.get("running"),
            "enabled": scheduler_status.get("enabled"),
            "interval_seconds": scheduler_status.get("interval_seconds"),
            "last_run": scheduler_status.get("last_run"),
            "scan_health": scheduler_status.get("scan_health"),
        },
        "diagnostics": {
            "status": diagnostics.get("status"),
            "ready": diagnostics.get("ready"),
            "summary": diagnostics.get("summary"),
            "runtime_advice": diagnostics.get("runtime_advice"),
            "live_admission": diagnostics.get("live_admission"),
        },
        "session_acceptance": {
            "status": (session_gate_for_audit or {}).get("status"),
            "ready": (session_gate_for_audit or {}).get("ready"),
            "summary": (session_gate_for_audit or {}).get("summary"),
            "quote_update_summary": (session_gate_for_audit or {}).get("quote_update_summary"),
        } if session_gate_for_audit else None,
        "runtime_advice": {
            "level": runtime.get("level"),
            "action": runtime.get("action"),
            "message": runtime.get("message"),
            "warnings": runtime.get("warnings"),
        },
        "live_admission": {
            "status": admission.get("status"),
            "action": admission.get("action"),
            "allowed": admission.get("allowed"),
            "reasons": admission.get("reasons"),
        },
    }


def paper_champion_report(account_names: list[str] | None = None) -> dict[str, Any]:
    """Rank managed EMA-T paper accounts for shadow/live-candidate review."""
    init_ema_t_tables()
    names = account_names or MANAGED_ACCOUNT_NAMES
    managed = managed_accounts_status(names, compact=True)
    account_items = managed.get("accounts") or []

    candidates: list[dict[str, Any]] = []
    for item in account_items:
        account_name = str(item.get("account_name") or "")
        status = item.get("status") or {}
        params = status.get("params") or {}
        cycle_summary = status.get("cycle_summary") or {}
        states = status.get("states") or []
        open_states = [
            {
                "code": state.get("code"),
                "phase": state.get("phase"),
                "opened_side": state.get("opened_side"),
                "opened_price": state.get("opened_price"),
                "opened_datetime": state.get("opened_datetime"),
            }
            for state in states
            if state.get("phase") in {"wait_rebuy", "wait_resell"}
        ]
        codes = normalize_codes(params.get("codes"))
        enabled_codes = normalize_codes(params.get("t_enabled_codes") if params.get("t_enabled_codes") is not None else codes)
        disabled_codes = [code for code in codes if code not in enabled_codes]
        closed_cycles = int(cycle_summary.get("closed") or 0)
        net_pnl = float(cycle_summary.get("net_pnl") or 0.0)
        net_win_rate = float(cycle_summary.get("net_win_rate") or cycle_summary.get("win_rate") or 0.0)
        candidates.append({
            "account_name": account_name,
            "success": bool(item.get("success")),
            "account_id": (status.get("account") or {}).get("id"),
            "params": {
                "ema_span": params.get("ema_span"),
                "threshold_pct": params.get("threshold_pct"),
                "required_crosses": params.get("required_crosses"),
                "entry_wait_minutes": params.get("entry_wait_minutes"),
                "stop_open_before_close_minutes": params.get("stop_open_before_close_minutes"),
                "max_daily_t": params.get("max_daily_t"),
                "t_enabled_codes": enabled_codes,
                "disabled_codes": disabled_codes,
            },
            "metrics": {
                "closed_cycles": closed_cycles,
                "total_cycles": int(cycle_summary.get("total") or 0),
                "net_pnl": round(net_pnl, 2),
                "net_win_rate": round(net_win_rate, 2),
                "net_wins": int(cycle_summary.get("net_wins") or cycle_summary.get("wins") or 0),
            },
            "open_cycles": len(open_states),
            "open_states": open_states,
        })

    positive_candidates = [row for row in candidates if row.get("success")]
    max_abs_pnl = max((abs(float((row.get("metrics") or {}).get("net_pnl") or 0.0)) for row in positive_candidates), default=1.0) or 1.0
    for row in candidates:
        metrics = row.get("metrics") or {}
        net_pnl = float(metrics.get("net_pnl") or 0.0)
        net_win_rate = float(metrics.get("net_win_rate") or 0.0)
        closed_cycles = int(metrics.get("closed_cycles") or 0)
        open_cycles = int(row.get("open_cycles") or 0)
        params = row.get("params") or {}
        disabled_count = len(params.get("disabled_codes") or [])
        pnl_score = (net_pnl / max_abs_pnl) * 45.0
        win_score = max(0.0, min(net_win_rate, 100.0)) / 100.0 * 35.0
        sample_score = min(closed_cycles / 20.0, 1.0) * 10.0
        neutral_bonus = 5.0 if open_cycles == 0 else -3.0
        active_filter_bonus = min(disabled_count, 3) * 1.5
        score = pnl_score + win_score + sample_score + neutral_bonus + active_filter_bonus
        migration_status = "ready" if open_cycles == 0 else "hold_open_cycle"
        row["score"] = round(score, 2)
        row["score_components"] = {
            "pnl": round(pnl_score, 2),
            "win_rate": round(win_score, 2),
            "sample": round(sample_score, 2),
            "neutral": round(neutral_bonus, 2),
            "active_filter": round(active_filter_bonus, 2),
        }
        row["migration_status"] = migration_status
        row["migration_message"] = (
            "No open T cycle; can be shadowed cleanly."
            if migration_status == "ready"
            else "Wait for open T cycle to close or reconcile broker inventory before live migration."
        )

    ranked = sorted(candidates, key=lambda row: (float(row.get("score") or -9999), float((row.get("metrics") or {}).get("net_pnl") or 0.0)), reverse=True)
    best_net = max(
        positive_candidates,
        key=lambda row: float((row.get("metrics") or {}).get("net_pnl") or 0.0),
        default=None,
    )
    best_win_rate = max(
        positive_candidates,
        key=lambda row: (float((row.get("metrics") or {}).get("net_win_rate") or 0.0), float((row.get("metrics") or {}).get("net_pnl") or 0.0)),
        default=None,
    )
    clean_migration = next((row for row in ranked if row.get("migration_status") == "ready"), None)
    champion = ranked[0] if ranked else None
    warnings: list[str] = []
    if champion and champion.get("migration_status") != "ready":
        warnings.append(
            f"{champion.get('account_name')} ranks first, but has {champion.get('open_cycles')} open T cycle(s)."
        )
    if clean_migration and champion and clean_migration.get("account_name") != champion.get("account_name"):
        warnings.append(
            f"{clean_migration.get('account_name')} is the best clean-migration candidate because it has no open T cycle."
        )

    return {
        "success": True,
        "generated_at": _now_iso(),
        "champion": champion,
        "best_net": best_net,
        "best_win_rate": best_win_rate,
        "clean_migration_candidate": clean_migration,
        "ranked": ranked,
        "warnings": warnings,
        "notes": [
            "Score blends net P&L, net win rate, closed-cycle sample size, neutral state, and active-T filtering.",
            "Live migration still requires quote bridge, broker account reconciliation, and order-status bridge readiness.",
        ],
    }


def realtime_readiness(account_name: str = DEFAULT_ACCOUNT_NAME) -> dict[str, Any]:
    init_ema_t_tables()
    watchlist = discover_tradingview_a_share_watchlist()
    account_id = _find_ema_account(account_name)
    if account_id is None:
        return {
            "success": False,
            "account_ready": False,
            "live_data_ready": False,
            "execution_ready": False,
            "error": "EMA T account not found",
            "tradingview_watchlist": watchlist,
        }

    account = pt.get_account(account_id)
    params = params_from_dict(json.loads(account["strategy_params"] or "{}")) if account else params_from_dict({})
    now = market_now()
    market_session = _is_market_session_now(now)
    provider_status = quote_provider_status()
    quotes = fetch_realtime_quotes(params.codes, provider_status["provider"]) if market_session else {}
    quote_items: list[dict[str, Any]] = []
    fresh_count = 0
    for code in params.codes:
        quote = quotes.get(code)
        if not quote:
            quote_items.append({"code": code, "available": False, "fresh": False, "age_seconds": None})
            continue
        age_seconds = max(0, int((now - quote["quote_dt"]).total_seconds()))
        in_session_quote = _is_trading_quote_time(quote["quote_dt"])
        fresh = bool(in_session_quote and age_seconds <= FRESH_QUOTE_MAX_AGE_SECONDS)
        if fresh:
            fresh_count += 1
        quote_items.append(
            {
                "code": code,
                "name": quote.get("name"),
                "available": True,
                "fresh": fresh,
                "price": quote["price"],
                "datetime": quote["datetime"],
                "age_seconds": age_seconds,
                "source": quote.get("source"),
                "in_session_quote": in_session_quote,
            }
        )

    live_data_ready = (not market_session) or (bool(provider_status.get("ready")) and fresh_count == len(params.codes))
    adapter_status = execution_adapter_status(params.execution_adapter)
    execution_ready = bool(adapter_status.get("ready"))
    return {
        "success": True,
        "account_ready": True,
        "live_data_ready": live_data_ready,
        "execution_ready": execution_ready,
        "execution_adapter_status": adapter_status,
        "account_id": account_id,
        "account_name": account_name,
        "params": json.loads(params_to_json(params)),
        "now": _format_quote_dt(now),
        "market_session": market_session,
        "quote_source": provider_status["source"],
        "quote_provider": provider_status["provider"],
        "quote_provider_status": provider_status,
        "scan_interval_seconds": REALTIME_SCAN_INTERVAL_SECONDS,
        "stale_threshold_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
        "fresh_quotes": fresh_count,
        "total_quotes": len(params.codes),
        "quotes": quote_items,
        "tradingview_watchlist": watchlist,
        "scan_health": scan_runtime_status(1)["health"],
        "live_trading_enabled": _live_trading_enabled(),
    }


def managed_accounts_status(account_names: list[str] | None = None, compact: bool = False) -> dict[str, Any]:
    init_ema_t_tables()
    names = account_names or MANAGED_ACCOUNT_NAMES
    accounts: list[dict[str, Any]] = []
    for name in names:
        account_id = _find_ema_account(name)
        if account_id is None:
            accounts.append({"success": False, "account_name": name, "error": "EMA T account not found"})
            continue
        status = account_status(account_id)
        if compact:
            status = _compact_account_status(status)
        accounts.append({"success": status.get("success", False), "account_name": name, "status": status})
    return {"success": True, "compact": compact, "accounts": accounts}


def runtime_advice(account_names: list[str] | None = None) -> dict[str, Any]:
    """Summarize whether the EMA-T runtime should trade, watch, pause, or ask for manual attention."""
    readiness = realtime_readiness(DEFAULT_ACCOUNT_NAME)
    scans = scan_runtime_status(5)
    quote_audit = quote_audit_status(120)
    managed = managed_accounts_status(account_names, compact=True)
    scan_health = scans.get("health") or {}
    market_session = bool(readiness.get("market_session"))
    provider_status = readiness.get("quote_provider_status") or quote_provider_status()
    reasons: list[str] = []
    warnings: list[str] = []
    level = "ready"
    action = "scan"

    def escalate(next_level: str, next_action: str) -> None:
        nonlocal level, action
        order = {"off_session": 0, "ready": 0, "watch": 1, "pause": 2, "manual": 3}
        if order.get(next_level, 0) >= order.get(level, 0):
            level = next_level
            action = next_action

    if not market_session:
        level = "off_session"
        action = "monitor"
        reasons.append("A-share market is outside trading session; scanner should not open new actions.")

    if not readiness.get("account_ready"):
        escalate("manual", "fix_account")
        reasons.append(readiness.get("error") or "EMA-T baseline account is missing.")

    if market_session and not provider_status.get("ready"):
        escalate("pause", "fix_quote_provider")
        reasons.append(provider_status.get("message") or "Realtime quote provider is not ready.")
    elif market_session and not readiness.get("live_data_ready"):
        escalate("pause", "pause_trading")
        reasons.append(
            f"Realtime quotes are not fresh: {readiness.get('fresh_quotes', 0)}/{readiness.get('total_quotes', 0)} fresh."
        )

    if market_session and not scan_health.get("ok"):
        escalate("pause", "pause_trading")
        reasons.append(scan_health.get("message") or "5s scan loop is not healthy during trading session.")

    if not readiness.get("execution_ready"):
        adapter_status = readiness.get("execution_adapter_status") or {}
        escalate("manual", "fix_execution")
        reasons.append(adapter_status.get("message") or "Execution adapter is not ready.")

    account_items = managed.get("accounts") or []
    missing_accounts = [item.get("account_name") for item in account_items if not item.get("success")]
    if missing_accounts:
        escalate("manual", "build_accounts")
        reasons.append("Managed accounts missing: " + ", ".join(str(name) for name in missing_accounts))

    account_summaries: list[dict[str, Any]] = []
    for item in account_items:
        status = item.get("status") or {}
        params = status.get("params") or {}
        today_limit = status.get("today_limit") or {}
        cycle_summary = status.get("cycle_summary") or {}
        open_states = [
            state for state in status.get("states", [])
            if state.get("phase") in {"wait_rebuy", "wait_resell"}
        ]
        opened = int(today_limit.get("opened_cycles") or 0)
        max_daily_t = int(params.get("max_daily_t") or 0)
        if max_daily_t and opened >= max_daily_t:
            warnings.append(f"{item.get('account_name')} has reached today's open-T limit {opened}/{max_daily_t}.")
            if level == "ready":
                level = "watch"
                action = "monitor"
        if open_states:
            warnings.append(f"{item.get('account_name')} has {len(open_states)} open T cycle(s) waiting to close.")
        account_summaries.append(
            {
                "account_name": item.get("account_name"),
                "success": bool(item.get("success")),
                "account_id": (status.get("account") or {}).get("id"),
                "params": {
                    "threshold_pct": params.get("threshold_pct"),
                    "required_crosses": params.get("required_crosses"),
                    "entry_wait_minutes": params.get("entry_wait_minutes"),
                    "stop_open_before_close_minutes": params.get("stop_open_before_close_minutes"),
                    "max_daily_t": params.get("max_daily_t"),
                },
                "today_opened": opened,
                "today_max": max_daily_t,
                "open_cycles": len(open_states),
                "net_win_rate": cycle_summary.get("net_win_rate"),
                "net_pnl": cycle_summary.get("net_pnl"),
            }
        )

    if level == "ready":
        reasons.append("Realtime data, scanner, paper execution, and managed accounts are ready.")

    return {
        "success": True,
        "level": level,
        "action": action,
        "message": reasons[0] if reasons else "EMA-T runtime is ready.",
        "reasons": reasons,
        "warnings": warnings,
        "market_session": market_session,
        "live_data_ready": bool(readiness.get("live_data_ready")),
        "execution_ready": bool(readiness.get("execution_ready")),
        "quote_provider_status": provider_status,
        "scan_health": scan_health,
        "quote_audit_summary": quote_audit.get("summary"),
        "quote_update_summary": quote_audit.get("update_cadence"),
        "last_run": scans.get("last_run"),
        "accounts": account_summaries,
    }


def live_admission_status(
    adapter: str = "broker",
    account_names: list[str] | None = None,
    quote_audit_limit: int = 240,
) -> dict[str, Any]:
    """One-stop go/hold/block status for live or broker-sim rehearsal."""
    adapter_name = (adapter or PAPER_ADAPTER).strip().lower()
    advice = runtime_advice(account_names)
    readiness = realtime_readiness(DEFAULT_ACCOUNT_NAME)
    scans = scan_runtime_status(5)
    quote_audit = quote_audit_status(quote_audit_limit)
    session_acceptance = rolling_session_acceptance(window_minutes=5, account_names=account_names)
    provider_status = readiness.get("quote_provider_status") or quote_provider_status()
    adapter_status = execution_adapter_status(adapter_name)
    broker_preflight = (
        broker_bridge_preflight(adapter_name, enforce_runtime_guard=False)
        if adapter_name in LIVE_ADAPTERS
        else None
    )
    broker_account = (
        broker_account_reconcile(adapter_name, account_name=DEFAULT_ACCOUNT_NAME)
        if adapter_name in LIVE_ADAPTERS
        else None
    )
    broker_order_status = (
        broker_order_status_status(adapter_name)
        if adapter_name in LIVE_ADAPTERS
        else None
    )
    pending_orders = (
        _pending_live_order_summary(adapter_name, account_names=account_names)
        if adapter_name in LIVE_ADAPTERS
        else None
    )

    reasons: list[str] = []
    warnings: list[str] = []
    status = "go"
    action = "trade_allowed"

    def set_status(next_status: str, reason: str) -> None:
        nonlocal status, action
        order = {"go": 0, "hold": 1, "block": 2}
        if order[next_status] >= order[status]:
            status = next_status
            action = "trade_blocked" if next_status == "block" else "hold_trading"
        reasons.append(reason)

    market_session = bool(readiness.get("market_session"))
    advice_level = str(advice.get("level") or "")
    if advice_level == "off_session":
        set_status("hold", advice.get("message") or "Outside A-share trading session.")
    elif advice_level in {"pause", "manual"}:
        set_status("block", advice.get("message") or f"Runtime advice is {advice_level}.")
    elif advice_level == "watch":
        warnings.append(advice.get("message") or "Runtime advice is watch.")

    scan_health = scans.get("health") or {}
    if market_session and not scan_health.get("ok"):
        set_status("block", scan_health.get("message") or "5s scan loop is not healthy.")

    if market_session and not provider_status.get("ready"):
        set_status("block", provider_status.get("message") or "Realtime quote provider is not ready.")

    if market_session and not readiness.get("live_data_ready"):
        set_status("block", "Realtime readiness is not satisfied for all watchlist quotes.")

    if market_session:
        session_status = str(session_acceptance.get("status") or "")
        if session_status == "warmup":
            set_status("hold", session_acceptance.get("message") or "Session acceptance is warming up.")
        elif not session_acceptance.get("ready"):
            set_status(
                "block",
                session_acceptance.get("message")
                or "Rolling 5s session acceptance gate is not ready for live trading.",
            )

    quote_summary = quote_audit.get("summary") or {}
    quote_update_summary = quote_audit.get("update_cadence") or {}
    if market_session:
        if not quote_summary.get("total"):
            set_status("block", "No quote audit rows are available for current 5s scans.")
        fresh_rate = quote_summary.get("fresh_rate")
        if fresh_rate is not None and float(fresh_rate) < LIVE_MIN_QUOTE_FRESH_RATE:
            set_status("block", f"Quote SLA fresh rate {fresh_rate}% is below {LIVE_MIN_QUOTE_FRESH_RATE}%.")
        max_age = quote_summary.get("max_age_seconds")
        if max_age is not None and int(max_age) > FRESH_QUOTE_MAX_AGE_SECONDS:
            set_status("block", f"Quote max lag {max_age}s exceeds {FRESH_QUOTE_MAX_AGE_SECONDS}s.")
        session_quote_update = session_acceptance.get("quote_update_summary") or {}
        active_quote_update = session_quote_update or quote_update_summary
        if active_quote_update and not active_quote_update.get("ok"):
            max_gap = active_quote_update.get("max_update_gap_seconds")
            set_status(
                "block",
                f"Quote timestamp update gap {max_gap if max_gap is not None else '-'}s is not 5s-ready.",
            )

    if adapter_name == PAPER_ADAPTER:
        if not adapter_status.get("ready"):
            set_status("block", adapter_status.get("message") or "Paper adapter is not ready.")
    elif adapter_name in LIVE_ADAPTERS:
        if not adapter_status.get("ready"):
            set_status("block", adapter_status.get("message") or "Live adapter is not ready.")
        if not broker_preflight or not broker_preflight.get("success"):
            set_status("block", (broker_preflight or {}).get("error") or "Broker bridge preflight failed.")
        if not broker_account or not broker_account.get("ready"):
            set_status("block", (broker_account or {}).get("message") or "Broker account reconcile failed.")
        pending_count = int((pending_orders or {}).get("pending_count") or 0)
        if not broker_order_status or not broker_order_status.get("ready"):
            if pending_count:
                set_status(
                    "block",
                    f"{pending_count} pending live EMA-T order(s) exist, but broker order status bridge is not configured.",
                )
            else:
                set_status(
                    "block",
                    (broker_order_status or {}).get("message")
                    or "Broker order status bridge is required before live EMA-T trading.",
                )
        elif pending_count:
            set_status(
                "hold",
                f"{pending_count} pending live EMA-T order(s) still need broker status reconciliation.",
            )
    else:
        set_status("block", adapter_status.get("message") or f"Unsupported adapter {adapter_name}.")

    if status == "go" and not reasons:
        reasons.append("Runtime, quote SLA, scanner, accounts, and execution adapter are ready.")

    return {
        "success": True,
        "status": status,
        "action": action,
        "allowed": status == "go",
        "adapter": adapter_name,
        "market_session": market_session,
        "generated_at": _now_iso(),
        "reasons": reasons,
        "warnings": warnings,
        "thresholds": {
            "min_quote_fresh_rate": LIVE_MIN_QUOTE_FRESH_RATE,
            "max_quote_age_seconds": FRESH_QUOTE_MAX_AGE_SECONDS,
            "scan_stale_after_seconds": SCAN_STALE_AFTER_SECONDS,
            "max_quote_update_gap_seconds": QUOTE_UPDATE_MAX_GAP_SECONDS,
            "min_quote_update_rate": QUOTE_UPDATE_MIN_ADVANCE_RATE,
            "session_acceptance_window_minutes": session_acceptance.get("window_minutes"),
        },
        "runtime_advice": {
            "level": advice.get("level"),
            "action": advice.get("action"),
            "message": advice.get("message"),
        },
        "quote_provider_status": provider_status,
        "scan_health": scan_health,
        "session_acceptance": session_acceptance,
        "quote_audit_summary": quote_summary,
        "quote_update_summary": quote_update_summary,
        "adapter_status": adapter_status,
        "broker_preflight": broker_preflight,
        "broker_account": broker_account,
        "broker_order_status": broker_order_status,
        "pending_orders": pending_orders,
        "accounts": advice.get("accounts") or [],
    }


def go_live_readiness_report(
    adapter: str = "broker",
    account_names: list[str] | None = None,
    window_minutes: int = 5,
    quote_audit_limit: int = 240,
    record_snapshot: bool = False,
    scheduler_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the post-open evidence pack for shadow/live promotion."""
    init_ema_t_tables()
    names = account_names or MANAGED_ACCOUNT_NAMES
    if scheduler_status is None:
        try:
            from app.core.scheduler import get_ema_t_scheduler_status

            scheduler_status = get_ema_t_scheduler_status()
        except Exception as exc:
            scheduler_status = {"success": False, "running": False, "enabled": False, "error": str(exc)}

    snapshot_result = None
    if record_snapshot:
        snapshot_result = record_session_acceptance_snapshot(
            trigger="go_live_report",
            window_minutes=window_minutes,
            account_names=names,
        )
        acceptance = snapshot_result.get("acceptance") or {}
    else:
        acceptance = rolling_session_acceptance(window_minutes=window_minutes, account_names=names)

    snapshots = session_acceptance_snapshots(limit=20)
    diagnostics = realtime_diagnostics(account_names=names, limit=160)
    audit = realtime_paper_audit(account_names=names, scheduler_status=scheduler_status, limit=160)
    champion = paper_champion_report(names)
    admission = live_admission_status(adapter=adapter, account_names=names, quote_audit_limit=quote_audit_limit)
    watchlist = discover_tradingview_a_share_watchlist()

    checks: list[dict[str, Any]] = []

    def add_check(
        key: str,
        label: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
        required_for_shadow: bool = True,
        required_for_live: bool = True,
    ) -> None:
        checks.append(
            {
                "key": key,
                "label": label,
                "status": status,
                "message": message,
                "required_for_shadow": required_for_shadow,
                "required_for_live": required_for_live,
                "details": details or {},
            }
        )

    market_session = bool(acceptance.get("market_session") or diagnostics.get("market_session"))
    add_check(
        "market_session",
        "A-share session",
        "pass" if market_session else "hold",
        "A-share market is in a trading session."
        if market_session
        else "Outside A-share trading hours; wait for 09:35+ to prove 5s live evidence.",
        {"trade_date": acceptance.get("trade_date"), "generated_at": acceptance.get("generated_at")},
    )

    scan_jobs = scheduler_status.get("jobs") or []
    acceptance_jobs = scheduler_status.get("acceptance_jobs") or []
    scheduler_ok = bool(
        scheduler_status.get("running")
        and scheduler_status.get("enabled")
        and int(scheduler_status.get("interval_seconds") or 0) == REALTIME_SCAN_INTERVAL_SECONDS
        and scan_jobs
        and all(job.get("exists") and job.get("enabled") for job in scan_jobs)
        and acceptance_jobs
        and all(job.get("exists") and job.get("enabled") for job in acceptance_jobs)
    )
    add_check(
        "scheduler",
        "5s scheduler and gate jobs",
        "pass" if scheduler_ok else "fail",
        "Backend 5s scanner and Session Gate snapshot jobs are enabled."
        if scheduler_ok
        else "Backend 5s scanner or Session Gate snapshot jobs are not fully enabled.",
        {
            "running": scheduler_status.get("running"),
            "enabled": scheduler_status.get("enabled"),
            "scan_jobs": [{"id": job.get("id"), "enabled": job.get("enabled"), "next_run": job.get("next_run")} for job in scan_jobs],
            "acceptance_jobs": [{"id": job.get("id"), "enabled": job.get("enabled"), "next_run": job.get("next_run")} for job in acceptance_jobs],
        },
    )

    acceptance_status = str(acceptance.get("status") or "")
    if acceptance.get("ready"):
        gate_status = "pass"
    elif acceptance_status in {"hold", "warmup"}:
        gate_status = "hold"
    else:
        gate_status = "fail"
    add_check(
        "session_gate",
        "Rolling Session Gate",
        gate_status,
        acceptance.get("message") or "Rolling 5s session gate is not ready.",
        {
            "status": acceptance_status,
            "window_minutes": acceptance.get("window_minutes"),
            "summary": acceptance.get("summary"),
            "quote_update_summary": acceptance.get("quote_update_summary"),
            "checks": acceptance.get("checks"),
        },
    )

    audit_status = str(audit.get("status") or "")
    add_check(
        "realtime_audit",
        "Paper live-run audit",
        "pass" if audit.get("ready") else ("hold" if audit_status == "hold" else "fail"),
        audit.get("message") or "Realtime paper audit is not ready.",
        {"status": audit_status, "summary": audit.get("summary")},
    )

    clean_candidate = champion.get("clean_migration_candidate")
    champion_candidate = champion.get("champion")
    recommended_shadow = clean_candidate or champion_candidate
    add_check(
        "paper_candidate",
        "Clean paper candidate",
        "pass" if recommended_shadow and recommended_shadow.get("migration_status") == "ready" else ("hold" if champion_candidate else "fail"),
        (recommended_shadow or {}).get("migration_message")
        or "No clean paper candidate is available yet.",
        {
            "recommended_account": (recommended_shadow or {}).get("account_name"),
            "champion": (champion_candidate or {}).get("account_name"),
            "warnings": champion.get("warnings"),
        },
    )

    admission_status = str(admission.get("status") or "")
    add_check(
        "live_admission",
        "Broker live admission",
        "pass" if admission.get("allowed") else ("hold" if admission_status == "hold" else "fail"),
        "Broker live admission is green."
        if admission.get("allowed")
        else (admission.get("reasons") or ["Broker live admission is not green."])[0],
        {
            "status": admission_status,
            "action": admission.get("action"),
            "allowed": admission.get("allowed"),
            "reasons": admission.get("reasons"),
        },
        required_for_shadow=False,
        required_for_live=True,
    )

    shadow_required = [check for check in checks if check.get("required_for_shadow")]
    live_required = [check for check in checks if check.get("required_for_live")]
    shadow_ready = bool(shadow_required) and all(check.get("status") == "pass" for check in shadow_required)
    live_ready = bool(live_required) and all(check.get("status") == "pass" for check in live_required)
    failed_shadow = [check for check in shadow_required if check.get("status") == "fail"]
    held_shadow = [check for check in shadow_required if check.get("status") == "hold"]

    if live_ready:
        status = "live_ready"
        message = "Session evidence, paper candidate, and broker admission are ready."
    elif shadow_ready:
        status = "shadow_ready"
        message = "Paper/shadow run is ready; broker live admission is still gated."
    elif failed_shadow:
        status = "block"
        message = failed_shadow[0]["message"]
    else:
        status = "hold"
        message = (held_shadow[0]["message"] if held_shadow else "Waiting for enough in-session evidence.")

    next_actions: list[str] = []
    if not market_session:
        next_actions.append("Wait until after 09:35 CST, then refresh this report to prove live 5s cadence and quote SLA.")
    if not scheduler_ok:
        next_actions.append("Enable the backend EMA-T 5s scheduler and Session Gate jobs before relying on live scans.")
    if gate_status != "pass":
        next_actions.append("Let Session Gate collect a clean rolling window, then persist a snapshot.")
    if recommended_shadow and recommended_shadow.get("migration_status") != "ready":
        next_actions.append("Wait for open T cycles to close, or use the clean migration candidate for shadowing.")
    if not admission.get("allowed"):
        next_actions.append("Configure quote bridge, broker order bridge, broker account reconcile, and order-status bridge before real-money trading.")

    return {
        "success": True,
        "generated_at": _now_iso(),
        "trade_date": acceptance.get("trade_date") or market_today().isoformat(),
        "market_session": market_session,
        "status": status,
        "shadow_ready": shadow_ready,
        "live_ready": live_ready,
        "message": message,
        "next_actions": next_actions,
        "summary": {
            "checks": len(checks),
            "passed": sum(1 for check in checks if check.get("status") == "pass"),
            "held": sum(1 for check in checks if check.get("status") == "hold"),
            "failed": sum(1 for check in checks if check.get("status") == "fail"),
            "shadow_required": len(shadow_required),
            "live_required": len(live_required),
        },
        "recommended": {
            "shadow_account": (recommended_shadow or {}).get("account_name"),
            "live_account": (recommended_shadow or {}).get("account_name") if live_ready else None,
            "champion_account": (champion_candidate or {}).get("account_name"),
            "clean_candidate_status": (recommended_shadow or {}).get("migration_status"),
        },
        "checks": checks,
        "watchlist": watchlist,
        "scheduler": scheduler_status,
        "session_acceptance": acceptance,
        "session_snapshot": snapshot_result,
        "session_snapshots": snapshots,
        "realtime_diagnostics": {
            "status": diagnostics.get("status"),
            "ready": diagnostics.get("ready"),
            "summary": diagnostics.get("summary"),
            "scan_interval_summary": diagnostics.get("scan_interval_summary"),
            "quote_summary": diagnostics.get("quote_summary"),
            "quote_update_summary": diagnostics.get("quote_update_summary"),
        },
        "realtime_audit": {
            "status": audit.get("status"),
            "ready": audit.get("ready"),
            "summary": audit.get("summary"),
            "message": audit.get("message"),
        },
        "paper_champion": champion,
        "live_admission": admission,
    }


def record_go_live_readiness_report(
    trigger: str = "manual",
    adapter: str = "broker",
    account_names: list[str] | None = None,
    window_minutes: int = 5,
    quote_audit_limit: int = 240,
    scheduler_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist one full go-live report for post-open evidence review."""
    report = go_live_readiness_report(
        adapter=adapter,
        account_names=account_names,
        window_minutes=window_minutes,
        quote_audit_limit=quote_audit_limit,
        record_snapshot=True,
        scheduler_status=scheduler_status,
    )
    summary = report.get("summary") or {}
    recommended = report.get("recommended") or {}
    acceptance = report.get("session_acceptance") or {}
    admission = report.get("live_admission") or {}

    conn = _connect()
    conn.execute(
        """INSERT INTO ema_t_go_live_reports (
               trigger, trade_date, status, shadow_ready, live_ready,
               market_session, shadow_account, live_account, champion_account,
               session_status, admission_status, checks, passed, held, failed,
               generated_at, result_json
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            trigger,
            report.get("trade_date"),
            report.get("status"),
            1 if report.get("shadow_ready") else 0,
            1 if report.get("live_ready") else 0,
            1 if report.get("market_session") else 0,
            recommended.get("shadow_account"),
            recommended.get("live_account"),
            recommended.get("champion_account"),
            acceptance.get("status"),
            admission.get("status"),
            int(summary.get("checks") or 0),
            int(summary.get("passed") or 0),
            int(summary.get("held") or 0),
            int(summary.get("failed") or 0),
            report.get("generated_at") or _now_iso(),
            json.dumps(report, ensure_ascii=False, default=str),
        ),
    )
    report_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.commit()
    conn.close()
    return {
        "success": True,
        "report_id": report_id,
        "trigger": trigger,
        "report": report,
    }


def go_live_report_snapshots(
    trade_date: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Read persisted go-live readiness reports."""
    init_ema_t_tables()
    report_date = trade_date or market_today().isoformat()
    row_limit = max(1, min(int(limit or 50), 500))
    conn = _connect(row_factory=True)
    rows = [
        dict(row)
        for row in conn.execute(
            """SELECT id, trigger, trade_date, status, shadow_ready, live_ready,
                      market_session, shadow_account, live_account, champion_account,
                      session_status, admission_status, checks, passed, held,
                      failed, generated_at, result_json
               FROM ema_t_go_live_reports
               WHERE trade_date = ?
               ORDER BY id DESC
               LIMIT ?""",
            (report_date, row_limit),
        )
    ]
    conn.close()
    for row in rows:
        row["shadow_ready"] = bool(row["shadow_ready"])
        row["live_ready"] = bool(row["live_ready"])
        row["market_session"] = bool(row["market_session"])
        row["result"] = _safe_json_loads(row.pop("result_json", None), {})
    latest = rows[0] if rows else None
    return {
        "success": True,
        "trade_date": report_date,
        "latest": latest,
        "reports": rows,
        "summary": {
            "total": len(rows),
            "shadow_ready": sum(1 for row in rows if row.get("shadow_ready")),
            "live_ready": sum(1 for row in rows if row.get("live_ready")),
            "hold": sum(1 for row in rows if row.get("status") == "hold"),
            "block": sum(1 for row in rows if row.get("status") == "block"),
        },
    }


def tradingview_sync_preview(account_names: list[str] | None = None) -> dict[str, Any]:
    watchlist = discover_tradingview_a_share_watchlist()
    desired_codes = watchlist.get("codes") or []
    names = account_names or MANAGED_ACCOUNT_NAMES
    accounts: list[dict[str, Any]] = []
    for name in names:
        account_id = _find_ema_account(name)
        if account_id is None:
            accounts.append(
                {
                    "account_name": name,
                    "account_id": None,
                    "exists": False,
                    "current_codes": [],
                    "missing_codes": desired_codes,
                    "extra_codes": [],
                    "needs_sync": bool(desired_codes),
                }
            )
            continue
        account = pt.get_account(account_id)
        params = params_from_dict(json.loads(account["strategy_params"] or "{}")) if account else params_from_dict({})
        current = params.codes
        accounts.append(
            {
                "account_name": name,
                "account_id": account_id,
                "exists": True,
                "current_codes": current,
                "missing_codes": [code for code in desired_codes if code not in current],
                "extra_codes": [code for code in current if code not in desired_codes],
                "needs_sync": current != desired_codes,
                "params": json.loads(params_to_json(params)),
            }
        )
    return {
        "success": bool(watchlist.get("success")),
        "watchlist": watchlist,
        "desired_codes": desired_codes,
        "accounts": accounts,
        "needs_sync": any(item["needs_sync"] for item in accounts),
    }


def sync_tradingview_watchlist(
    start_date: str | None = None,
    end_date: str | None = None,
    reset: bool = True,
    backfill: bool = True,
) -> dict[str, Any]:
    preview_before = tradingview_sync_preview()
    codes = preview_before.get("desired_codes") or []
    if not codes:
        return {"success": False, "error": "No TradingView A-share watchlist codes found", "preview": preview_before}

    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    baseline_params = {
        "codes": codes,
        "ema_span": 20,
        "threshold_pct": 3.0,
        "required_crosses": 2,
        "t_lot": 100,
        "initial_lots": 5,
        "max_daily_t": 5,
        "lookback_days": 10,
        "entry_wait_minutes": 0,
        "stop_open_before_close_minutes": 0,
        "execution_adapter": PAPER_ADAPTER,
    }
    baseline = ensure_account(
        codes=codes,
        start_date=start_date,
        end_date=end_date,
        account_name=DEFAULT_ACCOUNT_NAME,
        reset=reset,
        raw_params=baseline_params,
        backfill=backfill,
    )
    optimized = ensure_optimized_account(
        codes=codes,
        start_date=start_date,
        end_date=end_date,
        reset=reset,
        raw_params=baseline_params,
        backfill=backfill,
    )
    win_rate = ensure_win_rate_account(
        codes=codes,
        start_date=start_date,
        end_date=end_date,
        reset=reset,
        raw_params=baseline_params,
        backfill=backfill,
    )
    robust = ensure_robust_account(
        codes=codes,
        start_date=start_date,
        end_date=end_date,
        reset=reset,
        raw_params=baseline_params,
        backfill=backfill,
    )
    return {
        "success": bool(baseline.get("success") and optimized.get("success") and win_rate.get("success") and robust.get("success")),
        "preview_before": preview_before,
        "baseline": baseline,
        "optimized": optimized,
        "win_rate": win_rate,
        "robust": robust,
        "preview_after": tradingview_sync_preview(),
    }


def reset_account_data(account_id: int) -> None:
    conn = _connect()
    conn.execute("DELETE FROM paper_positions WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_trades WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM paper_snapshots WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM ema_t_states WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM ema_t_daily_limits WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM ema_t_cycles WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM ema_t_order_events WHERE account_id = ?", (account_id,))
    conn.commit()
    conn.close()


def ensure_account(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    account_name: str = DEFAULT_ACCOUNT_NAME,
    reset: bool = False,
    initial_cash: float | None = None,
    raw_params: dict[str, Any] | None = None,
    backfill: bool = True,
) -> dict[str, Any]:
    init_ema_t_tables()
    pt.init_paper_tables()
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    params = params_from_dict({**(raw_params or {}), "codes": codes or (raw_params or {}).get("codes")})

    cash_estimate, seed_bars = _estimate_initial_cash(params.codes, start_date, end_date, params)
    account_id = _find_ema_account(account_name)
    created = account_id is None
    if account_id is None:
        account_id = pt.create_account(
            name=account_name,
            initial_cash=float(initial_cash or cash_estimate),
            strategy="ema_t",
            params=json.loads(params_to_json(params)),
            start_date=start_date,
        )
    if reset:
        reset_account_data(account_id)

    conn = _connect()
    if created or reset:
        conn.execute(
            """UPDATE paper_accounts
               SET strategy = 'ema_t', strategy_params = ?, start_date = ?, initial_cash = ?,
                   cash = ?, auto_run = 0, max_positions = ?, position_ratio = 1.0
               WHERE id = ?""",
            (
                params_to_json(params),
                start_date,
                float(initial_cash or cash_estimate),
                float(initial_cash or cash_estimate),
                len(params.codes),
                account_id,
            ),
        )
    else:
        conn.execute(
            """UPDATE paper_accounts
               SET strategy = 'ema_t', strategy_params = ?, start_date = ?,
                   auto_run = 0, max_positions = ?, position_ratio = 1.0
               WHERE id = ?""",
            (params_to_json(params), start_date, len(params.codes), account_id),
        )
    conn.commit()
    conn.close()

    # Seed five lots per stock at the first available 1-minute close from month start.
    seeded = []
    if created or reset or not pt.get_positions(account_id):
        for bar in seed_bars:
            result = pt.buy_stock(
                account_id,
                bar["code"],
                float(bar["close"]),
                params.initial_shares,
                trade_date=bar["date"],
                reason=f"ema_t_initial_{params.initial_lots}_lots",
                trade_time=_trade_time_from_dt(bar["datetime"]),
            )
            seeded.append({"code": bar["code"], "price": bar["close"], "shares": params.initial_shares, **result})

    backfill_result = None
    if backfill:
        backfill_result = run_account_scan(account_id, start_date, end_date, only_new=False)

    return {
        "success": True,
        "account_id": account_id,
        "account_name": account_name,
        "params": json.loads(params_to_json(params)),
        "start_date": start_date,
        "end_date": end_date,
        "initial_cash": float(initial_cash or cash_estimate),
        "seeded": seeded,
        "backfill": backfill_result,
    }


def ensure_optimized_account(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    reset: bool = False,
    initial_cash: float | None = None,
    raw_params: dict[str, Any] | None = None,
    backfill: bool = True,
) -> dict[str, Any]:
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    normalized_codes = normalize_codes(codes or (raw_params or {}).get("codes"))
    base_params = json.loads(params_to_json(params_from_dict({**(raw_params or {}), "codes": normalized_codes})))
    optimization = optimize_strategy(normalized_codes, start_date, end_date, base_params)
    best = optimization.get("best")
    if not best:
        return {"success": False, "error": "No optimized EMA T params found", "optimization": optimization}
    best_params = dict(best["params"])
    result = ensure_account(
        codes=normalized_codes,
        start_date=start_date,
        end_date=end_date,
        account_name=OPTIMIZED_ACCOUNT_NAME,
        reset=reset,
        initial_cash=initial_cash,
        raw_params=best_params,
        backfill=backfill,
    )
    result["optimization"] = {
        "success": optimization.get("success"),
        "best": best,
        "top": optimization.get("results", [])[:5],
    }
    result["baseline_account_name"] = DEFAULT_ACCOUNT_NAME
    result["optimized_account_name"] = OPTIMIZED_ACCOUNT_NAME
    return result


def ensure_win_rate_account(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    reset: bool = False,
    initial_cash: float | None = None,
    raw_params: dict[str, Any] | None = None,
    backfill: bool = True,
) -> dict[str, Any]:
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    normalized_codes = normalize_codes(codes or (raw_params or {}).get("codes"))
    base_params = json.loads(params_to_json(params_from_dict({**(raw_params or {}), "codes": normalized_codes})))
    optimization = optimize_strategy(normalized_codes, start_date, end_date, base_params)
    best = optimization.get("best_win_rate") or optimization.get("best")
    if not best:
        return {"success": False, "error": "No high-win-rate EMA T params found", "optimization": optimization}
    best_params = dict(best["params"])
    result = ensure_account(
        codes=normalized_codes,
        start_date=start_date,
        end_date=end_date,
        account_name=WIN_RATE_ACCOUNT_NAME,
        reset=reset,
        initial_cash=initial_cash,
        raw_params=best_params,
        backfill=backfill,
    )
    result["optimization"] = {
        "success": optimization.get("success"),
        "best": best,
        "best_score": optimization.get("best"),
        "top": optimization.get("results", [])[:5],
    }
    result["baseline_account_name"] = DEFAULT_ACCOUNT_NAME
    result["win_rate_account_name"] = WIN_RATE_ACCOUNT_NAME
    return result


def ensure_robust_account(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    reset: bool = False,
    initial_cash: float | None = None,
    raw_params: dict[str, Any] | None = None,
    backfill: bool = True,
) -> dict[str, Any]:
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    normalized_codes = normalize_codes(codes or (raw_params or {}).get("codes"))
    base_params = json.loads(params_to_json(params_from_dict({**(raw_params or {}), "codes": normalized_codes})))
    report = optimization_report(normalized_codes, start_date, end_date, base_params)
    recommendations = report.get("recommendations") or {}
    best = recommendations.get("active_t") or recommendations.get("robust")
    if not best:
        return {"success": False, "error": "No robust EMA T params found", "optimization_report": report}
    best_params = dict(best["params"])
    result = ensure_account(
        codes=normalized_codes,
        start_date=start_date,
        end_date=end_date,
        account_name=ROBUST_ACCOUNT_NAME,
        reset=reset,
        initial_cash=initial_cash,
        raw_params=best_params,
        backfill=backfill,
    )
    result["optimization_report"] = {
        "success": report.get("success"),
        "best": best,
        "robust": recommendations.get("robust"),
        "active_t": recommendations.get("active_t"),
        "profit": recommendations.get("profit"),
        "win_rate": recommendations.get("win_rate"),
        "notes": report.get("notes"),
    }
    result["baseline_account_name"] = DEFAULT_ACCOUNT_NAME
    result["robust_account_name"] = ROBUST_ACCOUNT_NAME
    return result


def _fees(direction: str, amount: float) -> float:
    commission = max(amount * 0.0003, 5.0)
    stamp = amount * 0.0005 if direction == "sell" else 0.0
    return commission + stamp


def _cycle_net_pnl(cycle: dict[str, Any]) -> float | None:
    if cycle.get("status") != "closed" or cycle.get("close_price") is None:
        return None
    shares = int(cycle.get("shares") or 0)
    open_price = float(cycle.get("open_price") or 0)
    close_price = float(cycle.get("close_price") or 0)
    if shares <= 0 or open_price <= 0 or close_price <= 0:
        return None
    if cycle.get("side") == "high_sell":
        return (open_price - close_price) * shares - _fees("sell", open_price * shares) - _fees("buy", close_price * shares)
    if cycle.get("side") == "low_buy":
        return (close_price - open_price) * shares - _fees("buy", open_price * shares) - _fees("sell", close_price * shares)
    return None


def simulate_strategy(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    raw_params: dict[str, Any] | None = None,
    initial_cash: float | None = None,
    minute_cache: MinuteCache | None = None,
) -> dict[str, Any]:
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    params = params_from_dict({**(raw_params or {}), "codes": codes or (raw_params or {}).get("codes")})
    cache = minute_cache if minute_cache is not None else {}
    cash_estimate, _ = _estimate_initial_cash(params.codes, start_date, end_date, params, cache)
    cash = float(initial_cash or cash_estimate)
    initial_nav = cash
    holdings = {code: 0 for code in params.codes}
    states = {code: _empty_state(0, code) for code in params.codes}
    opened_by_date: dict[str, int] = {}
    latest_prices: dict[str, float] = {}
    open_cycles: dict[str, dict[str, Any]] = {}
    cycles: list[dict[str, Any]] = []
    seed_dates: dict[str, str] = {}

    bars = _bars_for_codes(params.codes, start_date, end_date, params, cache)
    seeded: set[str] = set()
    for bar in bars:
        code = bar["code"]
        price = float(bar["close"])
        latest_prices[code] = price

        if code not in seeded:
            shares = params.initial_shares
            amount = price * shares
            cash -= amount + _fees("buy", amount)
            holdings[code] += shares
            seeded.add(code)
            seed_dates[code] = bar["date"]
            states[code]["last_bar_datetime"] = bar["datetime"]
            continue

        trade_date = bar["date"]
        limit = {
            "opened_cycles": opened_by_date.get(trade_date, 0),
            "completed_cycles": 0,
            "orders": 0,
        }
        state = states[code]
        signal = _evaluate_signal(state, bar, params, limit)

        if signal == "sell_high" and seed_dates.get(code) == trade_date:
            state["high_cross_count"] = 0
            continue

        if signal == "sell_high" and holdings[code] >= params.t_lot:
            amount = price * params.t_lot
            cash += amount - _fees("sell", amount)
            holdings[code] -= params.t_lot
            opened_by_date[trade_date] = opened_by_date.get(trade_date, 0) + 1
            open_cycles[code] = {"side": "high_sell", "price": price, "shares": params.t_lot, "datetime": bar["datetime"]}
            state.update({"phase": "wait_rebuy", "opened_side": "high_sell", "high_cross_count": 0, "low_cross_count": 0})
        elif signal == "buy_low":
            amount = price * params.t_lot
            total = amount + _fees("buy", amount)
            if cash >= total:
                cash -= total
                holdings[code] += params.t_lot
                opened_by_date[trade_date] = opened_by_date.get(trade_date, 0) + 1
                open_cycles[code] = {"side": "low_buy", "price": price, "shares": params.t_lot, "datetime": bar["datetime"]}
                state.update({"phase": "wait_resell", "opened_side": "low_buy", "high_cross_count": 0, "low_cross_count": 0})
        elif signal == "rebuy_avg" and code in open_cycles and open_cycles[code]["side"] == "high_sell":
            cyc = open_cycles.pop(code)
            amount = price * cyc["shares"]
            total = amount + _fees("buy", amount)
            if cash >= total:
                cash -= total
                holdings[code] += cyc["shares"]
                net = (cyc["price"] - price) * cyc["shares"] - _fees("sell", cyc["price"] * cyc["shares"]) - _fees("buy", amount)
                cycles.append({**cyc, "code": code, "close_price": price, "close_datetime": bar["datetime"], "net_pnl": net})
                state.update({"phase": "neutral", "opened_side": None, "high_cross_count": 0, "low_cross_count": 0})
        elif signal == "resell_avg" and seed_dates.get(code) == trade_date:
            continue
        elif signal == "resell_avg" and code in open_cycles and open_cycles[code]["side"] == "low_buy":
            cyc = open_cycles.pop(code)
            if holdings[code] >= cyc["shares"]:
                amount = price * cyc["shares"]
                cash += amount - _fees("sell", amount)
                holdings[code] -= cyc["shares"]
                net = (price - cyc["price"]) * cyc["shares"] - _fees("buy", cyc["price"] * cyc["shares"]) - _fees("sell", amount)
                cycles.append({**cyc, "code": code, "close_price": price, "close_datetime": bar["datetime"], "net_pnl": net})
                state.update({"phase": "neutral", "opened_side": None, "high_cross_count": 0, "low_cross_count": 0})

    market_value = sum(holdings[code] * latest_prices.get(code, 0.0) for code in params.codes)
    nav = cash + market_value
    closed = len(cycles)
    cycle_pnls = [float(item["net_pnl"]) for item in cycles]
    wins = sum(1 for item in cycle_pnls if item > 0)
    total_t_pnl = sum(cycle_pnls)
    gross_profit = sum(item for item in cycle_pnls if item > 0)
    gross_loss = abs(sum(item for item in cycle_pnls if item < 0))
    per_code = _per_code_cycle_summary(params.codes, cycles, open_cycles, holdings, latest_prices)
    return {
        "success": True,
        "params": json.loads(params_to_json(params)),
        "start_date": start_date,
        "end_date": end_date,
        "initial_nav": round(initial_nav, 2),
        "final_nav": round(nav, 2),
        "cash": round(cash, 2),
        "market_value": round(market_value, 2),
        "total_return_pct": round((nav / initial_nav - 1) * 100, 2) if initial_nav else 0,
        "total_t_pnl": round(total_t_pnl, 2),
        "closed_cycles": closed,
        "win_rate": round(wins / closed * 100, 2) if closed else None,
        "avg_t_pnl": round(total_t_pnl / closed, 2) if closed else None,
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss else (None if gross_profit == 0 else 999.0),
        "max_cycle_win": round(max(cycle_pnls), 2) if cycle_pnls else None,
        "max_cycle_loss": round(min(cycle_pnls), 2) if cycle_pnls else None,
        "open_cycles": len(open_cycles),
        "per_code": per_code,
        "cycles": cycles[-50:],
    }


def _per_code_cycle_summary(
    codes: list[str],
    cycles: list[dict[str, Any]],
    open_cycles: dict[str, dict[str, Any]] | None = None,
    holdings: dict[str, int] | None = None,
    latest_prices: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Aggregate completed T cycles by stock code for optimization diagnostics."""
    rows: dict[str, dict[str, Any]] = {
        code: {
            "code": code,
            "closed_cycles": 0,
            "wins": 0,
            "net_pnl": 0.0,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
            "max_cycle_win": None,
            "max_cycle_loss": None,
            "open_cycle": False,
            "open_side": None,
            "holding_shares": int((holdings or {}).get(code, 0)),
            "last_price": round(float((latest_prices or {}).get(code, 0.0)), 3) if (latest_prices or {}).get(code) else None,
        }
        for code in codes
    }
    for cycle in cycles:
        code = str(cycle.get("code") or "")
        if code not in rows:
            continue
        pnl = float(cycle.get("net_pnl") or 0.0)
        row = rows[code]
        row["closed_cycles"] += 1
        row["net_pnl"] += pnl
        if pnl > 0:
            row["wins"] += 1
            row["gross_profit"] += pnl
        elif pnl < 0:
            row["gross_loss"] += abs(pnl)
        row["max_cycle_win"] = pnl if row["max_cycle_win"] is None else max(float(row["max_cycle_win"]), pnl)
        row["max_cycle_loss"] = pnl if row["max_cycle_loss"] is None else min(float(row["max_cycle_loss"]), pnl)

    for code, cycle in (open_cycles or {}).items():
        if code in rows:
            rows[code]["open_cycle"] = True
            rows[code]["open_side"] = cycle.get("side")

    result: list[dict[str, Any]] = []
    for code in codes:
        row = rows[code]
        closed = int(row["closed_cycles"] or 0)
        wins = int(row["wins"] or 0)
        gross_loss = float(row["gross_loss"] or 0.0)
        gross_profit = float(row["gross_profit"] or 0.0)
        row["net_pnl"] = round(float(row["net_pnl"] or 0.0), 2)
        row["gross_profit"] = round(gross_profit, 2)
        row["gross_loss"] = round(gross_loss, 2)
        row["win_rate"] = round(wins / closed * 100, 2) if closed else None
        row["avg_t_pnl"] = round(row["net_pnl"] / closed, 2) if closed else None
        row["profit_factor"] = round(gross_profit / gross_loss, 2) if gross_loss else (None if gross_profit == 0 else 999.0)
        row["max_cycle_win"] = round(float(row["max_cycle_win"]), 2) if row["max_cycle_win"] is not None else None
        row["max_cycle_loss"] = round(float(row["max_cycle_loss"]), 2) if row["max_cycle_loss"] is not None else None
        row["verdict"] = _per_code_verdict(row)
        result.append(row)
    return result


def _per_code_verdict(row: dict[str, Any]) -> str:
    closed = int(row.get("closed_cycles") or 0)
    net_pnl = float(row.get("net_pnl") or 0.0)
    win_rate = row.get("win_rate")
    if closed == 0:
        return "no_trade"
    if closed < 2:
        return "watch"
    if net_pnl < 0:
        return "drag"
    if win_rate is not None and float(win_rate) >= 60 and net_pnl > 0:
        return "leader"
    return "tradeable"


def optimize_strategy(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    base_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    thresholds = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]
    crosses = [1, 2, 3, 4]
    entry_waits = [0, 5, 10]
    stop_open_mins = [0, 10, 20]
    results = []
    minute_cache: MinuteCache = {}
    for threshold in thresholds:
        for required in crosses:
            for entry_wait in entry_waits:
                for stop_open in stop_open_mins:
                    params = {
                        **(base_params or {}),
                        "threshold_pct": threshold,
                        "required_crosses": required,
                        "entry_wait_minutes": entry_wait,
                        "stop_open_before_close_minutes": stop_open,
                    }
                    result = simulate_strategy(codes, start_date, end_date, params, minute_cache=minute_cache)
                    closed = int(result.get("closed_cycles") or 0)
                    win_rate = float(result.get("win_rate") or 0)
                    total_t_pnl = float(result.get("total_t_pnl") or 0)
                    profit_factor = float(result.get("profit_factor") or 0)
                    profit_factor_score = min(profit_factor, 10) * 20 if closed >= 5 else 0
                    score = (
                        total_t_pnl
                        + win_rate * 3
                        + min(closed, 30) * 2
                        + profit_factor_score
                    )
                    if closed < 3:
                        score -= 500
                    elif closed < 5:
                        score -= 200
                    if total_t_pnl < 0:
                        score += total_t_pnl * 0.5
                    results.append({"score": round(score, 2), **result})
    results.sort(key=lambda item: (item["score"], item.get("total_t_pnl", 0), item.get("win_rate") or 0), reverse=True)
    win_rate_candidates = [
        item for item in results
        if int(item.get("closed_cycles") or 0) >= 5 and float(item.get("total_t_pnl") or 0) > 0
    ]
    win_rate_candidates.sort(
        key=lambda item: (
            item.get("win_rate") or 0,
            item.get("total_t_pnl") or 0,
            item.get("profit_factor") or 0,
            item.get("closed_cycles") or 0,
        ),
        reverse=True,
    )
    return {
        "success": True,
        "best": results[0] if results else None,
        "best_win_rate": win_rate_candidates[0] if win_rate_candidates else None,
        "results": results,
    }


def _candidate_key(item: dict[str, Any]) -> tuple[Any, ...]:
    params = item.get("params") or {}
    return (
        params.get("threshold_pct"),
        params.get("required_crosses"),
        params.get("entry_wait_minutes"),
        params.get("stop_open_before_close_minutes"),
    )


def _candidate_brief(item: dict[str, Any]) -> dict[str, Any]:
    params = item.get("params") or {}
    return {
        "params": {
            "threshold_pct": params.get("threshold_pct"),
            "required_crosses": params.get("required_crosses"),
            "entry_wait_minutes": params.get("entry_wait_minutes"),
            "stop_open_before_close_minutes": params.get("stop_open_before_close_minutes"),
            "ema_span": params.get("ema_span"),
            "max_daily_t": params.get("max_daily_t"),
            "t_enabled_codes": params.get("t_enabled_codes"),
        },
        "score": item.get("score"),
        "total_t_pnl": item.get("total_t_pnl"),
        "win_rate": item.get("win_rate"),
        "closed_cycles": item.get("closed_cycles"),
        "avg_t_pnl": item.get("avg_t_pnl"),
        "profit_factor": item.get("profit_factor"),
        "max_cycle_loss": item.get("max_cycle_loss"),
        "open_cycles": item.get("open_cycles"),
    }


def _ranked_unique(items: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    ranked: list[dict[str, Any]] = []
    for item in items:
        key = _candidate_key(item)
        if key in seen:
            continue
        seen.add(key)
        ranked.append(_candidate_brief(item))
        if len(ranked) >= limit:
            break
    return ranked


def _stability_review(
    item: dict[str, Any],
    codes: list[str],
    start_date: str,
    end_date: str,
    minute_cache: MinuteCache,
) -> dict[str, Any]:
    params = dict(item.get("params") or {})
    full_pnl = float(item.get("total_t_pnl") or 0)
    closed = int(item.get("closed_cycles") or 0)
    win_rate = float(item.get("win_rate") or 0)
    profit_factor = float(item.get("profit_factor") or 0)
    avg_t_pnl = float(item.get("avg_t_pnl") or 0)
    max_loss = abs(float(item.get("max_cycle_loss") or 0))
    date_start = datetime.strptime(start_date, "%Y-%m-%d").date()
    date_end = datetime.strptime(end_date, "%Y-%m-%d").date()
    split_date = date_start + (date_end - date_start) / 2
    train_end = split_date.isoformat()
    test_start = (split_date + timedelta(days=1)).isoformat()

    train = simulate_strategy(codes, start_date, train_end, params, minute_cache=minute_cache)
    test = simulate_strategy(codes, test_start, end_date, params, minute_cache=minute_cache)
    train_pnl = float(train.get("total_t_pnl") or 0)
    test_pnl = float(test.get("total_t_pnl") or 0)
    train_closed = int(train.get("closed_cycles") or 0)
    test_closed = int(test.get("closed_cycles") or 0)

    penalties = 0.0
    flags: list[str] = []
    if closed < 5:
        penalties += 250
        flags.append("too_few_cycles")
    if full_pnl <= 0:
        penalties += 500
        flags.append("non_positive_month_pnl")
    if train_closed > 0 and train_pnl <= 0:
        penalties += 200
        flags.append("weak_first_half")
    if test_closed > 0 and test_pnl <= 0:
        penalties += 300
        flags.append("weak_second_half")
    if test_closed == 0:
        penalties += 150
        flags.append("no_second_half_cycles")
    if max_loss > max(80.0, avg_t_pnl * 3 if avg_t_pnl > 0 else 0):
        penalties += 120
        flags.append("large_single_cycle_loss")
    if win_rate < 50:
        penalties += 100
        flags.append("sub_50_win_rate")

    score = (
        full_pnl
        + win_rate * 4
        + min(closed, 35) * 8
        + min(profit_factor, 10) * 35
        + min(train_pnl, test_pnl) * 0.6
        - penalties
    )
    return {
        **_candidate_brief(item),
        "stability_score": round(score, 2),
        "flags": flags,
        "per_code": item.get("per_code") or [],
        "split": {
            "train_start": start_date,
            "train_end": train_end,
            "train_t_pnl": train.get("total_t_pnl"),
            "train_closed_cycles": train_closed,
            "train_win_rate": train.get("win_rate"),
            "test_start": test_start,
            "test_end": end_date,
            "test_t_pnl": test.get("total_t_pnl"),
            "test_closed_cycles": test_closed,
            "test_win_rate": test.get("win_rate"),
        },
    }


def _per_code_diagnostics(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if not item:
        return None
    rows = [dict(row) for row in item.get("per_code") or []]
    if not rows:
        return None
    leaders = sorted(
        [row for row in rows if row.get("verdict") in {"leader", "tradeable"} and float(row.get("net_pnl") or 0) > 0],
        key=lambda row: (float(row.get("net_pnl") or 0), int(row.get("closed_cycles") or 0), float(row.get("win_rate") or 0)),
        reverse=True,
    )
    drags = sorted(
        [row for row in rows if row.get("verdict") == "drag" or float(row.get("net_pnl") or 0) < 0],
        key=lambda row: (float(row.get("net_pnl") or 0), -int(row.get("closed_cycles") or 0)),
    )
    watch = [
        row for row in rows
        if row.get("verdict") in {"watch", "no_trade"} or bool(row.get("open_cycle"))
    ]
    traded = [row for row in rows if int(row.get("closed_cycles") or 0) > 0]
    return {
        "items": rows,
        "leaders": leaders[:5],
        "drags": drags[:5],
        "watch": watch[:5],
        "summary": {
            "codes": len(rows),
            "traded_codes": len(traded),
            "positive_codes": sum(1 for row in rows if float(row.get("net_pnl") or 0) > 0),
            "negative_codes": sum(1 for row in rows if float(row.get("net_pnl") or 0) < 0),
            "open_cycle_codes": sum(1 for row in rows if row.get("open_cycle")),
            "net_pnl": round(sum(float(row.get("net_pnl") or 0) for row in rows), 2),
        },
    }


def _active_t_codes_from_diagnostics(diagnostics: dict[str, Any] | None, all_codes: list[str]) -> list[str]:
    if not diagnostics:
        return all_codes.copy()
    active: list[str] = []
    for row in diagnostics.get("items") or []:
        code = str(row.get("code") or "")
        if code not in all_codes:
            continue
        verdict = row.get("verdict")
        net_pnl = float(row.get("net_pnl") or 0.0)
        if verdict in {"drag", "no_trade"}:
            continue
        if net_pnl < 0:
            continue
        active.append(code)
    return active or all_codes.copy()


def _active_t_recommendation(
    robust_pick: dict[str, Any] | None,
    robust_diagnostics: dict[str, Any] | None,
    codes: list[str],
    start_date: str,
    end_date: str,
    minute_cache: MinuteCache,
) -> dict[str, Any] | None:
    if not robust_pick:
        return None
    active_codes = _active_t_codes_from_diagnostics(robust_diagnostics, codes)
    excluded_codes = [code for code in codes if code not in active_codes]
    params = {**(robust_pick.get("params") or {}), "codes": codes, "t_enabled_codes": active_codes}
    result = simulate_strategy(codes, start_date, end_date, params, minute_cache=minute_cache)
    return {
        **_candidate_brief({**result, "score": robust_pick.get("score"), "stability_score": robust_pick.get("stability_score")}),
        "stability_score": robust_pick.get("stability_score"),
        "source": "robust_per_code_filter",
        "t_enabled_codes": active_codes,
        "excluded_codes": excluded_codes,
        "per_code": result.get("per_code") or [],
    }


def optimization_report(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    base_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    watchlist = discover_tradingview_a_share_watchlist()
    normalized_codes = normalize_codes(codes or (base_params or {}).get("codes") or watchlist.get("codes"))
    start_date = start_date or month_start()
    end_date = end_date or market_today().isoformat()
    base = json.loads(params_to_json(params_from_dict({**(base_params or {}), "codes": normalized_codes})))
    minute_cache: MinuteCache = {}
    baseline = simulate_strategy(normalized_codes, start_date, end_date, base, minute_cache=minute_cache)
    optimization = optimize_strategy(normalized_codes, start_date, end_date, base)
    results = list(optimization.get("results") or [])
    profitable = [item for item in results if float(item.get("total_t_pnl") or 0) > 0]
    enough_cycles = [item for item in results if int(item.get("closed_cycles") or 0) >= 5]
    profit_rank = _ranked_unique(
        sorted(results, key=lambda item: (item.get("total_t_pnl") or 0, item.get("win_rate") or 0, item.get("closed_cycles") or 0), reverse=True)
    )
    profit_best_raw = next(
        iter(sorted(results, key=lambda item: (item.get("total_t_pnl") or 0, item.get("win_rate") or 0, item.get("closed_cycles") or 0), reverse=True)),
        None,
    )
    win_rate_raw_candidates = sorted(
        [item for item in profitable if int(item.get("closed_cycles") or 0) >= 5],
        key=lambda item: (item.get("win_rate") or 0, item.get("total_t_pnl") or 0, item.get("profit_factor") or 0),
        reverse=True,
    )
    win_rate_rank = _ranked_unique(
        win_rate_raw_candidates
    )
    stable_pool = enough_cycles[:20]
    stable_candidates = [_stability_review(item, normalized_codes, start_date, end_date, minute_cache) for item in stable_pool]
    stable_candidates.sort(
        key=lambda item: (item.get("stability_score") or 0, item.get("total_t_pnl") or 0, item.get("win_rate") or 0),
        reverse=True,
    )

    recommendations = {
        "baseline": _candidate_brief({**baseline, "score": None}),
        "profit": profit_rank[0] if profit_rank else None,
        "win_rate": win_rate_rank[0] if win_rate_rank else None,
        "robust": stable_candidates[0] if stable_candidates else None,
    }
    robust_diagnostics = _per_code_diagnostics(recommendations["robust"])
    active_t = _active_t_recommendation(
        recommendations["robust"],
        robust_diagnostics,
        normalized_codes,
        start_date,
        end_date,
        minute_cache,
    )
    recommendations["active_t"] = active_t
    per_code_diagnostics = {
        "baseline": _per_code_diagnostics(baseline),
        "profit": _per_code_diagnostics(profit_best_raw),
        "win_rate": _per_code_diagnostics(win_rate_raw_candidates[0] if win_rate_raw_candidates else None),
        "robust": robust_diagnostics,
        "active_t": _per_code_diagnostics(active_t),
    }
    notes: list[str] = []
    if recommendations["robust"]:
        robust = recommendations["robust"]
        notes.append(
            "Robust pick favors positive month P&L, enough cycles, win rate, profit factor, and first/second half consistency."
        )
        if robust.get("flags"):
            notes.append("Robust pick still has flags: " + ", ".join(str(flag) for flag in robust["flags"]))
        robust_drags = ((robust_diagnostics or {}).get("drags") or [])[:3]
        if robust_drags:
            notes.append("Robust pick drag stocks: " + ", ".join(str(row.get("code")) for row in robust_drags))
    if active_t and active_t.get("excluded_codes"):
        notes.append("Active-T filter excludes: " + ", ".join(str(code) for code in active_t["excluded_codes"]))
    if not win_rate_rank:
        notes.append("No positive-P&L candidate with at least 5 closed cycles was available for win-rate ranking.")

    return {
        "success": True,
        "generated_at": _now_iso(),
        "codes": normalized_codes,
        "start_date": start_date,
        "end_date": end_date,
        "watchlist": watchlist,
        "search_space": {
            "threshold_pct": [1.5, 2.0, 2.5, 3.0, 3.5, 4.0],
            "required_crosses": [1, 2, 3, 4],
            "entry_wait_minutes": [0, 5, 10],
            "stop_open_before_close_minutes": [0, 10, 20],
            "candidate_count": len(results),
        },
        "baseline": baseline,
        "recommendations": recommendations,
        "rankings": {
            "score": _ranked_unique(results),
            "profit": profit_rank,
            "win_rate": win_rate_rank,
            "robust": stable_candidates[:8],
        },
        "per_code_diagnostics": per_code_diagnostics,
        "notes": notes,
    }


def account_status(account_id: int) -> dict[str, Any]:
    init_ema_t_tables()
    account = pt.get_account(account_id)
    if not account:
        return {"success": False, "error": "Account not found"}
    params = params_from_dict(json.loads(account["strategy_params"] or "{}"))

    conn = _connect(row_factory=True)
    states = [dict(row) for row in conn.execute("SELECT * FROM ema_t_states WHERE account_id = ? ORDER BY code", (account_id,))]
    today = market_today().isoformat()
    daily_limit = _load_limit(conn, account_id, today)
    cycle_rows = [dict(row) for row in conn.execute(
        "SELECT * FROM ema_t_cycles WHERE account_id = ? ORDER BY id DESC LIMIT 30",
        (account_id,),
    )]
    all_cycle_rows = [dict(row) for row in conn.execute(
        "SELECT * FROM ema_t_cycles WHERE account_id = ?",
        (account_id,),
    )]
    order_events = [dict(row) for row in conn.execute(
        """SELECT id, account_id, code, signal, direction, shares, price,
                  trade_datetime, ema, upper, lower, phase_before, phase_after,
                  status, adapter, client_order_id, reason, error, response_json, cycle_id,
                  created_at
           FROM ema_t_order_events
           WHERE account_id = ?
           ORDER BY id DESC
           LIMIT 50""",
        (account_id,),
    )]
    summary = conn.execute(
        """SELECT COUNT(*) AS n,
                  SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed_n,
                  SUM(CASE WHEN gross_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                  COALESCE(SUM(CASE WHEN status = 'closed' THEN gross_pnl ELSE 0 END), 0) AS gross_pnl
           FROM ema_t_cycles WHERE account_id = ?""",
        (account_id,),
    ).fetchone()
    conn.close()

    positions = pt.get_positions(account_id)
    trades = pt.get_trades(account_id, 30)
    closed_n = int(summary["closed_n"] or 0)
    wins = int(summary["wins"] or 0)
    for cycle in cycle_rows:
        net_pnl = _cycle_net_pnl(cycle)
        cycle["net_pnl"] = round(net_pnl, 2) if net_pnl is not None else None
    net_pnls = [pnl for pnl in (_cycle_net_pnl(cycle) for cycle in all_cycle_rows) if pnl is not None]
    net_wins = sum(1 for pnl in net_pnls if pnl > 0)
    net_pnl_total = sum(net_pnls)
    return {
        "success": True,
        "account": account,
        "params": json.loads(params_to_json(params)),
        "positions": positions,
        "states": states,
        "today_limit": daily_limit,
        "cycle_summary": {
            "total": int(summary["n"] or 0),
            "closed": closed_n,
            "wins": wins,
            "win_rate": round(wins / closed_n * 100, 2) if closed_n else None,
            "gross_pnl": round(float(summary["gross_pnl"] or 0), 2),
            "net_wins": net_wins,
            "net_win_rate": round(net_wins / len(net_pnls) * 100, 2) if net_pnls else None,
            "net_pnl": round(net_pnl_total, 2),
        },
        "cycles": cycle_rows,
        "order_events": order_events,
        "trades": trades,
    }


def _compact_account_status(status: dict[str, Any]) -> dict[str, Any]:
    if not status.get("success"):
        return status
    return {
        "success": True,
        "account": status.get("account"),
        "params": status.get("params"),
        "positions": status.get("positions") or [],
        "states": status.get("states") or [],
        "today_limit": status.get("today_limit") or {},
        "cycle_summary": status.get("cycle_summary") or {},
        "detail_mode": "compact",
    }
