"""ChiNext-beater refresh service.

This module is intentionally limited to refreshing research artifacts. It runs
the offline backtest/report script and never sends live or paper-trading orders.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

from app.core.config import BASE_DIR, DATA_DIR


STATUS_PATH = DATA_DIR / "chinext_beater_refresh_status.json"
REPORT_PATH = DATA_DIR / "chinext_beater_report.md"
SWEEP_PATH = DATA_DIR / "chinext_beater_sweep.csv"
CANDIDATES_PATH = DATA_DIR / "chinext_beater_latest_candidates.csv"

_refresh_lock = threading.Lock()
_running = False


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tail(text: str, max_chars: int = 4000) -> str:
    return text[-max_chars:] if text else ""


def _file_mtime(path: Path) -> str | None:
    if not path.exists():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def _default_status() -> dict[str, Any]:
    return {
        "running": False,
        "status": "idle",
        "trigger": None,
        "started_at": None,
        "finished_at": None,
        "returncode": None,
        "message": "No ChiNext-beater refresh has run in this process.",
        "stdout_tail": "",
        "stderr_tail": "",
        "report_generated_at": _file_mtime(REPORT_PATH),
        "sweep_generated_at": _file_mtime(SWEEP_PATH),
        "candidates_generated_at": _file_mtime(CANDIDATES_PATH),
    }


def _write_status(status: dict[str, Any]) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


def get_chinext_refresh_status() -> dict[str, Any]:
    if STATUS_PATH.exists():
        try:
            status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception:
            status = _default_status()
    else:
        status = _default_status()

    status["running"] = bool(_running)
    status["report_generated_at"] = _file_mtime(REPORT_PATH)
    status["sweep_generated_at"] = _file_mtime(SWEEP_PATH)
    status["candidates_generated_at"] = _file_mtime(CANDIDATES_PATH)
    return status


def _reserve_refresh(trigger: str) -> tuple[bool, dict[str, Any]]:
    global _running

    with _refresh_lock:
        if _running:
            status = get_chinext_refresh_status()
            status["accepted"] = False
            status["message"] = "ChiNext-beater refresh is already running."
            return False, status

        _running = True
        status = {
            **_default_status(),
            "running": True,
            "status": "running",
            "trigger": trigger,
            "started_at": _now(),
            "message": "Refreshing ChiNext-beater reports and candidates.",
        }
        _write_status(status)
        return True, status


def _execute_reserved_refresh(status: dict[str, Any]) -> dict[str, Any]:
    global _running

    try:
        result = subprocess.run(
            [sys.executable, "-u", "scripts/simulate_chinext_beater.py"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=1800,
        )
        success = result.returncode == 0
        status = {
            **status,
            "running": False,
            "status": "success" if success else "failed",
            "finished_at": _now(),
            "returncode": result.returncode,
            "message": "ChiNext-beater refresh complete." if success else "ChiNext-beater refresh failed.",
            "stdout_tail": _tail(result.stdout),
            "stderr_tail": _tail(result.stderr),
            "report_generated_at": _file_mtime(REPORT_PATH),
            "sweep_generated_at": _file_mtime(SWEEP_PATH),
            "candidates_generated_at": _file_mtime(CANDIDATES_PATH),
        }
        if success:
            logger.info("[ChiNextRefresh] complete")
        else:
            logger.error(f"[ChiNextRefresh] failed: {status['stderr_tail']}")
    except subprocess.TimeoutExpired as exc:
        status = {
            **status,
            "running": False,
            "status": "timeout",
            "finished_at": _now(),
            "returncode": None,
            "message": "ChiNext-beater refresh timed out after 1800 seconds.",
            "stdout_tail": _tail(exc.stdout if isinstance(exc.stdout, str) else ""),
            "stderr_tail": _tail(exc.stderr if isinstance(exc.stderr, str) else ""),
            "report_generated_at": _file_mtime(REPORT_PATH),
            "sweep_generated_at": _file_mtime(SWEEP_PATH),
            "candidates_generated_at": _file_mtime(CANDIDATES_PATH),
        }
        logger.error("[ChiNextRefresh] timeout")
    except Exception as exc:
        status = {
            **status,
            "running": False,
            "status": "error",
            "finished_at": _now(),
            "returncode": None,
            "message": f"ChiNext-beater refresh error: {exc}",
            "stdout_tail": "",
            "stderr_tail": str(exc),
            "report_generated_at": _file_mtime(REPORT_PATH),
            "sweep_generated_at": _file_mtime(SWEEP_PATH),
            "candidates_generated_at": _file_mtime(CANDIDATES_PATH),
        }
        logger.error(f"[ChiNextRefresh] error: {exc}")
    finally:
        with _refresh_lock:
            _running = False
            _write_status(status)

    status["accepted"] = True
    return status


def refresh_chinext_beater(trigger: str = "manual") -> dict[str, Any]:
    """Run the refresh synchronously unless another refresh is already running."""
    accepted, status = _reserve_refresh(trigger)
    if not accepted:
        return status
    return _execute_reserved_refresh(status)


def start_chinext_refresh_background(trigger: str = "manual") -> dict[str, Any]:
    """Start a background refresh and return immediately."""
    accepted, status = _reserve_refresh(trigger)
    if not accepted:
        return status

    thread = threading.Thread(
        target=_execute_reserved_refresh,
        args=(status,),
        daemon=True,
    )
    thread.start()
    return {
        **status,
        "accepted": True,
        "message": "ChiNext-beater refresh started.",
    }
