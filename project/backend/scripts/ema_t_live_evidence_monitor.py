#!/usr/bin/env python3
"""Collect EMA-T 5s runtime evidence from the running API.

The monitor is read-only. It polls the lightweight feed status plus the
admission gates and writes one JSONL sample per interval so a paper/shadow
session can be reviewed before any broker promotion.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


MARKET_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_API_BASE = "http://127.0.0.1:8000"


def _now_iso() -> str:
    return datetime.now(MARKET_TZ).isoformat(timespec="seconds")


def _api_json(api_base: str, path: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    url = f"{api_base.rstrip('/')}{path}{query}"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"API response must be an object: {path}")
    return payload


def _compact_sample(sample: dict[str, Any]) -> dict[str, Any]:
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


def collect_sample(api_base: str, window_minutes: int, limit: int, adapter: str) -> dict[str, Any]:
    sample: dict[str, Any] = {"sample_at": _now_iso()}
    endpoints = {
        "quote_feed": ("/api/ema-t/quote-feed/status", {}),
        "quote_preflight": ("/api/ema-t/quote-provider/preflight", {"provider": "bridge"}),
        "realtime_diagnostics": ("/api/ema-t/realtime-diagnostics", {"limit": limit}),
        "session_acceptance": ("/api/ema-t/session-acceptance", {"window_minutes": window_minutes, "limit": 1000}),
        "live_admission": ("/api/ema-t/live-admission", {"adapter": adapter, "quote_audit_limit": limit}),
    }
    errors: dict[str, str] = {}
    for key, (path, params) in endpoints.items():
        try:
            sample[key] = _api_json(api_base, path, params=params)
        except Exception as exc:
            sample[key] = None
            errors[key] = str(exc)
    if errors:
        sample["errors"] = errors
    sample["compact"] = _compact_sample(sample)
    return sample


def summarize(samples: list[dict[str, Any]]) -> dict[str, Any]:
    latest = samples[-1]["compact"] if samples else {}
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
        "ready": bool(latest.get("session_ready") and latest.get("publisher_alive") and latest.get("quote_data_status") == "fresh"),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect EMA-T 5s live evidence from the running API.")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--output", default=None)
    parser.add_argument("--interval-seconds", type=float, default=5.0)
    parser.add_argument("--duration-seconds", type=float, default=300.0)
    parser.add_argument("--samples", type=int, default=0, help="Fixed sample count; overrides duration when positive.")
    parser.add_argument("--window-minutes", type=int, default=5)
    parser.add_argument("--limit", type=int, default=240)
    parser.add_argument("--adapter", default="broker")
    parser.add_argument("--require-ready", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_path = Path(args.output).expanduser() if args.output else None
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
    target_samples = args.samples if args.samples > 0 else max(1, int(args.duration_seconds // max(args.interval_seconds, 0.1)))
    samples: list[dict[str, Any]] = []
    for index in range(target_samples):
        sample = collect_sample(args.api_base, args.window_minutes, args.limit, args.adapter)
        samples.append(sample)
        line = json.dumps(sample, ensure_ascii=False)
        if output_path:
            with output_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        print(json.dumps(sample["compact"], ensure_ascii=False), flush=True)
        if index + 1 < target_samples:
            time.sleep(max(0.1, args.interval_seconds))
    summary = summarize(samples)
    if output_path:
        summary_path = output_path.with_suffix(output_path.suffix + ".summary.json")
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        summary["output"] = str(output_path)
        summary["summary_path"] = str(summary_path)
    print(json.dumps({"summary": summary}, ensure_ascii=False), flush=True)
    return 0 if (summary["ready"] or not args.require_ready) else 1


if __name__ == "__main__":
    raise SystemExit(main())
