"""
Script to import existing data and collect missing data.

Usage:
    cd backend
    python -m scripts.import_data
"""

import sys
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.data.collector import DataCollector
from loguru import logger


def main():
    logger.info("=== Quat Master Data Import ===")
    collector = DataCollector()

    # Step 1: Import existing data from astock-advisor
    logger.info("Step 1: Importing existing daily bars from astock-advisor...")
    collector.import_existing_data()

    # Step 2: Collect northbound capital flow
    logger.info("Step 2: Collecting northbound capital flow (500 days)...")
    collector.collect_north_flow(days=500)

    # Step 3: Collect today's valuation data (PE/PB/MV)
    logger.info("Step 3: Collecting valuation data...")
    collector.collect_valuation()

    logger.info("=== Import Complete ===")
    logger.info("Note: Money flow collection is slow (1 req/sec per stock).")
    logger.info("Run 'python -m scripts.collect_money_flow' separately for that.")


if __name__ == "__main__":
    main()
