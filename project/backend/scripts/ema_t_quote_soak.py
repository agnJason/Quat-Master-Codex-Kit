#!/usr/bin/env python3
"""Measure whether the EMA-T quote provider is truly 5s-ready."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.strategy import ema_t_trader as ema_t


SleepFn = Callable[[float], None]


def _selected_codes(codes: list[str] | None, account_name: str) -> list[str]:
    normalized = ema_t.normalize_codes(codes or [])
    if normalized:
        return normalized
    return ema_t._preflight_codes(None, account_name)


def _thresholds(interval_seconds: float) -> dict[str, Any]:
    return {
        "poll_interval_seconds": interval_seconds,
        "target_interval_seconds": ema_t.REALTIME_SCAN_INTERVAL_SECONDS,
        "max_quote_age_seconds": ema_t.FRESH_QUOTE_MAX_AGE_SECONDS,
        "min_quote_fresh_rate": ema_t.LIVE_MIN_QUOTE_FRESH_RATE,
        "max_update_gap_seconds": ema_t.QUOTE_UPDATE_MAX_GAP_SECONDS,
        "min_update_rate": ema_t.QUOTE_UPDATE_MIN_ADVANCE_RATE,
    }


def run_quote_soak(
    *,
    provider: str = ema_t.BRIDGE_QUOTE_PROVIDER,
    codes: list[str] | None = None,
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
    samples: int = 24,
    interval_seconds: float = float(ema_t.REALTIME_SCAN_INTERVAL_SECONDS),
    sleep_fn: SleepFn = time.sleep,
) -> dict[str, Any]:
    selected_codes = _selected_codes(codes, account_name)
    generated_at = ema_t._now_iso()
    provider_status = ema_t.quote_provider_status(provider)
    rows: list[dict[str, Any]] = []
    fetch_errors: list[dict[str, Any]] = []
    reasons: list[str] = []
    warnings: list[str] = []

    if samples < 2:
        return {
            "success": False,
            "ready": False,
            "status": "fail",
            "action": "increase_samples",
            "generated_at": generated_at,
            "provider": provider,
            "codes": selected_codes,
            "sample_count": samples,
            "reasons": ["At least two samples are required to measure quote timestamp updates."],
            "thresholds": _thresholds(interval_seconds),
        }

    if not selected_codes:
        return {
            "success": True,
            "ready": False,
            "status": "fail",
            "action": "fix_watchlist",
            "generated_at": generated_at,
            "provider": provider,
            "provider_status": provider_status,
            "codes": [],
            "sample_count": samples,
            "reasons": ["No stock codes are available for quote soak testing."],
            "thresholds": _thresholds(interval_seconds),
        }

    if not provider_status.get("ready"):
        reasons.append(provider_status.get("message") or "Quote provider is not ready.")

    observed_started_at: str | None = None
    observed_finished_at: str | None = None
    provider_name = str(provider_status.get("provider") or provider)
    for index in range(samples):
        sample_started_mono = time.monotonic()
        sample_now = ema_t.market_now()
        observed_started_at = observed_started_at or sample_now.isoformat()
        observed_finished_at = sample_now.isoformat()
        quotes: dict[str, dict[str, Any]] = {}
        if provider_status.get("ready"):
            try:
                quotes = ema_t.fetch_realtime_quotes(selected_codes, provider_name)
            except Exception as exc:  # pragma: no cover - defensive adapter boundary
                fetch_errors.append({"sample": index + 1, "error": str(exc)})

        for code in selected_codes:
            check = ema_t._quote_freshness_check(code, quotes.get(code), sample_now)
            rows.append(
                {
                    **check,
                    "scan_run_id": index + 1,
                    "created_at": sample_now.isoformat(),
                }
            )

        if index < samples - 1 and interval_seconds > 0:
            elapsed = time.monotonic() - sample_started_mono
            sleep_fn(max(0.0, interval_seconds - elapsed))

    quote_summary = ema_t._quote_audit_summary_from_rows(rows)
    update_summary = ema_t._quote_update_cadence_summary_from_rows(rows)
    market_session = ema_t._is_market_session_now(ema_t.market_now())
    fresh_rate = quote_summary.get("fresh_rate")

    if fetch_errors:
        reasons.append(f"Quote provider raised {len(fetch_errors)} fetch error(s).")
    if not market_session:
        reasons.append("Outside A-share trading session; live quote update cadence cannot be proven now.")
    if provider_status.get("ready") and not fetch_errors:
        if fresh_rate is None or fresh_rate < ema_t.LIVE_MIN_QUOTE_FRESH_RATE:
            reasons.append(f"Quote fresh rate {fresh_rate if fresh_rate is not None else '-'}% is below live SLA.")
        if not update_summary.get("ok"):
            max_gap = update_summary.get("max_update_gap_seconds")
            reasons.append(f"Quote timestamp update gap {max_gap if max_gap is not None else '-'}s is not 5s-ready.")

    if not provider_status.get("ready") or fetch_errors:
        status = "fail"
        action = "fix_quote_provider"
    elif not market_session:
        status = "hold"
        action = "wait_market_session"
    elif reasons:
        status = "fail"
        action = "fix_quote_provider"
    else:
        status = "pass"
        action = "quote_soak_ready"
        reasons.append("Quote provider sustained 5s-ready timestamp updates for the soak window.")

    if provider_name == ema_t.DEFAULT_QUOTE_PROVIDER:
        warnings.append("Tencent public snapshot quotes are for paper/shadow observation only.")

    return {
        "success": True,
        "ready": status == "pass",
        "status": status,
        "action": action,
        "generated_at": generated_at,
        "provider": provider_name,
        "provider_status": provider_status,
        "codes": selected_codes,
        "sample_count": samples,
        "interval_seconds": interval_seconds,
        "observed_started_at": observed_started_at,
        "observed_finished_at": observed_finished_at,
        "market_session": market_session,
        "quote_summary": quote_summary,
        "quote_update_summary": update_summary,
        "fetch_errors": fetch_errors,
        "reasons": reasons,
        "warnings": warnings,
        "thresholds": _thresholds(interval_seconds),
    }


def _print_text(result: dict[str, Any]) -> None:
    update = result.get("quote_update_summary") or {}
    quote = result.get("quote_summary") or {}

    def fmt(value: Any, suffix: str = "") -> str:
        return "-" if value is None else f"{value}{suffix}"

    print(f"EMA-T Quote Soak @ {result.get('generated_at')}")
    print(f"Provider: {result.get('provider')} | Status: {result.get('status')} | Ready: {result.get('ready')}")
    print(f"Codes: {', '.join(result.get('codes') or [])}")
    print(f"Samples: {result.get('sample_count')} every {result.get('interval_seconds')}s")
    print(
        "Quote: "
        f"fresh_rate={fmt(quote.get('fresh_rate'), '%')}, "
        f"max_age={fmt(quote.get('max_age_seconds'), 's')}, "
        f"update_rate={fmt(update.get('overall_update_rate'), '%')}, "
        f"max_update_gap={fmt(update.get('max_update_gap_seconds'), 's')}"
    )
    print("")
    for reason in result.get("reasons") or []:
        print(f"- {reason}")
    for warning in result.get("warnings") or []:
        print(f"- Warning: {warning}")


def main() -> int:
    parser = argparse.ArgumentParser(description="EMA-T 5s quote-provider soak test")
    parser.add_argument("--provider", default=ema_t.BRIDGE_QUOTE_PROVIDER)
    parser.add_argument("--codes", default="", help="comma-separated stock codes; default uses account/watchlist")
    parser.add_argument("--account-name", default=ema_t.DEFAULT_ACCOUNT_NAME)
    parser.add_argument("--samples", type=int, default=24)
    parser.add_argument("--interval-seconds", type=float, default=float(ema_t.REALTIME_SCAN_INTERVAL_SECONDS))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output", default="", help="optional JSON output path")
    args = parser.parse_args()

    code_list = [item.strip() for item in str(args.codes or "").split(",") if item.strip()]
    result = run_quote_soak(
        provider=args.provider,
        codes=code_list,
        account_name=args.account_name,
        samples=args.samples,
        interval_seconds=args.interval_seconds,
    )
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        _print_text(result)
    return 0 if result.get("success") and result.get("ready") else 1


if __name__ == "__main__":
    raise SystemExit(main())
