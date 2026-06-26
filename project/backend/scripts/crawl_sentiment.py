#!/usr/bin/env python3
"""
Sentiment data collection script.
Usage:
    python -m scripts.crawl_sentiment --mode all
    python -m scripts.crawl_sentiment --mode news --pages 5
    python -m scripts.crawl_sentiment --mode forum --stocks 600519,000858
    python -m scripts.crawl_sentiment --mode report
    python -m scripts.crawl_sentiment --mode stats
"""

import sys
import argparse
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger
from app.data.crawlers.sentiment_collector import SentimentCollector


def main():
    parser = argparse.ArgumentParser(description="Crawl financial sentiment data")
    parser.add_argument("--mode", choices=["all", "news", "forum", "report", "stats"],
                        default="all", help="Collection mode")
    parser.add_argument("--pages", type=int, default=3, help="Number of pages to crawl")
    parser.add_argument("--stocks", type=str, default="",
                        help="Comma-separated stock codes for forum crawling")
    parser.add_argument("--db", type=str, default=None, help="Database file path")

    args = parser.parse_args()

    # Configure logging
    logger.remove()
    logger.add(sys.stderr, level="INFO",
               format="<green>{time:HH:mm:ss}</green> | <level>{level:8}</level> | {message}")

    collector = SentimentCollector(db_path=args.db)
    stock_codes = [s.strip() for s in args.stocks.split(",") if s.strip()] or None

    if args.mode == "stats":
        stats = collector.get_stats()
        print("\n=== Database Statistics ===")
        for table, count in stats.items():
            print(f"  {table}: {count}")
        return

    if args.mode == "all":
        collector.collect_all(stock_codes=stock_codes, news_pages=args.pages,
                             forum_pages=args.pages, report_pages=args.pages)
    elif args.mode == "news":
        collector.collect_all_news(pages=args.pages)
    elif args.mode == "forum":
        collector.collect_forum_posts(stock_codes=stock_codes, pages=args.pages)
    elif args.mode == "report":
        collector.collect_research_reports(pages=args.pages)


if __name__ == "__main__":
    main()
