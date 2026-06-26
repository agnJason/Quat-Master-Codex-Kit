"""
Focused portfolio backtest for higher win-rate variants.

This imports the reusable engine from simulate_chinext_beater.py, but only runs
the baseline and the new quality-breakout variants so iteration stays fast.

Run:
    python3 backend/scripts/backtest_win_rate_variants.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

import simulate_chinext_beater as sim


ROOT_DIR = Path(__file__).resolve().parent.parent
REPORT_PATH = ROOT_DIR / "data" / "win_rate_variant_report.md"
SWEEP_PATH = ROOT_DIR / "data" / "win_rate_variant_sweep.csv"
TRADES_PATH = ROOT_DIR / "data" / "win_rate_variant_trades.csv"
NAV_PATH = ROOT_DIR / "data" / "win_rate_variant_nav.csv"


SELECTED_NAMES = {
    "growth_breakout_8",
    "quality_breakout_8_20d",
    "quality_breakout_12_20d",
    "quality_breakout_8_runner",
    "quality_breakout_10_takeprofit",
    "growth_breakout_8_profit_floor",
    "growth_breakout_8_high_win",
    "growth_breakout_8_strict_market",
    "growth_breakout_5_high_win",
    "growth_breakout_8_trailing",
    "growth_breakout_8_floor_trail",
}


def pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def write_report(results: list[dict], selected: dict, benchmark: dict) -> None:
    lines = [
        "# Higher Win-Rate Variant Backtest",
        "",
        "Selection rule: first require total return above ChiNext and max drawdown better than ChiNext; then prefer win rate.",
        "",
        "## Variant Sweep",
        "",
        "| config | total | annual | sharpe | maxDD | win | avg trade | round trips | exposure |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            "| {name} | {total} | {annual} | {sharpe:.2f} | {dd} | {win} | {avg} | {trips} | {exp} |".format(
                name=r["config"].name,
                total=pct(r["total_return"]),
                annual=pct(r["annual_return"]),
                sharpe=r["sharpe"],
                dd=pct(r["max_drawdown"]),
                win=pct(r["win_rate"]),
                avg=pct(r["avg_trade_ret"]),
                trips=r["n_round_trips"],
                exp=pct(r["avg_exposure"]),
            )
        )

    lines.extend(
        [
            "",
            "## Benchmark Gate",
            "",
            "| item | selected | ChiNext 399006 | pass |",
            "|---|---:|---:|---|",
            f"| total return | {pct(selected['total_return'])} | {pct(benchmark['total_return'])} | {'yes' if selected['total_return'] > benchmark['total_return'] else 'no'} |",
            f"| max drawdown | {pct(selected['max_drawdown'])} | {pct(benchmark['max_drawdown'])} | {'yes' if selected['max_drawdown'] > benchmark['max_drawdown'] else 'no'} |",
            f"| win rate | {pct(selected['win_rate'])} | n/a | selected metric |",
            "",
            "## Selected Variant",
            "",
            f"Selected: `{selected['config'].name}`.",
            "",
        ]
    )

    sells = selected["trades"][selected["trades"]["side"] == "sell"].copy()
    if not sells.empty:
        reason_stats = (
            sells.groupby("reason")
            .agg(
                trades=("pnl", "size"),
                win=("pnl", lambda x: (x > 0).mean()),
                avg_return=("ret_pct", "mean"),
                pnl=("pnl", "sum"),
            )
            .sort_values("pnl", ascending=False)
            .reset_index()
        )
        lines.extend(
            [
                "| reason | trades | win | avg return | pnl |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for _, row in reason_stats.iterrows():
            lines.append(
                f"| {row['reason']} | {int(row['trades'])} | {pct(row['win'])} | {pct(row['avg_return'])} | {row['pnl']:.0f} |"
            )

    lines.extend(
        [
            "",
            "## Caveats",
            "",
            "- This is still in-sample research on the local SQLite database.",
            "- Higher win rate usually means cutting runners earlier; the report keeps the original baseline for comparison.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    start_date = "2024-06-03"
    end_date = "2026-06-11"
    print("loading data...", flush=True)
    bars, index_daily_raw = sim.load_data("2023-09-01", end_date)
    print(f"bars: {len(bars)}", flush=True)
    print("computing features...", flush=True)
    bars = sim.compute_features(bars)
    index_daily = sim.compute_index_features(index_daily_raw)
    breadth = sim.compute_breadth(bars)

    date_counts = bars.groupby("trade_date")["code"].nunique()
    trade_dates = [
        d
        for d in sorted(date_counts.index)
        if start_date <= d <= end_date and date_counts.loc[d] >= 4_500
    ]
    benchmark = sim.benchmark_metrics(index_daily, "399006", start_date, end_date, trade_dates)
    print(f"benchmark total={pct(benchmark['total_return'])} dd={pct(benchmark['max_drawdown'])}", flush=True)

    configs = [cfg for cfg in sim.CONFIGS if cfg.name in SELECTED_NAMES]
    results = []
    for cfg in configs:
        print(f"backtesting {cfg.name}...", flush=True)
        result = sim.backtest(bars, index_daily, breadth, cfg, start_date, end_date)
        results.append(result)
        print(
            f"{cfg.name:30s} total={pct(result['total_return']):>8s} "
            f"dd={pct(result['max_drawdown']):>8s} win={pct(result['win_rate']):>8s} "
            f"trades={result['n_round_trips']}",
            flush=True,
        )

    selected = max(
        results,
        key=lambda r: (
            r["total_return"] > benchmark["total_return"],
            r["max_drawdown"] > benchmark["max_drawdown"],
            r["win_rate"],
            r["total_return"],
        ),
    )

    sweep = pd.DataFrame(
        [
            {
                "config": r["config"].name,
                "total_return": r["total_return"],
                "annual_return": r["annual_return"],
                "sharpe": r["sharpe"],
                "max_drawdown": r["max_drawdown"],
                "win_rate": r["win_rate"],
                "avg_trade_ret": r["avg_trade_ret"],
                "round_trips": r["n_round_trips"],
                "avg_exposure": r["avg_exposure"],
            }
            for r in results
        ]
    )
    sweep.to_csv(SWEEP_PATH, index=False)
    selected["trades"].to_csv(TRADES_PATH, index=False)
    selected["nav"].to_csv(NAV_PATH, index=False)
    write_report(results, selected, benchmark)
    print(f"selected: {selected['config'].name}", flush=True)
    print(f"report: {REPORT_PATH}", flush=True)


if __name__ == "__main__":
    main()
