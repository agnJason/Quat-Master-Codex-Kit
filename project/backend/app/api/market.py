"""Market data API endpoints."""

from datetime import date, timedelta
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
import json
import sqlite3
import pandas as pd
import numpy as np

from app.core.config import DATA_DIR

router = APIRouter(prefix="/api/market", tags=["market"])

_update_lock = False


@router.post("/update-now")
def trigger_update():
    """Manually trigger daily data + index update. Non-blocking."""
    global _update_lock
    if _update_lock:
        return {"success": False, "message": "Update already in progress"}

    import threading

    def _do_update():
        global _update_lock
        _update_lock = True
        try:
            import subprocess, sys
            from app.core.config import BASE_DIR
            # Update indices first (fast)
            _update_indices_now()
            # Update daily K-line (slow)
            subprocess.run(
                [sys.executable, "-m", "scripts.update_daily"],
                cwd=str(BASE_DIR), capture_output=True, timeout=1800
            )
        finally:
            _update_lock = False

    threading.Thread(target=_do_update, daemon=True).start()
    return {"success": True, "message": "Update started in background"}


def _update_indices_now():
    """Update index_daily table with latest data from Tencent."""
    import requests as req
    import json
    import time as _time

    session = req.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    indices = {
        "000001": "sh000001", "399001": "sz399001", "399006": "sz399006",
        "000300": "sh000300", "000016": "sh000016", "000905": "sh000905",
    }

    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    for code, tc_code in indices.items():
        try:
            url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
            params = {"_var": f"kline_{tc_code}", "param": f"{tc_code},day,,,10,qfq"}
            resp = session.get(url, params=params, timeout=5)
            text = resp.text.split("=", 1)[1] if "=" in resp.text else ""
            data = json.loads(text)
            stock_data = data.get("data", {}).get(tc_code, {})
            klines = stock_data.get("qfqday") or stock_data.get("day", [])

            for k in klines:
                if len(k) >= 6:
                    trade_date = k[0]
                    existing = conn.execute(
                        "SELECT 1 FROM index_daily WHERE code=? AND trade_date=?", (code, trade_date)
                    ).fetchone()
                    if not existing:
                        conn.execute(
                            "INSERT INTO index_daily (code, trade_date, open, close, high, low, volume, amount) VALUES (?,?,?,?,?,?,?,0)",
                            (code, trade_date, float(k[1]), float(k[2]), float(k[3]), float(k[4]), int(float(k[5])))
                        )
        except Exception:
            pass
        _time.sleep(0.2)

    conn.commit()
    conn.close()


def _get_conn():
    return sqlite3.connect(DATA_DIR / "quat_master.db")


@router.get("/stocks")
def list_stocks(
    market: Optional[str] = None,
    industry: Optional[str] = None,
    active_only: bool = True,
):
    """List all stocks with optional filters."""
    conn = _get_conn()
    query = "SELECT * FROM stocks WHERE 1=1"
    params = []
    if active_only:
        query += " AND is_active = 1"
    if market:
        query += " AND market = ?"
        params.append(market)
    if industry:
        query += " AND industry LIKE ?"
        params.append(f"%{industry}%")

    df = pd.read_sql(query, conn, params=params)
    conn.close()
    return df.to_dict(orient="records")


@router.get("/kline/{code}")
def get_kline(
    code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(default=250, le=1000),
):
    """Get daily K-line for a stock."""
    conn = _get_conn()
    query = "SELECT trade_date, open, high, low, close, volume, amount, pct_chg FROM daily_bars WHERE code = ?"
    params = [code]

    if start_date:
        query += " AND trade_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND trade_date <= ?"
        params.append(end_date)

    query += " ORDER BY trade_date DESC LIMIT ?"
    params.append(limit)

    df = pd.read_sql(query, conn, params=params)
    conn.close()
    return df.to_dict(orient="records")


@router.get("/index/{code}")
def get_index(code: str, limit: int = Query(default=250, le=1000)):
    """Get index daily data."""
    conn = _get_conn()
    df = pd.read_sql(
        "SELECT * FROM index_daily WHERE code = ? ORDER BY trade_date DESC LIMIT ?",
        conn, params=[code, limit]
    )
    conn.close()
    return df.to_dict(orient="records")


@router.get("/north-flow")
def get_north_flow(days: int = Query(default=60, le=500)):
    """Get northbound capital flow."""
    conn = _get_conn()
    df = pd.read_sql(
        "SELECT * FROM north_flow ORDER BY trade_date DESC LIMIT ?",
        conn, params=[days]
    )
    conn.close()
    return df.to_dict(orient="records")


@router.get("/overview")
def market_overview():
    """Get market overview: index status, advance/decline, etc."""
    conn = _get_conn()

    # Latest trading date
    latest = pd.read_sql(
        "SELECT MAX(trade_date) as d FROM daily_bars", conn
    ).iloc[0]["d"]

    # Advance/decline count
    stats = pd.read_sql(
        """SELECT
            COUNT(*) as total,
            SUM(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) as advance,
            SUM(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) as decline,
            SUM(CASE WHEN pct_chg = 0 THEN 1 ELSE 0 END) as flat,
            AVG(pct_chg) as avg_chg
        FROM daily_bars WHERE trade_date = ?""",
        conn, params=[latest]
    )

    conn.close()
    result = stats.to_dict(orient="records")[0] if not stats.empty else {}
    result["trade_date"] = latest
    return result


@router.get("/indices")
def get_indices_summary():
    """Get latest index data - tries realtime first, falls back to DB."""
    import requests as req
    import time as _time

    index_map = {
        "000001": ("sh000001", "上证指数"),
        "399001": ("sz399001", "深证成指"),
        "399006": ("sz399006", "创业板指"),
        "000300": ("sh000300", "沪深300"),
        "000016": ("sh000016", "上证50"),
        "000905": ("sh000905", "中证500"),
    }

    # Try realtime from Tencent
    try:
        tc_codes = [v[0] for v in index_map.values()]
        url = f"https://qt.gtimg.cn/q={','.join(tc_codes)}"
        session = req.Session()
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        resp = session.get(url, timeout=5)

        results = []
        for line in resp.text.strip().split("\n"):
            if "~" not in line:
                continue
            parts = line.split("~")
            if len(parts) < 50:
                continue
            tc_code = parts[2]
            # Find our code
            for code, (tc, name) in index_map.items():
                if tc.endswith(tc_code) or tc_code == code:
                    current = float(parts[3]) if parts[3] else 0
                    prev_close = float(parts[4]) if parts[4] else 0
                    pct_chg = (current / prev_close - 1) * 100 if prev_close else 0
                    results.append({
                        "code": code,
                        "name": name,
                        "close": round(current, 2),
                        "open": round(float(parts[5]), 2) if parts[5] else 0,
                        "high": round(float(parts[33]), 2) if parts[33] else 0,
                        "low": round(float(parts[34]), 2) if parts[34] else 0,
                        "pct_chg": round(pct_chg, 2),
                        "volume": int(float(parts[6])) if parts[6] else 0,
                        "trade_date": parts[30][:8] if parts[30] else "",
                    })
                    break

        if results:
            return results
    except Exception:
        pass

    # Fallback: DB
    conn = _get_conn()
    results = []
    for code, (_, name) in index_map.items():
        df = pd.read_sql(
            "SELECT trade_date, open, high, low, close, volume FROM index_daily "
            "WHERE code = ? ORDER BY trade_date DESC LIMIT 2",
            conn, params=[code]
        )
        if len(df) >= 2:
            latest = df.iloc[0]
            prev = df.iloc[1]
            pct_chg = (latest["close"] / prev["close"] - 1) * 100
            results.append({
                "code": code,
                "name": name,
                "close": round(float(latest["close"]), 2),
                "open": round(float(latest["open"]), 2),
                "high": round(float(latest["high"]), 2),
                "low": round(float(latest["low"]), 2),
                "pct_chg": round(float(pct_chg), 2),
                "volume": int(latest["volume"]),
                "trade_date": str(latest["trade_date"]),
            })
    conn.close()
    return results


def _safe_float(value, default=0.0):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _clean_number(value, digits: Optional[int] = 2, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not np.isfinite(number):
        return default
    return round(number, digits) if digits is not None else number


def _parse_jsonp_payload(text: str) -> dict:
    payload = text.strip()
    if "=" in payload:
        payload = payload.split("=", 1)[1]
    payload = payload.rstrip(";").strip()
    return json.loads(payload) if payload else {}


def _tencent_stock_code(code: str) -> tuple[str, str]:
    stock_code = "".join(ch for ch in code if ch.isdigit())[:6]
    if len(stock_code) != 6:
        raise HTTPException(status_code=400, detail="Stock code must be 6 digits")
    prefix = "sh" if stock_code.startswith(("6", "9")) else "sz"
    return stock_code, f"{prefix}{stock_code}"


def _format_trade_date(raw_date: str) -> str:
    digits = "".join(ch for ch in str(raw_date or "") if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return date.today().isoformat()


def _format_intraday_time(raw_time: str) -> Optional[str]:
    digits = "".join(ch for ch in str(raw_time or "") if ch.isdigit())
    if len(digits) >= 4:
        hhmm = digits[-4:]
        return f"{hhmm[:2]}:{hhmm[2:4]}"
    return None


def _extract_intraday_payload(payload: dict, tc_code: str) -> tuple[list[str], str, float]:
    stock_data = payload.get("data", {}).get(tc_code, {})
    data_node = stock_data.get("data")
    prev_close = _safe_float(stock_data.get("prec"))
    trade_date = stock_data.get("date") or ""

    if isinstance(data_node, dict):
        rows = data_node.get("data", [])
        trade_date = data_node.get("date") or trade_date
        prev_close = _safe_float(data_node.get("prec"), prev_close)
        return rows if isinstance(rows, list) else [], str(trade_date or ""), prev_close

    if isinstance(data_node, list):
        # day/query returns recent days; prefer the newest item that has minute rows.
        for item in data_node:
            if not isinstance(item, dict):
                continue
            rows = item.get("data", [])
            if rows:
                return rows, str(item.get("date") or trade_date or ""), _safe_float(item.get("prec"), prev_close)

    return [], str(trade_date or ""), prev_close


def _normalize_intraday_points(rows: list[str], trade_date: str, limit: int) -> list[dict]:
    normalized_date = _format_trade_date(trade_date)
    points = []
    price_sum = 0.0
    price_count = 0

    for raw in rows:
        parts = str(raw).split()
        if len(parts) < 2:
            continue

        item_time = _format_intraday_time(parts[0])
        price = _safe_float(parts[1])
        if not item_time or price <= 0:
            continue

        volume = _safe_float(parts[2]) if len(parts) >= 3 else 0.0
        amount = _safe_float(parts[3]) if len(parts) >= 4 else 0.0
        price_count += 1
        price_sum += price

        if volume > 0 and amount > 0:
            avg_price = amount / volume / 100
        else:
            avg_price = price_sum / price_count

        points.append(
            {
                "date": normalized_date,
                "time": item_time,
                "datetime": f"{normalized_date} {item_time}:00",
                "price": round(price, 2),
                "avg_price": round(avg_price, 2),
                "volume": int(volume) if volume > 0 else 0,
                "amount": round(amount, 2) if amount > 0 else 0,
            }
        )

    return points[-limit:] if limit and limit < len(points) else points


def _latest_trade_dates(conn, limit: int = 25) -> list[str]:
    df = pd.read_sql(
        "SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date DESC LIMIT ?",
        conn,
        params=[limit],
    )
    return [str(item) for item in df["trade_date"].tolist()]


def _hotspot_stage(heat_score: float, trend_score: float, persistence_score: float, avg_chg: float) -> str:
    if heat_score >= 75 and avg_chg >= 1.5:
        return "爆发"
    if persistence_score >= 60:
        return "延续"
    if trend_score >= 55:
        return "趋势"
    if avg_chg < 0:
        return "退潮"
    return "观察"


def _query_hotspot_news(conn, topic: str, limit: int = 3) -> list[dict]:
    keyword = f"%{topic}%"
    df = pd.read_sql(
        """
        SELECT title, summary, source, publish_time, url
        FROM news_articles
        WHERE title LIKE ? OR COALESCE(summary, '') LIKE ? OR COALESCE(tags, '') LIKE ?
        ORDER BY publish_time DESC
        LIMIT ?
        """,
        conn,
        params=[keyword, keyword, keyword, limit],
    )
    return df.to_dict(orient="records")


def _load_hotspot_frames(conn, dates: list[str]) -> tuple[pd.DataFrame, Optional[str]]:
    if not dates:
        return pd.DataFrame(), None
    placeholders = ",".join(["?"] * len(dates))
    bars = pd.read_sql(
        f"""
        SELECT
            ss.sector,
            d.code,
            COALESCE(s.name, d.code) AS name,
            d.trade_date,
            d.close,
            d.high,
            d.low,
            d.pct_chg,
            d.volume,
            d.amount
        FROM daily_bars d
        JOIN stock_sectors ss ON d.code = ss.code
        LEFT JOIN stocks s ON d.code = s.code
        WHERE d.trade_date IN ({placeholders})
          AND d.close > 0
        """,
        conn,
        params=dates,
    )
    latest = max(dates) if dates else None
    return bars, latest


def _compute_hotspot_rankings(conn, top: int = 12) -> tuple[list[dict], pd.DataFrame, Optional[str]]:
    dates = _latest_trade_dates(conn, 25)
    bars, latest = _load_hotspot_frames(conn, dates)
    if bars.empty or not latest:
        return [], bars, latest

    bars["liquidity_proxy"] = bars["amount"].fillna(0)
    zero_amount = bars["liquidity_proxy"].abs() < 1e-9
    bars.loc[zero_amount, "liquidity_proxy"] = bars.loc[zero_amount, "close"] * bars.loc[zero_amount, "volume"].fillna(0)

    latest_df = bars[bars["trade_date"] == latest].copy()
    first = (
        bars.sort_values("trade_date")
        .groupby(["sector", "code"], as_index=False)
        .first()[["sector", "code", "close"]]
        .rename(columns={"close": "first_close"})
    )
    stock_latest = latest_df.merge(first, on=["sector", "code"], how="left")
    stock_latest["ret20"] = stock_latest["close"] / stock_latest["first_close"] - 1
    stock_latest["is_up"] = stock_latest["pct_chg"] > 0
    stock_latest["is_active"] = stock_latest["pct_chg"] >= 3
    stock_latest["stock_score"] = (
        stock_latest["pct_chg"].fillna(0).clip(lower=-8, upper=10) * 5
        + stock_latest["ret20"].fillna(0).clip(lower=-0.3, upper=1.2) * 60
    )

    sector = (
        stock_latest.groupby("sector")
        .agg(
            stock_count=("code", "nunique"),
            avg_chg=("pct_chg", "mean"),
            advance_ratio=("is_up", "mean"),
            observations=("is_active", "sum"),
            trend_raw=("ret20", "mean"),
            liquidity=("liquidity_proxy", "sum"),
        )
        .reset_index()
    )

    daily = bars.groupby(["sector", "trade_date"], as_index=False).agg(avg_chg_day=("pct_chg", "mean"))
    last5 = sorted(dates[:5])
    persistence = (
        daily[daily["trade_date"].isin(last5)]
        .groupby("sector")
        .agg(
            positive_days=("avg_chg_day", lambda x: int((x > 0).sum())),
            avg_chg_5d=("avg_chg_day", "mean"),
        )
        .reset_index()
    )
    sector = sector.merge(persistence, on="sector", how="left")

    sector["heat_score"] = np.clip(
        sector["avg_chg"].clip(lower=0) * 10
        + sector["advance_ratio"].fillna(0) * 25
        + sector["observations"].fillna(0) / np.sqrt(sector["stock_count"].clip(lower=1)) * 8
        + np.log1p(sector["liquidity"].fillna(0)) / 25,
        1,
        99,
    )
    sector["trend_score"] = np.clip((sector["trend_raw"].fillna(0) + 0.2) * 180, 1, 99)
    sector["persistence_score"] = np.clip(
        sector["positive_days"].fillna(0) / 5 * 70 + sector["avg_chg_5d"].fillna(0).clip(lower=0) * 5,
        1,
        99,
    )
    sector["score"] = sector["heat_score"] * 0.45 + sector["trend_score"] * 0.35 + sector["persistence_score"] * 0.20
    sector = sector.sort_values("score", ascending=False).reset_index(drop=True)

    rankings = []
    for idx, row in sector.head(max(1, min(top, 50))).iterrows():
        topic = str(row["sector"])
        leaders = (
            stock_latest[stock_latest["sector"] == topic]
            .sort_values("stock_score", ascending=False)
            .head(3)["name"]
            .dropna()
            .astype(str)
            .tolist()
        )
        heat = float(row["heat_score"])
        trend = float(row["trend_score"])
        persistence_score = float(row["persistence_score"])
        avg_chg = float(row["avg_chg"] or 0)
        rankings.append(
            {
                "topic": topic,
                "name": topic,
                "theme_group": "本地行业/题材",
                "source": "quat_master_local_sector_heat",
                "rank": idx + 1,
                "change_pct": _clean_number(avg_chg),
                "heat_score": _clean_number(heat),
                "trend_score": _clean_number(trend),
                "persistence_score": _clean_number(persistence_score),
                "observations": int(row["observations"] or 0),
                "state": _hotspot_stage(heat, trend, persistence_score, avg_chg),
                "stage": _hotspot_stage(heat, trend, persistence_score, avg_chg),
                "sample_stock_count": int(row["stock_count"] or 0),
                "leaders": leaders,
            }
        )
    return rankings, stock_latest, latest


def _build_hotspot_detail(conn, topic: str, stock_latest: Optional[pd.DataFrame] = None, latest: Optional[str] = None) -> dict:
    topic = topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="Hotspot topic is required")
    if stock_latest is None or stock_latest.empty or latest is None:
        _, stock_latest, latest = _compute_hotspot_rankings(conn, top=50)

    rows = stock_latest[stock_latest["sector"] == topic].copy() if stock_latest is not None else pd.DataFrame()
    if rows.empty:
        raise HTTPException(status_code=404, detail=f"Hotspot topic not found: {topic}")

    avg_chg = float(rows["pct_chg"].mean())
    advance_ratio = float((rows["pct_chg"] > 0).mean())
    observations = int((rows["pct_chg"] >= 3).sum())
    trend_raw = float(rows["ret20"].mean()) if rows["ret20"].notna().any() else 0.0
    heat_score = float(np.clip(max(avg_chg, 0) * 10 + advance_ratio * 25 + observations / np.sqrt(max(len(rows), 1)) * 8, 1, 99))
    trend_score = float(np.clip((trend_raw + 0.2) * 180, 1, 99))
    persistence_score = 50.0 if avg_chg > 0 else 25.0
    stage = _hotspot_stage(heat_score, trend_score, persistence_score, avg_chg)

    stocks = []
    for _, row in rows.sort_values("stock_score", ascending=False).head(12).iterrows():
        stocks.append(
            {
                "code": str(row["code"]),
                "name": str(row["name"]),
                "role": "活跃龙头" if len(stocks) < 3 else "概念股",
                "change_pct": _clean_number(row["pct_chg"]),
                "ret20": _clean_number(row["ret20"] * 100 if pd.notna(row["ret20"]) else None),
                "hot_stock_score": _clean_number(row["stock_score"]),
                "price": _clean_number(row["close"]),
            }
        )

    news = _query_hotspot_news(conn, topic, 3)
    route = [
        {
            "title": "当日发酵",
            "description": (
                f"{topic} 最新均涨 {avg_chg:+.2f}%，上涨占比 {advance_ratio * 100:.0f}%，"
                f"{observations} 只成分股涨幅超过 3%。"
            ),
            "source": "local_daily_bars",
            "date": latest,
            "published_at": latest,
        },
        {
            "title": "趋势跟踪",
            "description": f"近 20 个交易日板块平均收益 {trend_raw * 100:+.2f}%，当前阶段判断为{stage}。",
            "source": "local_sector_model",
            "date": latest,
            "published_at": latest,
        },
    ]
    for item in news:
        route.append(
            {
                "title": str(item.get("title") or "消息催化"),
                "description": str(item.get("summary") or item.get("title") or "")[:160],
                "source": str(item.get("source") or "news"),
                "date": str(item.get("publish_time") or "")[:10],
                "published_at": str(item.get("publish_time") or ""),
                "url": item.get("url"),
            }
        )

    leaders_text = "、".join(stock["name"] for stock in stocks[:3]) or "暂无"
    source_errors = [] if news else ["local_news_empty"]
    return {
        "enabled": True,
        "provider": "local_sqlite",
        "topic": topic,
        "name": topic,
        "canonical_topic": topic,
        "aliases": [],
        "summary": f"{topic} 当前热度 {heat_score:.0f}，阶段 {stage}，核心股 {leaders_text}。",
        "summary_detail": {
            "change_pct": _clean_number(avg_chg),
            "advance_ratio": _clean_number(advance_ratio * 100),
            "observations": observations,
            "heat_score": _clean_number(heat_score),
            "trend_score": _clean_number(trend_score),
            "persistence_score": _clean_number(persistence_score),
            "stage": stage,
            "trade_date": latest,
        },
        "route": route,
        "timeline": route,
        "stocks": stocks,
        "stock_count": len(stocks),
        "source_errors": source_errors,
        "quality_status": "local_sector_model",
        "missing_fields": [],
        "fallback_used": False,
        "stale": False,
        "stale_age_hours": None,
    }


@router.get("/intraday/{code}")
def get_intraday_line(
    code: str,
    limit: int = Query(default=260, ge=30, le=330),
):
    """Get today's intraday minute line and VWAP-like average line from Tencent."""
    import requests as req

    stock_code, tc_code = _tencent_stock_code(code)

    conn = _get_conn()
    name_row = pd.read_sql("SELECT name FROM stocks WHERE code = ? LIMIT 1", conn, params=[stock_code])
    fallback_row = pd.read_sql(
        """SELECT trade_date, close
           FROM daily_bars
           WHERE code = ?
           ORDER BY trade_date DESC
           LIMIT 1""",
        conn,
        params=[stock_code],
    )
    conn.close()

    stock_name = str(name_row.iloc[0]["name"]) if not name_row.empty else stock_code

    try:
        session = req.Session()
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        resp = session.get(
            "https://web.ifzq.gtimg.cn/appstock/app/minute/query",
            params={"_var": f"minute_data_{tc_code}", "code": tc_code},
            timeout=5,
        )
        payload = _parse_jsonp_payload(resp.text)
        rows, trade_date, prev_close = _extract_intraday_payload(payload, tc_code)
        points = _normalize_intraday_points(rows, trade_date, limit)

        if points:
            return {
                "code": stock_code,
                "name": stock_name,
                "trade_date": points[-1]["date"],
                "prev_close": round(prev_close, 2) if prev_close > 0 else None,
                "source": "tencent_minute",
                "count": len(points),
                "points": points,
            }
    except Exception:
        pass

    if not fallback_row.empty:
        latest = fallback_row.iloc[0]
        fallback_date = str(latest["trade_date"])
        close = round(float(latest["close"]), 2)
        return {
            "code": stock_code,
            "name": stock_name,
            "trade_date": fallback_date,
            "prev_close": close,
            "source": "db_fallback",
            "count": 1,
            "message": "Tencent intraday line unavailable; using latest daily close only.",
            "points": [
                {
                    "date": fallback_date,
                    "time": "15:00",
                    "datetime": f"{fallback_date} 15:00:00",
                    "price": close,
                    "avg_price": close,
                    "volume": 0,
                    "amount": 0,
                }
            ],
        }

    return {
        "code": stock_code,
        "name": stock_name,
        "trade_date": date.today().isoformat(),
        "source": "missing",
        "count": 0,
        "message": "No intraday or daily fallback data available.",
        "points": [],
    }


@router.get("/realtime")
def get_realtime_quotes(codes: str = Query(..., description="Comma-separated stock codes, max 5")):
    """Get realtime quotes for up to 5 stocks, with DB fallback."""
    import requests as req

    requested = []
    for raw in codes.split(","):
        code = raw.strip()
        if code and code not in requested:
            requested.append(code)

    if not requested:
        return []
    if len(requested) > 5:
        raise HTTPException(status_code=400, detail="Realtime watchlist supports at most 5 stocks")

    conn = _get_conn()
    names = pd.read_sql(
        f"SELECT code, name FROM stocks WHERE code IN ({','.join(['?'] * len(requested))})",
        conn, params=requested
    ).set_index("code")["name"].to_dict()

    fallback_rows = {}
    for code in requested:
        df = pd.read_sql(
            """SELECT trade_date, open, high, low, close, volume
               FROM daily_bars
               WHERE code = ?
               ORDER BY trade_date DESC
               LIMIT 2""",
            conn, params=[code]
        )
        if not df.empty:
            latest = df.iloc[0]
            prev_close = float(df.iloc[1]["close"]) if len(df) > 1 else float(latest["close"])
            fallback_rows[code] = {
                "code": code,
                "name": names.get(code, code),
                "price": round(float(latest["close"]), 2),
                "prev_close": round(prev_close, 2),
                "open": round(float(latest["open"]), 2),
                "high": round(float(latest["high"]), 2),
                "low": round(float(latest["low"]), 2),
                "pct_chg": round((float(latest["close"]) / prev_close - 1) * 100, 2) if prev_close else 0,
                "change": round(float(latest["close"]) - prev_close, 2),
                "volume": int(float(latest["volume"] or 0)),
                "trade_time": str(latest["trade_date"]),
                "source": "db",
            }
    conn.close()

    realtime = {}
    try:
        tc_codes = []
        code_by_tc = {}
        for code in requested:
            prefix = "sh" if code.startswith(("6", "9")) else "sz"
            tc = f"{prefix}{code}"
            tc_codes.append(tc)
            code_by_tc[code] = code

        session = req.Session()
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        resp = session.get(f"https://qt.gtimg.cn/q={','.join(tc_codes)}", timeout=5)

        for line in resp.text.strip().split("\n"):
            if "~" not in line:
                continue
            parts = line.split("~")
            if len(parts) < 35:
                continue

            code = parts[2]
            if code not in requested:
                continue

            price = _safe_float(parts[3])
            prev_close = _safe_float(parts[4])
            if price <= 0 or prev_close <= 0:
                continue

            change = price - prev_close
            realtime[code] = {
                "code": code,
                "name": parts[1] or names.get(code, code),
                "price": round(price, 2),
                "prev_close": round(prev_close, 2),
                "open": round(_safe_float(parts[5]), 2),
                "high": round(_safe_float(parts[33]), 2),
                "low": round(_safe_float(parts[34]), 2),
                "pct_chg": round(change / prev_close * 100, 2),
                "change": round(change, 2),
                "volume": int(_safe_float(parts[6])),
                "trade_time": parts[30] if len(parts) > 30 else "",
                "source": "tencent",
            }
    except Exception:
        realtime = {}

    return [realtime.get(code) or fallback_rows.get(code) or {"code": code, "name": names.get(code, code), "source": "missing"} for code in requested]


@router.get("/hotspots")
def get_hotspots(
    top: int = Query(default=12, ge=1, le=50),
    include_details: bool = Query(default=True),
):
    """Get local sector/theme hotspot rankings compatible with AlphaSift hotspot UI."""
    conn = _get_conn()
    try:
        hotspots, stock_latest, latest = _compute_hotspot_rankings(conn, top=top)
        payload = {
            "enabled": True,
            "provider": "local_sqlite",
            "provider_used": "quat_master_local_sector_heat",
            "fallback_used": False,
            "cache_used": False,
            "cached_at": latest,
            "source_errors": [] if hotspots else ["local_sector_empty"],
            "stale": False,
            "stale_age_hours": None,
            "hotspots": hotspots,
            "hotspot_count": len(hotspots),
        }
        if include_details and hotspots:
            payload["details"] = {
                item["topic"]: _build_hotspot_detail(conn, item["topic"], stock_latest, latest)
                for item in hotspots[:8]
            }
        return payload
    finally:
        conn.close()


@router.get("/hotspots/{topic}")
def get_hotspot_detail(topic: str):
    """Get local hotspot route and constituent stocks for a topic."""
    conn = _get_conn()
    try:
        return _build_hotspot_detail(conn, topic)
    finally:
        conn.close()
