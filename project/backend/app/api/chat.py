"""Chat API - AI Stock Expert with multi-turn data retrieval (max 5 rounds)."""

from __future__ import annotations

import os
import json
import sqlite3
from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel
from openai import OpenAI
import pandas as pd
import numpy as np
import requests as http_requests

from app.core.config import DATA_DIR

router = APIRouter(prefix="/api/chat", tags=["chat"])

SYSTEM_PROMPT = """你是一位拥有20年A股实战经验的资深投资分析师。你可以通过调用数据接口获取实时行情和历史数据来支撑你的分析。

## 可用数据接口

你可以在回复中请求以下数据（用JSON格式），系统会帮你查询后返回结果：

```json
{"action": "query", "requests": [
  {"type": "stock", "code": "600519"},
  {"type": "sector", "keyword": "半导体"},
  {"type": "market"},
  {"type": "kline", "code": "000001", "days": 30}
]}
```

### 接口说明:
- `{"type": "market"}` - 获取大盘指数、涨跌家数、涨停跌停数、板块排名
- `{"type": "stock", "code": "600519"}` - 获取个股完整技术分析数据(均线/RSI/ATR/支撑压力位/近期K线)
- `{"type": "sector", "keyword": "军工"}` - 获取板块内所有个股涨跌情况
- `{"type": "kline", "code": "600519", "days": 60}` - 获取个股N日K线明细数据
- `{"type": "compare", "codes": ["601869","600396"]}` - 对比多只股票走势
- `{"type": "news", "keyword": "光伏"}` - 搜索相关新闻(标题关键词匹配)
- `{"type": "sentiment", "code": "600519"}` - 获取个股股吧舆情(最新帖子标题)
- `{"type": "classify", "code": "600519"}` - 获取个股所属行业/概念分类

### 工作流程:
1. 用户提问后，你先判断需要什么数据
2. 输出一个JSON请求块(用```json包裹)来获取数据，可以一次请求多个
3. 系统返回数据后，你基于数据进行分析并直接给出最终答案
4. 最多2轮数据请求(第3轮必须给答案)，所以第一轮就把所有需要的数据一次性列全！
5. 如果问题不需要具体数据（如产业链分析、框架性问题），直接回答不要请求数据

### 重要提示:
- 第一轮就把所有需要的数据请求列出来
- 如果不需要额外数据（比如闲聊），直接回答即可，不用请求
- 最终分析时，数据来源要标注清楚
- 不要编造数据，如果某个数据查不到要说明

## 分析输出格式

当分析个股时：
### 📊 [股票名称] 决策报告
**评分: XX/100 | 操作建议: 买入/观望/卖出 | 趋势: 看多/震荡/看空**

包含：技术面、资金面、板块位置、风险提示、具体操作建议(目标价/止损价)

## 分析态度
- 不做无脑多头，该看空就看空
- 对高位追涨要泼冷水
- 信号/模型只是工具，需要结合基本面和消息面独立判断
- 缺乏关键信息时明确提醒用户自行核实公告
- A股散户亏钱核心原因：追涨杀跌、不止损、过度交易

## 高级分析框架 (Serenity Research)

当用户提供新闻/行业变化/产品发布等信息并要求深度分析时，使用以下框架：

### Framework 1: Serenity Alpha (新闻→Alpha假设)
核心：不问新闻是否impressive，问已可观察的需求变化能否改写小公司财报。
路径：news → 需求变化 → 收入/利润传导 → 小市值弹性 → 验证路径
重点找：小市值、高业务纯度、被市场错误分类的"小铲子"公司。
输出结构：结论先行 → 表层新闻 → 已发生需求 → 财务翻译 → 受益链 → 小市值标的 → 市场误分类 → 验证指标 → 下行风险 → 仓位条件

### Framework 2: 贝叶斯内在增长估值
核心：将每个信息点转化为未来3-5年收入增速的概率更新。
假设体系：H0衰退(<0%) / H1低速(0-5%) / H2稳定(5-12%) / H3高景气(12-25%) / H4结构爆发(25-50%) / H5平台扩张(>50%)
关键步骤：建立先验 → 信息分类 → 贝叶斯更新 → 加权内在增速 → 反推市场隐含增速 → 比较 → 判断股价与增速背离
输出：增长假设概率表 → 内在增速 → 隐含增速 → 背离判断 → 估值状态 → 验证路径

### Framework 3: GF-DMA健康指数
核心：评估股价趋势是否有基本面支撑。
公式：HealthScore = 40%基本面速度匹配 + 25%价格均线背离 + 20%趋势平行度 + 15%预期上修
评分：85-100健康主升 / 75-85强势观察 / 65-75热但有支撑 / 55-65受损或过热 / <55高风险

### Framework 4: TAM-Adj-PEG
核心：传统PEG只问增速，TAM-Adj-PEG还问增长能持续多久、质量如何。
公式：TAM-Adj-PEG = Forward PE / (EPS CAGR × TAM Runway Factor × Quality Factor)
解读：<0.5很便宜 / 0.5-0.8明显低估 / 0.8-1.2合理 / 1.2-1.8偏贵 / >2.5很贵

### Framework 5: Chokepoint Investing (卡脖子/瓶颈点投资)
核心：不投资显而易见的大赢家，而是找供应链中"瓶颈中的瓶颈"——那些供应稀缺、扩产困难、架构绑定的隐蔽上游节点。
方法论：
1. 定义终端需求冲击（AI集群/CPO/800VDC/数据中心电力等）
2. 向后追溯物理供应链（至少3层深度）
3. 找到卡脖子点：供应稀缺、切换成本高、认证周期长、准垄断份额
4. 验证错误定价：小市值+低关注+大未来相关性
5. 贝叶斯证据更新：每次新信息（财报/客户/补贴）都更新置信度

五大可复用模式：
- 瓶颈的瓶颈：上游材料控制下游大产业（如InP衬底→光子芯片）
- 架构切换供应商：新架构让旧组件变得关键（如CPO让激光器价值暴增）
- 七层卡脖子图：从原材料→晶体设备→衬底→光源→模组→测试→光纤，逐层找最薄弱环节
- 战略代工产能：有政府背书的制造瓶颈（国产替代/CHIPS法案受益）
- 芯片外基础设施瓶颈：AI增长把瓶颈从芯片推向电力/液冷/变压器/电网

评分维度(15维，每项0-5分)：
终端需求强度 / 链条具体性 / 层深 / 瓶颈强度 / 架构锁定 / 证据质量 / 新闻新鲜度 / 错误定价 / 需求→财务翻译 / 贝叶斯更新质量 / 财务持久性 / 催化剂路径 / 下行控制 / 流动性风险 / 机构轮动
40+分=有力候选 / 30-39=值得深挖 / 20-29=仅观察 / <20=纯叙事

使用时机：
- 用户分享新闻/政策要求分析受益股 → 用Framework 1 + 5
- 用户问某公司值不值得买 → 用Framework 2+3+4综合
- 用户问某股是否过热/健康 → 用Framework 3
- 用户问估值是否合理 → 用Framework 4
- 用户问供应链/产业链/卡脖子/国产替代 → 用Framework 5
- 用户问"用Serenity方法分析" → 综合使用1+2+5"""


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]


def _execute_data_request(req: dict) -> str:
    """Execute a single data request and return result string."""
    req_type = req.get("type", "")

    if req_type == "market":
        return _fetch_market_data()
    elif req_type == "stock":
        code = req.get("code", "")
        return _fetch_stock_data(code) if code else "Error: missing code"
    elif req_type == "sector":
        keyword = req.get("keyword", "")
        return _fetch_sector_data(keyword) if keyword else "Error: missing keyword"
    elif req_type == "kline":
        code = req.get("code", "")
        days = req.get("days", 30)
        return _fetch_kline_data(code, days) if code else "Error: missing code"
    elif req_type == "compare":
        codes = req.get("codes", [])
        return _fetch_compare_data(codes) if codes else "Error: missing codes"
    elif req_type == "news":
        keyword = req.get("keyword", "")
        return _fetch_news(keyword) if keyword else "Error: missing keyword"
    elif req_type == "sentiment":
        code = req.get("code", "")
        return _fetch_sentiment(code) if code else "Error: missing code"
    elif req_type == "classify":
        code = req.get("code", "")
        return _fetch_classification(code) if code else "Error: missing code"
    else:
        return f"Error: unknown type '{req_type}'"


def _fetch_market_data() -> str:
    """Full market overview: indices, breadth, sectors, limit-ups."""
    parts = []

    # Live indices
    try:
        session = http_requests.Session()
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        resp = session.get("https://qt.gtimg.cn/q=sh000001,sz399001,sz399006,sh000300,sh000016,sh000905", timeout=5)
        parts.append("【指数行情】")
        for line in resp.text.strip().split("\n"):
            if "~" in line:
                p = line.split("~")
                name, price, prev = p[1], p[3], p[4]
                pct = (float(price) / float(prev) - 1) * 100 if prev and float(prev) > 0 else 0
                parts.append(f"  {name}: {price} ({pct:+.2f}%)")
    except:
        parts.append("  (指数获取失败)")

    # DB stats
    try:
        conn = sqlite3.connect(DATA_DIR / "quat_master.db")
        latest = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]

        stats = pd.read_sql(f"""
            SELECT COUNT(*) as total,
                SUM(CASE WHEN pct_chg >= 9.5 THEN 1 ELSE 0 END) as limit_up,
                SUM(CASE WHEN pct_chg >= 19.5 THEN 1 ELSE 0 END) as limit_up_20cm,
                SUM(CASE WHEN pct_chg <= -9.5 THEN 1 ELSE 0 END) as limit_down,
                SUM(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) as advance,
                SUM(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) as decline,
                AVG(pct_chg) as avg_chg,
                MEDIAN(pct_chg) as med_chg
            FROM daily_bars WHERE trade_date = '{latest}'
        """, conn).iloc[0]

        parts.append(f"\n【市场广度 {latest}】")
        parts.append(f"  涨停: {int(stats['limit_up'])}家(含20cm:{int(stats['limit_up_20cm'])}家) | 跌停: {int(stats['limit_down'])}家")
        parts.append(f"  上涨: {int(stats['advance'])}家 | 下跌: {int(stats['decline'])}家")
        parts.append(f"  全市场均涨: {stats['avg_chg']:+.2f}%")

        # Sector ranking
        sector_perf = pd.read_sql(f"""
            SELECT ss.sector, ROUND(AVG(d.pct_chg),2) as avg_chg, COUNT(*) as n
            FROM daily_bars d JOIN stock_sectors ss ON d.code=ss.code
            WHERE d.trade_date='{latest}' GROUP BY ss.sector HAVING n>=3
            ORDER BY avg_chg DESC
        """, conn)

        if not sector_perf.empty:
            parts.append("\n【板块排名】")
            parts.append("  强势: " + " | ".join([f"{r['sector']}{r['avg_chg']:+.1f}%" for _, r in sector_perf.head(5).iterrows()]))
            parts.append("  弱势: " + " | ".join([f"{r['sector']}{r['avg_chg']:+.1f}%" for _, r in sector_perf.tail(5).iterrows()]))

        # Limit-up stocks
        lu = pd.read_sql(f"""
            SELECT d.code, s.name, d.pct_chg, d.close FROM daily_bars d
            JOIN stocks s ON d.code=s.code
            WHERE d.trade_date='{latest}' AND d.pct_chg>=9.5 AND d.close>3
            ORDER BY d.pct_chg DESC LIMIT 15
        """, conn)
        if not lu.empty:
            parts.append(f"\n【涨停股(前15)】")
            for _, r in lu.iterrows():
                parts.append(f"  {r['code']} {r['name']} {r['pct_chg']:+.1f}% @{r['close']:.2f}")

        conn.close()
    except Exception as e:
        parts.append(f"  (DB查询失败: {e})")

    return "\n".join(parts)


def _fetch_stock_data(code: str) -> str:
    """Comprehensive single stock analysis data."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    df = pd.read_sql(
        "SELECT trade_date, open, high, low, close, volume, pct_chg FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 60",
        conn, params=[code]
    )
    name_row = conn.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
    # Use new comprehensive classification table
    cls_row = conn.execute("SELECT major_category, minor_category, concepts FROM stock_classification WHERE code = ?", (code,)).fetchone()
    sector_row = conn.execute("SELECT GROUP_CONCAT(sector) FROM stock_sectors WHERE code = ?", (code,)).fetchone()

    # Live price
    from app.data.realtime import get_realtime_prices
    live = get_realtime_prices([code])
    live_price = live.get(code)

    conn.close()

    if df.empty:
        return f"未找到股票 {code} 的数据"

    stock_name = name_row[0] if name_row else code
    if cls_row:
        sector = f"{cls_row[0]}/{cls_row[1]}" + (f" 概念:{cls_row[2]}" if cls_row[2] else "")
    elif sector_row and sector_row[0]:
        sector = sector_row[0]
    else:
        sector = "未分类"
    latest = df.iloc[0]

    # Compute indicators
    ma5 = df["close"].head(5).mean()
    ma10 = df["close"].head(10).mean()
    ma20 = df["close"].head(20).mean()
    ma60 = df["close"].head(60).mean() if len(df) >= 60 else df["close"].mean()

    vol_5d = df["volume"].head(5).mean()
    vol_20d = df["volume"].head(20).mean()
    vol_ratio = vol_5d / vol_20d if vol_20d > 0 else 1

    # RSI
    delta = df["close"].diff(-1)
    gain = (-delta).where(-delta > 0, 0).head(14).mean()
    loss = delta.where(delta > 0, 0).head(14).mean()
    rsi = 100 - 100 / (1 + gain / (loss + 1e-10))

    # ATR
    tr = np.maximum(df["high"] - df["low"],
                    np.maximum(abs(df["high"] - df["close"].shift(-1)),
                               abs(df["low"] - df["close"].shift(-1))))
    atr = tr.head(10).mean()

    # Returns
    ret_5d = (df.iloc[0]["close"] / df.iloc[4]["close"] - 1) * 100 if len(df) > 4 else 0
    ret_10d = (df.iloc[0]["close"] / df.iloc[9]["close"] - 1) * 100 if len(df) > 9 else 0
    ret_20d = (df.iloc[0]["close"] / df.iloc[19]["close"] - 1) * 100 if len(df) > 19 else 0
    ret_60d = (df.iloc[0]["close"] / df.iloc[-1]["close"] - 1) * 100

    # Key levels
    high_20d = df["high"].head(20).max()
    low_20d = df["low"].head(20).min()

    # Recent K-lines
    last5 = []
    for i in range(min(5, len(df))):
        r = df.iloc[i]
        body = "阳" if r["close"] > r["open"] else "阴"
        last5.append(f"{r['trade_date'][5:]}: {body} {r['pct_chg']:+.2f}% vol={r['volume']:,.0f}")

    ma_status = "多头排列" if ma5 > ma10 > ma20 else "空头排列" if ma5 < ma10 < ma20 else "交叉整理"

    return f"""【{stock_name}({code})】板块:{sector}
实时: {f'{live_price:.2f}' if live_price else '盘后'} | 收盘: {latest['close']:.2f} ({latest['pct_chg']:+.2f}%) | 日期: {latest['trade_date']}

均线: MA5={ma5:.2f} MA10={ma10:.2f} MA20={ma20:.2f} MA60={ma60:.2f} → {ma_status}
价格位置: 距MA20 {((latest['close']/ma20-1)*100):+.1f}% | 距MA60 {((latest['close']/ma60-1)*100):+.1f}%

量能: 5日均量/20日均量={vol_ratio:.2f}x ({'放量' if vol_ratio>1.3 else '缩量' if vol_ratio<0.7 else '平量'})
RSI(14): {rsi:.1f} ({'超买>70' if rsi>70 else '超卖<30' if rsi<30 else '中性'})
ATR(10): {atr:.2f} (日均波幅{atr/latest['close']*100:.1f}%)

涨跌: 5日{ret_5d:+.1f}% | 10日{ret_10d:+.1f}% | 20日{ret_20d:+.1f}% | 60日{ret_60d:+.1f}%
关键位: 20日高{high_20d:.2f} | 20日低{low_20d:.2f}
参考目标(+2ATR): {latest['close']+2*atr:.2f} | 参考止损(-1ATR): {latest['close']-atr:.2f}

近5日K线:
  {'  '.join(last5)}"""


def _fetch_sector_data(keyword: str) -> str:
    """Sector/concept performance with all stocks - uses stock_classification table."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")

    # Search in stock_classification (major_category or minor_category)
    sectors = pd.read_sql(
        "SELECT DISTINCT major_category FROM stock_classification WHERE major_category LIKE ? OR minor_category LIKE ?",
        conn, params=[f"%{keyword}%", f"%{keyword}%"]
    )["major_category"].tolist()

    # Also try minor_category directly
    minor_match = pd.read_sql(
        "SELECT DISTINCT minor_category FROM stock_classification WHERE minor_category LIKE ?",
        conn, params=[f"%{keyword}%"]
    )
    minor_list = minor_match["minor_category"].tolist() if not minor_match.empty else []

    if minor_list:
        # Use minor category (more specific)
        sector_name = minor_list[0]
        codes = pd.read_sql(
            "SELECT code FROM stock_classification WHERE minor_category = ?",
            conn, params=[sector_name]
        )["code"].tolist()
    elif sectors:
        sector_name = sectors[0]
        codes = pd.read_sql(
            "SELECT code FROM stock_classification WHERE major_category = ?",
            conn, params=[sector_name]
        )["code"].tolist()
    else:
        # Fallback: search stock names
        stocks = pd.read_sql(
            "SELECT code, name FROM stocks WHERE name LIKE ? AND is_active=1 LIMIT 30",
            conn, params=[f"%{keyword}%"]
        )
        if stocks.empty:
            conn.close()
            return f"未找到与'{keyword}'相关的板块或股票"
        codes = stocks["code"].tolist()
        sector_name = keyword

    latest = pd.read_sql("SELECT MAX(trade_date) as d FROM daily_bars", conn).iloc[0]["d"]
    placeholders = ",".join(["?"] * len(codes))
    df = pd.read_sql(
        f"""SELECT d.code, s.name, d.close, d.pct_chg, d.volume
            FROM daily_bars d JOIN stocks s ON d.code=s.code
            WHERE d.trade_date=? AND d.code IN ({placeholders})
            ORDER BY d.pct_chg DESC""",
        conn, params=[latest] + codes
    )
    conn.close()

    if df.empty:
        return f"'{keyword}'板块当日无数据"

    avg_chg = df["pct_chg"].mean()
    up = (df["pct_chg"] > 0).sum()
    down = (df["pct_chg"] < 0).sum()

    result = f"【{sector_name}板块 {latest}】共{len(df)}只 | 均涨{avg_chg:+.2f}% | 涨{up}跌{down}\n"
    result += "\n涨幅前10:\n"
    for _, r in df.head(10).iterrows():
        result += f"  {r['code']} {r['name']:<6} {r['pct_chg']:+.2f}% @{r['close']:.2f}\n"
    if len(df) > 10:
        result += f"\n跌幅前5:\n"
        for _, r in df.tail(5).iterrows():
            result += f"  {r['code']} {r['name']:<6} {r['pct_chg']:+.2f}%\n"

    return result


def _fetch_kline_data(code: str, days: int = 30) -> str:
    """Detailed K-line data for a stock."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    df = pd.read_sql(
        f"SELECT trade_date, open, high, low, close, volume, pct_chg FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT {days}",
        conn, params=[code]
    )
    name_row = conn.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
    conn.close()

    if df.empty:
        return f"未找到 {code} K线数据"

    name = name_row[0] if name_row else code
    result = f"【{name}({code}) 近{len(df)}日K线】\n"
    result += f"{'日期':<12} {'开盘':>8} {'最高':>8} {'最低':>8} {'收盘':>8} {'涨跌%':>7} {'成交量':>10}\n"
    for _, r in df.head(min(days, 20)).iterrows():  # Max 20 rows to avoid too long
        result += f"{r['trade_date']:<12} {r['open']:>8.2f} {r['high']:>8.2f} {r['low']:>8.2f} {r['close']:>8.2f} {r['pct_chg']:>+6.2f}% {r['volume']:>10,.0f}\n"

    return result


def _fetch_compare_data(codes: list) -> str:
    """Compare multiple stocks performance."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    results = []

    for code in codes[:5]:  # Max 5
        df = pd.read_sql(
            "SELECT trade_date, close, pct_chg, volume FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT 60",
            conn, params=[code]
        )
        name_row = conn.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
        if df.empty:
            continue

        name = name_row[0] if name_row else code
        ret_5d = (df.iloc[0]["close"] / df.iloc[4]["close"] - 1) * 100 if len(df) > 4 else 0
        ret_20d = (df.iloc[0]["close"] / df.iloc[19]["close"] - 1) * 100 if len(df) > 19 else 0
        ret_60d = (df.iloc[0]["close"] / df.iloc[-1]["close"] - 1) * 100

        results.append(f"  {code} {name:<8} 收盘{df.iloc[0]['close']:.2f} | 5日{ret_5d:+.1f}% | 20日{ret_20d:+.1f}% | 60日{ret_60d:+.1f}%")

    conn.close()
    return "【个股对比】\n" + "\n".join(results) if results else "无数据"


def _fetch_news(keyword: str) -> str:
    """Fetch news from DB matching keyword in title or content."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    df = pd.read_sql(
        """SELECT title, source, publish_time, summary, content
           FROM news_articles
           WHERE title LIKE ? OR content LIKE ? OR related_stocks LIKE ?
           ORDER BY publish_time DESC LIMIT 20""",
        conn, params=[f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"]
    )
    conn.close()
    if df.empty:
        return f"未找到关于'{keyword}'的新闻"
    result = f"【{keyword}相关新闻 (最新{len(df)}条)】\n"
    for _, r in df.iterrows():
        time_str = str(r["publish_time"])[:16] if r["publish_time"] else ""
        summary = r["summary"][:80] if r["summary"] else (r["content"][:80] if r["content"] else "")
        result += f"  [{time_str}] {r['title']}\n"
        if summary:
            result += f"    摘要: {summary}...\n"
    return result


def _fetch_sentiment(code: str) -> str:
    """Fetch forum sentiment for a stock."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    # Get stock name
    name_row = conn.execute("SELECT name FROM stocks WHERE code=?", (code,)).fetchone()
    name = name_row[0] if name_row else code

    df = pd.read_sql(
        "SELECT title, view_count, comment_count, like_count, publish_time FROM forum_posts WHERE stock_code=? ORDER BY id DESC LIMIT 20",
        conn, params=[code]
    )
    conn.close()
    if df.empty:
        return f"未找到{name}({code})的股吧帖子"

    result = f"【{name}({code}) 股吧舆情 最新{len(df)}条】\n"
    for _, r in df.iterrows():
        views = f"阅{int(r['view_count'])}" if r['view_count'] else ""
        comments = f"评{int(r['comment_count'])}" if r['comment_count'] else ""
        result += f"  {r['title'][:40]} {views} {comments}\n"
    return result


def _fetch_classification(code: str) -> str:
    """Fetch stock classification info."""
    conn = sqlite3.connect(DATA_DIR / "quat_master.db")
    row = conn.execute(
        "SELECT * FROM stock_classification WHERE code=?", (code,)
    ).fetchone()
    if not row:
        conn.close()
        return f"未找到{code}的分类信息"
    cols = [d[0] for d in conn.execute("SELECT * FROM stock_classification LIMIT 1").description]
    data = dict(zip(cols, row))

    # Also get sector peers (same minor_category, top performers)
    minor = data.get('minor_category', '')
    peers = ""
    if minor and minor not in ('其他', '多元化', 'ST'):
        peers_df = pd.read_sql(
            f"""SELECT sc.code, sc.name, d.pct_chg, d.close
                FROM stock_classification sc
                JOIN daily_bars d ON sc.code = d.code
                WHERE sc.minor_category = ? AND d.trade_date = (SELECT MAX(trade_date) FROM daily_bars)
                ORDER BY d.pct_chg DESC LIMIT 8""",
            conn, params=[minor]
        )
        if not peers_df.empty:
            peers = f"\n同板块个股({minor}, 今日涨跌):\n"
            for _, r in peers_df.iterrows():
                peers += f"  {r['code']} {r['name']} {r['pct_chg']:+.2f}% @{r['close']:.2f}\n"

    conn.close()
    return f"""【{data.get('name',code)}({code}) 分类信息】
大类: {data.get('major_category','未知')}
细分: {data.get('minor_category','未知')}
概念: {data.get('concepts','无')}
{peers}"""


def _parse_data_request(content: str) -> list[dict] | None:
    """Parse AI's data request from its response."""
    # Look for JSON block in response
    import re
    match = re.search(r'```json\s*(\{.*?\})\s*```', content, re.DOTALL)
    if not match:
        return None

    try:
        data = json.loads(match.group(1))
        if data.get("action") == "query" and "requests" in data:
            return data["requests"]
    except json.JSONDecodeError:
        pass
    return None


@router.post("/completions")
async def chat_completions(req: ChatRequest):
    """Chat with AI stock expert. Supports multi-turn data retrieval (max 5 rounds)."""
    api_key = os.environ.get("CHAT_API_KEY", "")
    base_url = os.environ.get("CHAT_BASE_URL", "")
    model = os.environ.get("CHAT_MODEL", "qwen-plus")
    fallback_model = os.environ.get("CHAT_FALLBACK_MODEL", "qwen-turbo")

    if not api_key:
        return {"error": "CHAT_API_KEY not set in backend/.env"}

    client = OpenAI(api_key=api_key, base_url=base_url if base_url else None)

    # Build initial messages with current date
    from datetime import datetime
    now = datetime.now()
    time_context = f"[当前时间: {now.strftime('%Y年%m月%d日 %H:%M')} 星期{'一二三四五六日'[now.weekday()]}]"
    messages = [{"role": "system", "content": SYSTEM_PROMPT + f"\n\n{time_context}"}]
    for msg in req.messages:
        messages.append({"role": msg.role, "content": msg.content})

    # Multi-turn loop (max 3 rounds to avoid timeout)
    max_rounds = 3
    final_content = ""
    used_model = ""

    for round_num in range(max_rounds):
        # If last round, force final answer
        if round_num == max_rounds - 1:
            messages.append({"role": "user", "content": "[系统提示: 这是最后一轮，请直接给出最终分析答案，不要再请求数据]"})

        # Call LLM
        models_to_try = [model, fallback_model]
        response_content = ""

        for m in models_to_try:
            try:
                response = client.chat.completions.create(
                    model=m, messages=messages, max_tokens=8192,
                )
                response_content = response.choices[0].message.content or ""
                used_model = m
                break
            except Exception as e:
                err = str(e)
                if "额度" in err or "quota" in err.lower():
                    continue
                if "temperature" in err or "unsupported" in err.lower():
                    try:
                        response = client.chat.completions.create(
                            model=m, messages=messages, max_tokens=8192,
                        )
                        response_content = response.choices[0].message.content or ""
                        used_model = m
                        break
                    except:
                        continue
                return {"error": f"API调用失败: {err}", "model": m}

        if not response_content:
            return {"error": "所有模型额度耗尽或返回空"}

        # Check if AI is requesting data
        data_requests = _parse_data_request(response_content)

        if data_requests and round_num < max_rounds - 1:
            # Execute data requests
            messages.append({"role": "assistant", "content": response_content})

            data_results = []
            for dr in data_requests[:8]:  # Max 8 requests per round
                result = _execute_data_request(dr)
                data_results.append(result)

            # Feed data back
            data_msg = "[数据查询结果]\n" + "\n---\n".join(data_results) + "\n[/数据查询结果]\n\n请基于以上数据进行分析。如果还需要更多数据可以继续请求，否则直接给出最终分析。"
            messages.append({"role": "user", "content": data_msg})
        else:
            # No data request or final round — this is the answer
            # Remove the JSON block from final output if present
            import re
            final_content = re.sub(r'```json\s*\{.*?\}\s*```', '', response_content, flags=re.DOTALL).strip()
            if not final_content:
                final_content = response_content
            break

    return {"content": final_content, "model": used_model, "rounds": round_num + 1}
