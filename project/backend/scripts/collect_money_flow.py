"""
Collect money flow data for all active stocks.
This is a long-running process (~1 req/sec, ~5000 stocks = ~1.5 hours).

Usage:
    cd backend
    python -m scripts.collect_money_flow [--top N]
"""

import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.data.collector import DataCollector
from loguru import logger


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=None,
                        help="Only collect for top N stocks (by code)")
    args = parser.parse_args()

    collector = DataCollector()
    codes = collector._get_active_codes()

    if args.top:
        codes = codes[:args.top]

    logger.info(f"Collecting money flow for {len(codes)} stocks...")
    collector.collect_money_flow(codes=codes, days=120)


if __name__ == "__main__":
    main()
