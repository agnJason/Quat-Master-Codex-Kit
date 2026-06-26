#!/usr/bin/env python3
"""
Stock classification script.
Gets all A-share stocks, their industry/concept data from akshare,
then uses LLM to classify each stock into major/minor categories.

Usage:
    python3 scripts/classify_stocks.py --batch-size 30 --output data/stock_classification.csv
"""

import sys
import json
import time
import sqlite3
import argparse
from pathlib import Path
from datetime import datetime

import pandas as pd
from loguru import logger

# Add parent to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import DATA_DIR


# === Category definitions ===
MAJOR_CATEGORIES = [
    "计算机", "电子", "通信", "传媒", "医药生物", "电力设备",
    "机械设备", "汽车", "食品饮料", "家用电器", "纺织服饰",
    "轻工制造", "商贸零售", "社会服务", "农林牧渔", "银行",
    "非银金融", "房地产", "建筑装饰", "建筑材料", "钢铁",
    "有色金属", "基础化工", "石油石化", "煤炭", "公用事业",
    "交通运输", "国防军工", "环保", "美容护理", "综合"
]

MINOR_CATEGORIES_EXAMPLES = [
    "芯片", "存储", "半导体设备", "消费电子", "面板", "PCB",
    "AI算力", "AI应用", "大模型", "云计算", "网络安全", "信创",
    "光模块", "5G", "物联网", "卫星通信",
    "游戏", "影视", "广告", "短视频", "数字媒体",
    "创新药", "中药", "医疗器械", "CXO", "疫苗", "血制品",
    "光伏", "风电", "储能", "锂电池", "充电桩", "氢能",
    "机器人", "工业母机", "自动化", "3D打印",
    "新能源车", "智能驾驶", "汽车零部件", "商用车",
    "白酒", "啤酒", "乳制品", "预制菜", "休闲食品", "调味品",
    "白色家电", "小家电", "厨电", "智能家居",
    "服装", "黄金珠宝", "化妆品", "医美",
    "电商", "免税", "超市", "品牌零售",
    "酒店", "旅游", "教育", "体育",
    "猪肉", "鸡肉", "种业", "饲料", "宠物经济",
    "国有大行", "股份行", "城商行", "农商行",
    "券商", "保险", "期货", "信托", "多元金融",
    "房地产开发", "物业管理", "房地产服务",
    "基建", "装修", "钢结构", "园林",
    "水泥", "玻璃", "陶瓷", "防水材料",
    "特钢", "普钢", "钢铁贸易",
    "铜", "铝", "锂", "稀土", "钴镍", "黄金", "钛",
    "化工新材料", "农化", "化纤", "氟化工", "磷化工",
    "炼化", "油服", "天然气",
    "火电", "绿电", "核电", "水电", "电网设备",
    "快递物流", "航运", "航空", "铁路", "公路",
    "航空装备", "军工电子", "导弹", "无人机",
    "固废处理", "水处理", "大气治理", "碳交易",
]


def get_all_stocks() -> pd.DataFrame:
    """Get all A-share stock list from akshare."""
    import akshare as ak

    logger.info("Fetching all A-share stocks...")
    # 获取A股全部股票列表
    df = ak.stock_info_a_code_name()
    logger.info(f"Got {len(df)} stocks total")
    return df


def get_sw_industry() -> pd.DataFrame:
    """Get 申万行业分类 (Shenwan industry classification)."""
    import akshare as ak

    logger.info("Fetching Shenwan industry classification...")
    try:
        # 申万行业成分股
        df = ak.index_member_all_sw()
        logger.info(f"Got Shenwan classification: {len(df)} records")
        return df
    except Exception as e:
        logger.warning(f"Failed to get SW industry: {e}")
        # Fallback: try individual stocks industry
        try:
            df = ak.stock_board_industry_name_em()
            logger.info(f"Got EM industry boards: {len(df)} records")
            return df
        except Exception as e2:
            logger.error(f"Failed fallback: {e2}")
            return pd.DataFrame()


def get_concept_boards() -> dict:
    """Get concept board membership for stocks."""
    import akshare as ak

    logger.info("Fetching concept boards...")
    try:
        # 概念板块列表
        boards = ak.stock_board_concept_name_em()
        logger.info(f"Got {len(boards)} concept boards")

        # Get top boards membership (limit to avoid too many requests)
        stock_concepts = {}  # code -> list of concepts

        # Only get top 100 most relevant concept boards
        hot_keywords = [
            "芯片", "AI", "人工智能", "算力", "光模块", "存储", "半导体",
            "新能源", "锂电", "光伏", "风电", "储能", "充电桩", "氢能",
            "白酒", "医药", "创新药", "中药", "医疗器械",
            "房地产", "物业", "银行", "券商", "保险",
            "军工", "国防", "无人机", "机器人", "自动驾驶",
            "消费电子", "华为", "苹果", "特斯拉",
            "数据要素", "信创", "网络安全", "云计算",
            "预制菜", "宠物经济", "免税", "旅游",
            "稀土", "黄金", "锂矿", "铜",
        ]

        selected_boards = boards[
            boards["板块名称"].apply(
                lambda x: any(kw in x for kw in hot_keywords)
            )
        ].head(80)

        for _, row in selected_boards.iterrows():
            board_name = row["板块名称"]
            try:
                members = ak.stock_board_concept_cons_em(symbol=board_name)
                for _, m in members.iterrows():
                    code = m.get("代码", "")
                    if code:
                        if code not in stock_concepts:
                            stock_concepts[code] = []
                        stock_concepts[code].append(board_name)
                time.sleep(0.3)  # Rate limit
            except Exception as e:
                logger.debug(f"Failed to get board '{board_name}': {e}")
                continue

        logger.info(f"Got concept data for {len(stock_concepts)} stocks")
        return stock_concepts

    except Exception as e:
        logger.error(f"Failed to get concept boards: {e}")
        return {}


def get_industry_for_stocks() -> dict:
    """Get industry classification using eastmoney board data."""
    import akshare as ak

    logger.info("Fetching industry boards from EastMoney...")
    stock_industry = {}  # code -> industry name

    try:
        boards = ak.stock_board_industry_name_em()
        for _, row in boards.iterrows():
            board_name = row["板块名称"]
            try:
                members = ak.stock_board_industry_cons_em(symbol=board_name)
                for _, m in members.iterrows():
                    code = m.get("代码", "")
                    if code and code not in stock_industry:
                        stock_industry[code] = board_name
                time.sleep(0.2)
            except Exception as e:
                logger.debug(f"Failed to get industry '{board_name}': {e}")
                continue
        logger.info(f"Got industry data for {len(stock_industry)} stocks")
    except Exception as e:
        logger.error(f"Failed to get industry boards: {e}")

    return stock_industry


def classify_batch_with_llm(stocks_batch: list[dict], batch_idx: int) -> list[dict]:
    """
    Use LLM to classify a batch of stocks.
    Each stock has: code, name, sw_industry, concepts.
    Returns classification results.
    """
    # Build the prompt
    stock_info = []
    for s in stocks_batch:
        info = f"- {s['code']} {s['name']}"
        if s.get("sw_industry"):
            info += f" | 行业: {s['sw_industry']}"
        if s.get("concepts"):
            concepts_str = ", ".join(s["concepts"][:5])
            info += f" | 概念: {concepts_str}"
        stock_info.append(info)

    stocks_text = "\n".join(stock_info)

    prompt = f"""你是一个A股市场分类专家。请根据以下股票的名称、行业和概念信息，为每只股票判断其最合适的"大类"和"小类"。

分类规则：
1. 大类选项（每只股票只能选一个）：{', '.join(MAJOR_CATEGORIES)}
2. 小类应该更具体地描述企业当前最核心的业务热点方向，参考但不限于：{', '.join(MINOR_CATEGORIES_EXAMPLES[:50])}...
3. 大类不能重复填写多个，但是不同股票的小类可以相同
4. 优先根据企业当前的核心业务和市场热点来判断，而非仅看传统行业分类

请分类以下股票：
{stocks_text}

请严格按照JSON数组格式输出，每个元素包含：code, major_category, minor_category, reason(简短理由)
输出示例：
[
  {{"code": "600519", "major_category": "食品饮料", "minor_category": "白酒", "reason": "贵州茅台主营高端白酒"}},
  ...
]

只输出JSON数组，不要其他文字。"""

    # Here we use a simple HTTP call to an LLM API
    # The actual implementation depends on available LLM service
    import requests

    # Try using local/available LLM API
    # Option 1: OpenAI-compatible API
    api_url = "https://api.openai.com/v1/chat/completions"
    api_key = None

    # Check environment for API config
    import os
    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
    api_base = os.getenv("OPENAI_API_BASE") or os.getenv("LLM_API_BASE", api_url)
    model = os.getenv("LLM_MODEL", "gpt-4o-mini")

    if not api_key:
        # Fallback: use rule-based classification
        logger.warning(f"No LLM API key found, using rule-based classification for batch {batch_idx}")
        return _rule_based_classify(stocks_batch)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是A股市场分析师，精通股票行业分类。只输出JSON。"},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
    }

    try:
        resp = requests.post(api_base, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]

        # Parse JSON from response
        # Remove markdown code fences if present
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1]
            content = content.rsplit("```", 1)[0]

        results = json.loads(content)
        logger.info(f"Batch {batch_idx}: LLM classified {len(results)} stocks")
        return results

    except Exception as e:
        logger.error(f"LLM API failed for batch {batch_idx}: {e}")
        return _rule_based_classify(stocks_batch)


def _rule_based_classify(stocks_batch: list[dict]) -> list[dict]:
    """Fallback rule-based classification when LLM is unavailable."""
    # Simple keyword mapping
    keyword_map = {
        # major -> minor -> keywords
        "食品饮料": {"白酒": ["酒", "茅台", "五粮", "泸州", "汾酒"], "啤酒": ["啤酒", "青岛", "燕京"], "乳制品": ["乳", "奶", "伊利", "蒙牛"]},
        "银行": {"国有大行": ["工商", "建设", "农业", "中国银行", "交通银行"], "股份行": ["招商", "兴业", "浦发", "民生", "中信银行"], "城商行": ["城市", "南京银行", "宁波银行", "杭州银行"]},
        "电子": {"芯片": ["芯片", "半导体", "集成电路", "IC"], "存储": ["存储", "闪存"], "消费电子": ["手机", "电子", "显示"]},
        "计算机": {"AI算力": ["算力", "AI", "智能", "服务器"], "云计算": ["云", "SaaS"], "信创": ["信创", "国产化", "操作系统"]},
        "医药生物": {"创新药": ["创新药", "生物药", "基因"], "中药": ["中药", "中医", "片仔癀"], "医疗器械": ["器械", "医疗设备"]},
        "电力设备": {"光伏": ["光伏", "太阳能", "硅"], "锂电池": ["锂", "电池", "宁德"], "风电": ["风电", "风力"]},
        "房地产": {"房地产开发": ["地产", "置业", "房产"], "物业管理": ["物业", "服务"]},
        "非银金融": {"券商": ["证券", "券商"], "保险": ["保险", "人寿", "平安"]},
    }

    results = []
    for stock in stocks_batch:
        name = stock["name"]
        sw = stock.get("sw_industry", "") or ""
        concepts = stock.get("concepts", []) or []
        all_text = f"{name} {sw} {' '.join(concepts)}"

        classified = False
        for major, minors in keyword_map.items():
            for minor, keywords in minors.items():
                if any(kw in all_text for kw in keywords):
                    results.append({
                        "code": stock["code"],
                        "major_category": major,
                        "minor_category": minor,
                        "reason": f"关键词匹配: {sw or name}"
                    })
                    classified = True
                    break
            if classified:
                break

        if not classified:
            # Default to industry if available
            major = "综合"
            minor = sw if sw else "其他"
            if "化工" in all_text:
                major, minor = "基础化工", "化工"
            elif "钢" in all_text:
                major, minor = "钢铁", "普钢"
            elif "电力" in all_text or "电网" in all_text:
                major, minor = "公用事业", "火电"
            elif "交通" in all_text or "物流" in all_text or "快递" in all_text:
                major, minor = "交通运输", "快递物流"
            elif "军" in all_text or "航天" in all_text or "国防" in all_text:
                major, minor = "国防军工", "军工电子"

            results.append({
                "code": stock["code"],
                "major_category": major,
                "minor_category": minor,
                "reason": f"规则兜底: {sw or name}"
            })

    return results


def save_classification(results: list[dict], stocks_df: pd.DataFrame,
                        stock_concepts: dict, stock_industry: dict,
                        db_path: Path):
    """Save classification results to SQLite and CSV."""
    conn = sqlite3.connect(db_path)

    # Build full records
    records = []
    for r in results:
        code = r["code"]
        name_row = stocks_df[stocks_df["code"] == code]
        name = name_row.iloc[0]["name"] if not name_row.empty else ""

        records.append({
            "code": code,
            "name": name,
            "major_category": r["major_category"],
            "minor_category": r["minor_category"],
            "sw_industry": stock_industry.get(code, ""),
            "concepts": json.dumps(stock_concepts.get(code, []), ensure_ascii=False),
            "classification_reason": r.get("reason", ""),
            "updated_at": datetime.now().isoformat(),
        })

    df = pd.DataFrame(records)

    # Save to SQLite
    df.to_sql("stock_classification", conn, if_exists="replace", index=False)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_class_code ON stock_classification(code)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_class_major ON stock_classification(major_category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_class_minor ON stock_classification(minor_category)")
    conn.commit()
    conn.close()

    # Also save CSV
    csv_path = db_path.parent / "stock_classification.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    logger.info(f"Saved {len(records)} stock classifications to DB and {csv_path}")
    return df


def main():
    parser = argparse.ArgumentParser(description="Classify all A-share stocks")
    parser.add_argument("--batch-size", type=int, default=30,
                        help="Number of stocks per LLM batch")
    parser.add_argument("--skip-concepts", action="store_true",
                        help="Skip concept board fetching (faster)")
    parser.add_argument("--skip-industry-detail", action="store_true",
                        help="Skip detailed industry board fetching")
    parser.add_argument("--db", type=str, default=None,
                        help="Database path")
    parser.add_argument("--output", type=str, default=None,
                        help="Output CSV path")

    args = parser.parse_args()

    logger.remove()
    logger.add(sys.stderr, level="INFO",
               format="<green>{time:HH:mm:ss}</green> | <level>{level:8}</level> | {message}")

    db_path = Path(args.db) if args.db else (DATA_DIR / "quat_master.db")

    # Step 1: Get all stocks
    stocks_df = get_all_stocks()
    # Rename columns for consistency
    if "code" not in stocks_df.columns:
        stocks_df = stocks_df.rename(columns={
            stocks_df.columns[0]: "code",
            stocks_df.columns[1]: "name"
        })

    # Filter: remove non-A-share (e.g., B shares, etc.)
    stocks_df = stocks_df[
        stocks_df["code"].str.match(r'^(00|30|60|68)\d{4}$')
    ].reset_index(drop=True)
    logger.info(f"After filtering: {len(stocks_df)} A-share stocks")

    # Step 2: Get industry data
    stock_industry = {}
    if not args.skip_industry_detail:
        stock_industry = get_industry_for_stocks()
    else:
        # Try simpler approach
        try:
            import akshare as ak
            # Get individual stock industry from stock_individual_info
            logger.info("Getting basic industry info...")
        except Exception:
            pass

    # Step 3: Get concept data
    stock_concepts = {}
    if not args.skip_concepts:
        stock_concepts = get_concept_boards()

    # Step 4: Batch classify
    logger.info(f"Starting classification with batch_size={args.batch_size}...")

    all_results = []
    batch_data = []

    for _, row in stocks_df.iterrows():
        code = row["code"]
        batch_data.append({
            "code": code,
            "name": row["name"],
            "sw_industry": stock_industry.get(code, ""),
            "concepts": stock_concepts.get(code, []),
        })

        if len(batch_data) >= args.batch_size:
            batch_idx = len(all_results) // args.batch_size + 1
            results = classify_batch_with_llm(batch_data, batch_idx)
            all_results.extend(results)
            batch_data = []
            time.sleep(1)  # Rate limit between batches

    # Process remaining
    if batch_data:
        batch_idx = len(all_results) // args.batch_size + 1
        results = classify_batch_with_llm(batch_data, batch_idx)
        all_results.extend(results)

    # Step 5: Save results
    result_df = save_classification(all_results, stocks_df, stock_concepts,
                                    stock_industry, db_path)

    # Print summary
    print(f"\n{'='*60}")
    print(f"Classification Complete: {len(result_df)} stocks")
    print(f"{'='*60}")
    print(f"\n大类分布:")
    print(result_df["major_category"].value_counts().to_string())
    print(f"\nTop 20 小类:")
    print(result_df["minor_category"].value_counts().head(20).to_string())


if __name__ == "__main__":
    main()
