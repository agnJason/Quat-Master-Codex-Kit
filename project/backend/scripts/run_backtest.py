"""
Run a backtest with the momentum strategy.

Usage:
    cd backend
    source venv/bin/activate
    python -m scripts.run_backtest
"""

import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.backtest.engine import BacktestEngine
from app.strategy.momentum import momentum_strategy
from loguru import logger


def main():
    logger.info("=== Running Momentum Strategy Backtest ===")

    engine = BacktestEngine(initial_cash=1_000_000)

    # Reset strategy counter
    momentum_strategy._counter = 0

    result = engine.run(
        strategy_fn=momentum_strategy,
        start_date="2024-03-01",
        end_date="2026-04-30",
    )

    # Print summary (exclude nav_history for brevity)
    summary = {k: v for k, v in result.items() if k != "nav_history"}
    logger.info(f"Results: {json.dumps(summary, indent=2)}")

    # Save full results
    output_path = Path(__file__).parent.parent / "data" / "backtest_result.json"
    with open(output_path, "w") as f:
        json.dump(result, f, indent=2)
    logger.info(f"Full results saved to: {output_path}")


if __name__ == "__main__":
    main()
