"""Print an EMA-T go-live readiness report.

This script is intended for the first few minutes after the A-share open. It
does not place orders; it reads the paper run evidence and live-admission gates.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib import parse, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.strategy import ema_t_trader as ema_t


def _status_icon(status: str | None) -> str:
    if status in {"pass", "ready", "shadow_ready", "live_ready", "go"}:
        return "OK"
    if status in {"hold", "warmup"}:
        return "HOLD"
    return "BLOCK"


def main() -> None:
    parser = argparse.ArgumentParser(description="EMA-T go-live readiness report")
    parser.add_argument("--adapter", default="broker", help="execution adapter to evaluate")
    parser.add_argument("--window-minutes", type=int, default=5, help="rolling Session Gate window")
    parser.add_argument("--record-snapshot", action="store_true", help="persist one Session Gate snapshot")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000", help="local backend API base URL")
    parser.add_argument("--direct", action="store_true", help="read Python modules directly instead of the running API")
    parser.add_argument("--json", action="store_true", help="print the full JSON report")
    args = parser.parse_args()

    envelope = None
    if not args.direct:
        params = parse.urlencode({
            "adapter": args.adapter,
            "window_minutes": args.window_minutes,
        })
        url = f"{args.api_url.rstrip('/')}/api/ema-t/go-live-report?{params}"
        try:
            req = request.Request(url, method="POST" if args.record_snapshot else "GET")
            with request.urlopen(req, timeout=30) as resp:
                envelope = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"API report unavailable, falling back to direct module read: {exc}", file=sys.stderr)

    if envelope is None:
        envelope = (
            ema_t.record_go_live_readiness_report(
                adapter=args.adapter,
                window_minutes=args.window_minutes,
            )
            if args.record_snapshot
            else ema_t.go_live_readiness_report(
                adapter=args.adapter,
                window_minutes=args.window_minutes,
            )
        )
    if args.json:
        print(json.dumps(envelope, ensure_ascii=False, indent=2, default=str))
        return

    report = envelope.get("report") if isinstance(envelope, dict) and "report" in envelope else envelope
    print(f"EMA-T Go-Live Report @ {report.get('generated_at')}")
    if isinstance(envelope, dict) and envelope.get("report_id"):
        print(f"Saved report id: {envelope.get('report_id')}")
    print(f"Status: {_status_icon(report.get('status'))} {report.get('status')} - {report.get('message')}")
    print(f"Shadow ready: {report.get('shadow_ready')} | Live ready: {report.get('live_ready')}")
    recommended = report.get("recommended") or {}
    print(
        "Recommended: "
        f"shadow={recommended.get('shadow_account') or '-'} "
        f"live={recommended.get('live_account') or '-'} "
        f"champion={recommended.get('champion_account') or '-'}"
    )
    acceptance = report.get("session_acceptance") or {}
    update_summary = acceptance.get("quote_update_summary") or (report.get("realtime_diagnostics") or {}).get("quote_update_summary") or {}
    if update_summary:
        print(
            "Quote 5s: "
            f"ok={update_summary.get('ok')} "
            f"codes={update_summary.get('ok_codes', 0)}/{update_summary.get('sample_codes', 0)} "
            f"max_gap={update_summary.get('max_update_gap_seconds') if update_summary.get('max_update_gap_seconds') is not None else '-'}s "
            f"rate={update_summary.get('overall_update_rate') if update_summary.get('overall_update_rate') is not None else '-'}%"
        )
    print("")
    for check in report.get("checks") or []:
        print(f"[{_status_icon(check.get('status'))}] {check.get('label')}: {check.get('message')}")
    actions = report.get("next_actions") or []
    if actions:
        print("")
        print("Next actions:")
        for action in actions:
            print(f"- {action}")


if __name__ == "__main__":
    main()
