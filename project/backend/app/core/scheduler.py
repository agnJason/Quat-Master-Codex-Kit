"""
Scheduler - Automated daily tasks.

Jobs:
1. 9:25 Mon-Fri: Run auction strategy for all paper accounts
2. 14:30 Mon-Fri: Refresh ChiNext-beater intraday preview
3. 15:35 Mon-Fri: Update daily K-line data + take NAV snapshots
4. 15:40 Mon-Fri: Collect valuation data (PE/PB) + north flow
5. 15:50 Mon-Fri: Refresh ChiNext-beater research reports and candidates
6. 16:05 Mon-Fri: Refresh Beta Value after-close recommendations
"""

import os
import threading
from datetime import datetime, time

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
_started = False
SCHEDULER_CATCHUP_ENV = "QUAT_DISABLE_SCHEDULER_CATCHUP"
EMA_T_SCAN_JOB_SPECS = [
    ("ema_t_live_scan_0930", CronTrigger(hour=9, minute="30-59", second="*/5", day_of_week="mon-fri")),
    ("ema_t_live_scan_10", CronTrigger(hour=10, minute="*", second="*/5", day_of_week="mon-fri")),
    ("ema_t_live_scan_1130", CronTrigger(hour=11, minute="0-30", second="*/5", day_of_week="mon-fri")),
    ("ema_t_live_scan_pm", CronTrigger(hour="13-14", minute="*", second="*/5", day_of_week="mon-fri")),
]
EMA_T_SCAN_JOB_IDS = [job_id for job_id, _trigger in EMA_T_SCAN_JOB_SPECS]
EMA_T_ACCEPTANCE_JOB_SPECS = [
    ("ema_t_acceptance_0930", CronTrigger(hour=9, minute="30-59", second=30, day_of_week="mon-fri")),
    ("ema_t_acceptance_10", CronTrigger(hour=10, minute="*", second=30, day_of_week="mon-fri")),
    ("ema_t_acceptance_1130", CronTrigger(hour=11, minute="0-30", second=30, day_of_week="mon-fri")),
    ("ema_t_acceptance_pm", CronTrigger(hour="13-14", minute="*", second=30, day_of_week="mon-fri")),
]
EMA_T_ACCEPTANCE_JOB_IDS = [job_id for job_id, _trigger in EMA_T_ACCEPTANCE_JOB_SPECS]
EMA_T_GO_LIVE_REPORT_JOB_SPECS = [
    ("ema_t_go_live_0935", CronTrigger(hour=9, minute=35, second=15, day_of_week="mon-fri")),
    ("ema_t_go_live_1005", CronTrigger(hour=10, minute=5, second=15, day_of_week="mon-fri")),
    ("ema_t_go_live_1305", CronTrigger(hour=13, minute=5, second=15, day_of_week="mon-fri")),
    ("ema_t_go_live_1450", CronTrigger(hour=14, minute=50, second=15, day_of_week="mon-fri")),
]
EMA_T_GO_LIVE_REPORT_JOB_IDS = [job_id for job_id, _trigger in EMA_T_GO_LIVE_REPORT_JOB_SPECS]


def startup_catchup_disabled() -> bool:
    """Return whether startup missed-task catch-up is disabled."""
    return os.getenv(SCHEDULER_CATCHUP_ENV) == "1"


def job_auction_scan():
    """9:25 - Scan auction data and run strategies."""
    logger.info("[Scheduler] 9:25 - Running auction scanner...")
    try:
        # Step 1: Run auction scanner (fetch live auction data)
        from scripts.auction_scanner import main as run_scanner
        scan_result = run_scanner()
        if scan_result:
            logger.info(f"[Scheduler] Auction scan: {scan_result.get('count', 0)} signals found")
        else:
            logger.info("[Scheduler] Auction scan: no result")
    except Exception as e:
        logger.error(f"[Scheduler] Auction scan failed: {e}")

    # Step 2: Run strategies for paper accounts (sell yesterday + buy today)
    logger.info("[Scheduler] Running strategies for all accounts...")
    try:
        from app.strategy.paper_executor import run_all_accounts
        results = run_all_accounts()
        for r in results:
            status = "OK" if r.get("success") else "FAIL"
            logger.info(f"  [{status}] {r['name']}: buys={r.get('n_buys',0)}, sells={r.get('n_sells',0)}")
    except Exception as e:
        logger.error(f"[Scheduler] Strategy run failed: {e}")


def job_update_daily_data():
    """15:35 - Update daily K-line data from Tencent."""
    logger.info("[Scheduler] 15:35 - Updating daily K-line data...")
    try:
        import subprocess
        import sys
        from app.core.config import BASE_DIR
        script = BASE_DIR / "scripts" / "update_daily.py"
        result = subprocess.run(
            [sys.executable, "-m", "scripts.update_daily"],
            cwd=str(BASE_DIR),
            capture_output=True, text=True, timeout=1800
        )
        if result.returncode == 0:
            logger.info("[Scheduler] Daily data update complete")
        else:
            logger.error(f"[Scheduler] Update failed: {result.stderr[-500:]}")
    except Exception as e:
        logger.error(f"[Scheduler] Update error: {e}")


def job_take_snapshots():
    """15:40 - Take NAV snapshots for all paper accounts."""
    logger.info("[Scheduler] 15:40 - Taking NAV snapshots...")
    try:
        from app.models import paper_trading as pt
        accounts = pt.get_accounts()
        today = datetime.now().strftime("%Y-%m-%d")
        for acc in accounts:
            if acc["status"] == "active":
                pt.take_snapshot(acc["id"], today)
                logger.info(f"  Snapshot taken for: {acc['name']}")
    except Exception as e:
        logger.error(f"[Scheduler] Snapshot error: {e}")


def job_collect_valuation():
    """15:45 - Collect PE/PB/MV + North flow."""
    logger.info("[Scheduler] 15:45 - Collecting valuation & north flow...")
    try:
        from app.data.collector import DataCollector
        collector = DataCollector()
        collector.collect_north_flow(days=5)
        # Valuation takes ~3min, run in thread
        threading.Thread(target=collector.collect_valuation, daemon=True).start()
    except Exception as e:
        logger.error(f"[Scheduler] Valuation error: {e}")


def job_chinext_intraday_preview():
    """14:30 - Refresh ChiNext-beater intraday preview from realtime quotes."""
    logger.info("[Scheduler] 14:30 - Refreshing ChiNext-beater intraday preview...")
    try:
        from app.strategy.chinext_intraday_preview import refresh_intraday_preview

        status = refresh_intraday_preview(trigger="scheduler")
        if status.get("status") in {"success", "no_candidates"}:
            logger.info(f"[Scheduler] ChiNext intraday preview: {status.get('message')}")
        elif status.get("accepted") is False and status.get("running"):
            logger.info("[Scheduler] ChiNext intraday preview skipped; another preview is already running")
        else:
            logger.error(f"[Scheduler] ChiNext intraday preview failed: {status.get('message')}")
    except Exception as e:
        logger.error(f"[Scheduler] ChiNext intraday preview error: {e}")


def job_chinext_beater_refresh():
    """15:50 - Refresh ChiNext-beater backtest reports and latest candidates."""
    logger.info("[Scheduler] 15:50 - Refreshing ChiNext-beater research outputs...")
    try:
        from app.strategy.chinext_refresh import refresh_chinext_beater

        status = refresh_chinext_beater(trigger="scheduler")
        if status.get("status") == "success":
            lines = [line for line in status.get("stdout_tail", "").splitlines() if line.strip()]
            logger.info(f"[Scheduler] ChiNext-beater refresh complete\n{chr(10).join(lines[-8:])}")
        elif status.get("accepted") is False and status.get("running"):
            logger.info("[Scheduler] ChiNext-beater refresh skipped; another refresh is already running")
        else:
            logger.error(f"[Scheduler] ChiNext-beater refresh failed: {status.get('message')}")
    except Exception as e:
        logger.error(f"[Scheduler] ChiNext-beater refresh error: {e}")


def job_beta_value_recommendations():
    """16:05 - Refresh Beta Value after-close recommendations."""
    logger.info("[Scheduler] 16:05 - Refreshing Beta Value recommendations...")
    try:
        from app.strategy.beta_value_recommender import refresh_beta_value_recommendations

        status = refresh_beta_value_recommendations(trigger="scheduler")
        if status.get("status") == "success":
            logger.info(f"[Scheduler] Beta Value refresh complete: {status.get('message')}")
        elif status.get("accepted") is False and status.get("running"):
            logger.info("[Scheduler] Beta Value refresh skipped; another refresh is already running")
        else:
            logger.error(f"[Scheduler] Beta Value refresh failed: {status.get('message')}")
    except Exception as e:
        logger.error(f"[Scheduler] Beta Value refresh error: {e}")


def job_agents_trade():
    """9:30 & 14:45 - AI Agents make trading decisions."""
    logger.info("[Scheduler] Running AI Agents...")
    try:
        from app.strategy.ai_agents import run_all_agents
        results = run_all_agents()
        for agent, r in results.items():
            if "error" in r:
                logger.error(f"  {agent}: {r['error']}")
            else:
                logger.info(f"  {agent}: buys={len(r.get('buys',[]))}, sells={len(r.get('sells',[]))}")
    except Exception as e:
        logger.error(f"[Scheduler] Agents failed: {e}")


def job_agents_review():
    """15:30 - AI Agents post-market review."""
    logger.info("[Scheduler] AI Agents reviewing...")
    try:
        from app.strategy.ai_agents import agents_review
        agents_review()
    except Exception as e:
        logger.error(f"[Scheduler] Agents review failed: {e}")


def job_ema_t_live_scan():
    """Intraday - scan managed EMA T paper accounts from realtime quotes."""
    now_time = datetime.now().time()
    in_session = (
        time(9, 30) <= now_time <= time(11, 30)
        or time(13, 0) <= now_time <= time(14, 59, 59)
    )
    if not in_session:
        return

    logger.info("[Scheduler] EMA T live scan...")
    try:
        from app.strategy.ema_t_trader import run_managed_accounts_live
        result = run_managed_accounts_live(trigger="scheduler")
        if result.get("success"):
            logger.info(
                f"[Scheduler] EMA T: accounts={result.get('n_accounts', 0)}, "
                f"quotes={result.get('processed_quotes', 0)}, actions={result.get('n_success', 0)}"
            )
        else:
            logger.warning(f"[Scheduler] EMA T skipped: {result.get('error')}")
    except Exception as e:
        logger.error(f"[Scheduler] EMA T live scan failed: {e}")


def job_ema_t_acceptance_snapshot():
    """Intraday - persist rolling EMA T session acceptance evidence."""
    now_time = datetime.now().time()
    in_session = (
        time(9, 30) <= now_time <= time(11, 30)
        or time(13, 0) <= now_time <= time(14, 59, 59)
    )
    if not in_session:
        return

    try:
        from app.strategy.ema_t_trader import record_session_acceptance_snapshot

        result = record_session_acceptance_snapshot(trigger="scheduler", window_minutes=5)
        acceptance = result.get("acceptance") or {}
        summary = acceptance.get("summary") or {}
        logger.info(
            f"[Scheduler] EMA T session gate: {acceptance.get('status')} "
            f"scans={summary.get('scan_runs')}/{summary.get('min_required_runs')}"
        )
    except Exception as e:
        logger.error(f"[Scheduler] EMA T session acceptance failed: {e}")


def job_ema_t_go_live_report_snapshot():
    """Intraday - persist a full EMA T go-live readiness evidence pack."""
    now_time = datetime.now().time()
    in_session = (
        time(9, 30) <= now_time <= time(11, 30)
        or time(13, 0) <= now_time <= time(14, 59, 59)
    )
    if not in_session:
        return

    try:
        from app.strategy.ema_t_trader import record_go_live_readiness_report

        result = record_go_live_readiness_report(trigger="scheduler", window_minutes=5)
        report = result.get("report") or {}
        logger.info(
            f"[Scheduler] EMA T go-live report: {report.get('status')} "
            f"shadow={report.get('shadow_ready')} live={report.get('live_ready')}"
        )
    except Exception as e:
        logger.error(f"[Scheduler] EMA T go-live report failed: {e}")


def start_scheduler():
    """Start the scheduler. Called once at app startup."""
    global _started
    if _started:
        return

    # 9:25 Mon-Fri: Auction scan + run strategies
    scheduler.add_job(
        job_auction_scan,
        CronTrigger(hour=9, minute=25, day_of_week="mon-fri"),
        id="auction_scan",
        replace_existing=True,
    )

    # 15:35 Mon-Fri: Update daily data
    scheduler.add_job(
        job_update_daily_data,
        CronTrigger(hour=15, minute=35, day_of_week="mon-fri"),
        id="update_daily",
        replace_existing=True,
    )

    # 15:40 Mon-Fri: Take snapshots
    scheduler.add_job(
        job_take_snapshots,
        CronTrigger(hour=15, minute=40, day_of_week="mon-fri"),
        id="take_snapshots",
        replace_existing=True,
    )

    # 15:45 Mon-Fri: Collect valuation
    scheduler.add_job(
        job_collect_valuation,
        CronTrigger(hour=15, minute=45, day_of_week="mon-fri"),
        id="collect_valuation",
        replace_existing=True,
    )

    # 14:30 Mon-Fri: Refresh ChiNext-beater intraday preview
    scheduler.add_job(
        job_chinext_intraday_preview,
        CronTrigger(hour=14, minute=30, day_of_week="mon-fri"),
        id="chinext_intraday_preview",
        replace_existing=True,
    )

    # 15:50 Mon-Fri: Refresh ChiNext-beater research outputs
    scheduler.add_job(
        job_chinext_beater_refresh,
        CronTrigger(hour=15, minute=50, day_of_week="mon-fri"),
        id="chinext_beater_refresh",
        replace_existing=True,
    )

    # 16:05 Mon-Fri: Refresh Beta Value recommendations
    scheduler.add_job(
        job_beta_value_recommendations,
        CronTrigger(hour=16, minute=5, day_of_week="mon-fri"),
        id="beta_value_recommendations",
        replace_existing=True,
    )

    # 9:30 Mon-Fri: AI Agents morning trading
    scheduler.add_job(
        job_agents_trade,
        CronTrigger(hour=9, minute=30, day_of_week="mon-fri"),
        id="agents_morning",
        replace_existing=True,
    )

    # 14:45 Mon-Fri: AI Agents afternoon trading
    scheduler.add_job(
        job_agents_trade,
        CronTrigger(hour=14, minute=45, day_of_week="mon-fri"),
        id="agents_afternoon",
        replace_existing=True,
    )

    # 15:30 Mon-Fri: AI Agents review
    scheduler.add_job(
        job_agents_review,
        CronTrigger(hour=15, minute=30, day_of_week="mon-fri"),
        id="agents_review",
        replace_existing=True,
    )

    # Trading-session 5s quote scan for the EMA20 做T paper account.
    for job_id, trigger in EMA_T_SCAN_JOB_SPECS:
        scheduler.add_job(
            job_ema_t_live_scan,
            trigger,
            id=job_id,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    # Trading-session rolling acceptance snapshots for the EMA20 做T paper account.
    for job_id, trigger in EMA_T_ACCEPTANCE_JOB_SPECS:
        scheduler.add_job(
            job_ema_t_acceptance_snapshot,
            trigger,
            id=job_id,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    # Key in-session go-live evidence packs for promotion review.
    for job_id, trigger in EMA_T_GO_LIVE_REPORT_JOB_SPECS:
        scheduler.add_job(
            job_ema_t_go_live_report_snapshot,
            trigger,
            id=job_id,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    scheduler.start()
    _started = True
    logger.info(f"[Scheduler] Started with {len(scheduler.get_jobs())} jobs:")
    logger.info("  - 09:25 Auction scan + run strategies")
    logger.info("  - 09:30 AI Agents morning trade")

    # Check if we missed today's tasks and need to catch up.
    # Dev sessions can disable this to avoid long startup jobs holding SQLite locks.
    if startup_catchup_disabled():
        logger.info(f"[Scheduler] Startup catch-up disabled by {SCHEDULER_CATCHUP_ENV}=1")
    else:
        _check_missed_tasks()
    logger.info("  - 14:30 Refresh ChiNext-beater intraday preview")
    logger.info("  - 14:45 AI Agents afternoon trade")
    logger.info("  - 15:30 AI Agents review")
    logger.info("  - 09:30-14:59 EMA T 5s live scan")
    logger.info("  - 09:30-14:59 EMA T 1m session acceptance snapshots")
    logger.info("  - 09:35/10:05/13:05/14:50 EMA T go-live evidence reports")
    logger.info("  - 15:35 Update daily K-line data")
    logger.info("  - 15:40 Take NAV snapshots")
    logger.info("  - 15:45 Collect valuation + north flow")
    logger.info("  - 15:50 Refresh ChiNext-beater reports")
    logger.info("  - 16:05 Refresh Beta Value recommendations")


def _check_missed_tasks():
    """On startup, check if we missed today's scheduled tasks and run them."""
    import threading
    from datetime import datetime, time

    now = datetime.now()
    weekday = now.weekday()
    if weekday >= 5:  # Weekend
        return

    current_time = now.time()

    def _catchup():
        import time as _time
        _time.sleep(3)  # Wait for app to fully start

        # If we missed 9:25 auction scan (now is after 9:25)
        if current_time > time(9, 25):
            logger.info("[Scheduler] Catching up: missed auction scan")
            try:
                job_auction_scan()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup auction scan failed: {e}")

        # If we missed 9:30 agents (now is after 9:30)
        if current_time > time(9, 30):
            logger.info("[Scheduler] Catching up: missed agents morning trade")
            try:
                job_agents_trade()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup agents failed: {e}")

        # If we missed 14:30 ChiNext intraday preview, only catch up before close
        if time(14, 30) < current_time < time(15, 0):
            logger.info("[Scheduler] Catching up: missed ChiNext intraday preview")
            try:
                job_chinext_intraday_preview()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup ChiNext intraday preview failed: {e}")

        # If we missed 15:35 update (now is after 15:35)
        if current_time > time(15, 35):
            logger.info("[Scheduler] Catching up: missed daily data update")
            try:
                job_update_daily_data()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup update failed: {e}")

        # If we missed 15:40 snapshots
        if current_time > time(15, 40):
            try:
                job_take_snapshots()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup snapshots failed: {e}")

        # If we missed 15:50 ChiNext-beater refresh
        if current_time > time(15, 50):
            try:
                job_chinext_beater_refresh()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup ChiNext refresh failed: {e}")

        # If we missed 16:05 Beta Value refresh
        if current_time > time(16, 5):
            try:
                job_beta_value_recommendations()
            except Exception as e:
                logger.error(f"[Scheduler] Catchup Beta Value refresh failed: {e}")

    threading.Thread(target=_catchup, daemon=True).start()
    logger.info("[Scheduler] Checking for missed tasks...")


def get_scheduler_status() -> dict:
    """Get scheduler status for API."""
    jobs = []
    for job in scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "next_run": str(job.next_run_time) if job.next_run_time else None,
            "trigger": str(job.trigger),
        })
    return {
        "running": scheduler.running,
        "jobs": jobs,
        "startup_catchup_disabled": startup_catchup_disabled(),
        "startup_catchup_env": SCHEDULER_CATCHUP_ENV,
    }


def get_ema_t_scheduler_status() -> dict:
    """Return EMA-T specific 5s scheduler state plus recent scan health."""
    def collect_jobs(job_ids: list[str]) -> list[dict]:
        items = []
        for job_id in job_ids:
            job = scheduler.get_job(job_id)
            items.append({
                "id": job_id,
                "exists": job is not None,
                "enabled": bool(job and job.next_run_time),
                "next_run": str(job.next_run_time) if job and job.next_run_time else None,
                "trigger": str(job.trigger) if job else None,
            })
        return items

    job_items = collect_jobs(EMA_T_SCAN_JOB_IDS)
    acceptance_job_items = collect_jobs(EMA_T_ACCEPTANCE_JOB_IDS)
    go_live_job_items = collect_jobs(EMA_T_GO_LIVE_REPORT_JOB_IDS)
    acceptance_snapshots = None
    go_live_reports = None
    try:
        from app.strategy.ema_t_trader import go_live_report_snapshots, session_acceptance_snapshots

        acceptance_snapshots = session_acceptance_snapshots(limit=20)
        go_live_reports = go_live_report_snapshots(limit=20)
    except Exception as exc:
        acceptance_snapshots = {"success": False, "error": str(exc)}
        go_live_reports = {"success": False, "error": str(exc)}

    scan_status = None
    quote_audit = None
    try:
        from app.strategy.ema_t_trader import quote_audit_status, scan_runtime_status

        scan_status = scan_runtime_status(5)
        quote_audit = quote_audit_status(120)
    except Exception as exc:
        scan_status = {"success": False, "error": str(exc)}

    existing_jobs = [item for item in job_items if item["exists"]]
    enabled_jobs = [item for item in job_items if item["enabled"]]
    return {
        "success": bool(existing_jobs),
        "running": scheduler.running,
        "enabled": bool(existing_jobs) and len(enabled_jobs) == len(existing_jobs),
        "interval_seconds": 5,
        "startup_catchup_disabled": startup_catchup_disabled(),
        "startup_catchup_env": SCHEDULER_CATCHUP_ENV,
        "job_ids": EMA_T_SCAN_JOB_IDS,
        "jobs": job_items,
        "acceptance_job_ids": EMA_T_ACCEPTANCE_JOB_IDS,
        "acceptance_jobs": acceptance_job_items,
        "acceptance_enabled": bool(acceptance_job_items) and all(item["enabled"] for item in acceptance_job_items),
        "acceptance_latest": (acceptance_snapshots or {}).get("latest") if acceptance_snapshots else None,
        "acceptance_summary": (acceptance_snapshots or {}).get("summary") if acceptance_snapshots else None,
        "go_live_job_ids": EMA_T_GO_LIVE_REPORT_JOB_IDS,
        "go_live_jobs": go_live_job_items,
        "go_live_enabled": bool(go_live_job_items) and all(item["enabled"] for item in go_live_job_items),
        "go_live_latest": (go_live_reports or {}).get("latest") if go_live_reports else None,
        "go_live_summary": (go_live_reports or {}).get("summary") if go_live_reports else None,
        "last_run": (scan_status or {}).get("last_run") if scan_status else None,
        "scan_health": (scan_status or {}).get("health") if scan_status else None,
        "quote_audit_summary": (quote_audit or {}).get("summary") if quote_audit else None,
        "message": (
            "EMA-T backend 5s scheduler is enabled."
            if existing_jobs and len(enabled_jobs) == len(existing_jobs)
            else "EMA-T backend 5s scheduler is paused or not installed."
        ),
    }


def set_ema_t_scheduler_enabled(enabled: bool = True) -> dict:
    """Pause or resume the EMA-T 5s scheduler jobs."""
    missing: list[str] = []
    for job_id in EMA_T_SCAN_JOB_IDS + EMA_T_ACCEPTANCE_JOB_IDS + EMA_T_GO_LIVE_REPORT_JOB_IDS:
        job = scheduler.get_job(job_id)
        if not job:
            missing.append(job_id)
            continue
        if enabled:
            job.resume()
        else:
            job.pause()

    status = get_ema_t_scheduler_status()
    return {
        "success": not missing,
        "requested_enabled": bool(enabled),
        "missing_jobs": missing,
        **status,
    }
