"""EMA20 intraday T strategy API."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.strategy import ema_t_trader as ema_t

router = APIRouter(prefix="/api/ema-t", tags=["ema-t"])


class EmaTParamsReq(BaseModel):
    codes: list[str] = Field(default_factory=lambda: ema_t.DEFAULT_CODES.copy())
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME
    initial_cash: Optional[float] = None
    ema_span: int = 20
    threshold_pct: float = 3.0
    required_crosses: int = 2
    t_lot: int = 100
    initial_lots: int = 5
    max_daily_t: int = 5
    lookback_days: int = 10
    entry_wait_minutes: int = 0
    stop_open_before_close_minutes: int = 0
    execution_adapter: str = "paper"
    t_enabled_codes: Optional[list[str]] = None

    def strategy_params(self) -> dict:
        return {
            "codes": self.codes,
            "ema_span": self.ema_span,
            "threshold_pct": self.threshold_pct,
            "required_crosses": self.required_crosses,
            "t_lot": self.t_lot,
            "initial_lots": self.initial_lots,
            "max_daily_t": self.max_daily_t,
            "lookback_days": self.lookback_days,
            "entry_wait_minutes": self.entry_wait_minutes,
            "stop_open_before_close_minutes": self.stop_open_before_close_minutes,
            "execution_adapter": self.execution_adapter,
            "t_enabled_codes": self.t_enabled_codes,
        }


class EnsureAccountReq(EmaTParamsReq):
    reset: bool = False
    backfill: bool = True


class SyncTradingViewReq(BaseModel):
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    reset: bool = True
    backfill: bool = True


@router.on_event("startup")
async def startup():
    ema_t.init_ema_t_tables()


@router.get("/defaults")
def defaults():
    watchlist = ema_t.discover_tradingview_a_share_watchlist()
    codes = watchlist.get("codes") or ema_t.DEFAULT_CODES
    return {
        "codes": codes,
        "start_date": ema_t.month_start(),
        "end_date": ema_t.market_today().isoformat(),
        "account_name": ema_t.DEFAULT_ACCOUNT_NAME,
        "ema_span": 20,
        "threshold_pct": 3.0,
        "required_crosses": 2,
        "t_lot": 100,
        "initial_lots": 5,
        "max_daily_t": 5,
        "entry_wait_minutes": 0,
        "stop_open_before_close_minutes": 0,
        "execution_adapter": "paper",
        "t_enabled_codes": codes,
        "tradingview_watchlist": watchlist,
    }


@router.get("/tradingview-watchlist")
def tradingview_watchlist():
    return ema_t.discover_tradingview_a_share_watchlist()


@router.get("/tradingview-sync/preview")
def tradingview_sync_preview():
    return ema_t.tradingview_sync_preview()


@router.post("/tradingview-sync")
def sync_tradingview_watchlist(req: SyncTradingViewReq):
    return ema_t.sync_tradingview_watchlist(
        start_date=req.start_date,
        end_date=req.end_date,
        reset=req.reset,
        backfill=req.backfill,
    )


@router.get("/readiness")
def readiness(account_name: str = ema_t.DEFAULT_ACCOUNT_NAME):
    return ema_t.realtime_readiness(account_name)


@router.get("/execution-adapter/status")
def execution_adapter_status(adapter: str = "paper"):
    return ema_t.execution_adapter_status(adapter)


@router.get("/quote-provider/status")
def quote_provider_status(provider: Optional[str] = None):
    return ema_t.quote_provider_status(provider)


@router.get("/quote-feed/status")
def quote_feed_status(codes: Optional[str] = None):
    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return ema_t.quote_feed_status(codes=code_list)


@router.get("/live-evidence")
def live_evidence(limit: int = 20, window_minutes: int = 5, adapter: str = "broker", include_current: bool = True):
    return ema_t.live_evidence_status(
        limit=limit,
        window_minutes=window_minutes,
        adapter=adapter,
        include_current=include_current,
    )


@router.get("/quote-provider/preflight")
def quote_provider_preflight(
    provider: Optional[str] = None,
    codes: Optional[str] = None,
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
):
    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return ema_t.quote_provider_preflight(codes=code_list, provider=provider, account_name=account_name)


@router.post("/quote-provider/soak")
def quote_provider_soak(
    provider: str = ema_t.BRIDGE_QUOTE_PROVIDER,
    codes: Optional[str] = None,
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
    samples: int = 3,
    interval_seconds: float = float(ema_t.REALTIME_SCAN_INTERVAL_SECONDS),
):
    from scripts.ema_t_quote_soak import run_quote_soak

    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return run_quote_soak(
        provider=provider,
        codes=code_list,
        account_name=account_name,
        samples=samples,
        interval_seconds=interval_seconds,
    )


@router.get("/broker-bridge/preflight")
def broker_bridge_preflight(
    adapter: str = "broker",
    account_id: Optional[int] = None,
    enforce_runtime_guard: bool = True,
):
    return ema_t.broker_bridge_preflight(
        adapter=adapter,
        account_id=account_id,
        enforce_runtime_guard=enforce_runtime_guard,
    )


@router.get("/broker-account/status")
def broker_account_status(adapter: str = "broker"):
    return ema_t.broker_account_status(adapter=adapter)


@router.get("/broker-account/reconcile")
def broker_account_reconcile(
    adapter: str = "broker",
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
    codes: Optional[str] = None,
):
    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return ema_t.broker_account_reconcile(adapter=adapter, account_name=account_name, codes=code_list)


@router.get("/broker-order-status/status")
def broker_order_status_status(adapter: str = "broker"):
    return ema_t.broker_order_status_status(adapter=adapter)


@router.post("/broker-order-status/reconcile")
def broker_order_status_reconcile(
    adapter: str = "broker",
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
    account_id: Optional[int] = None,
    codes: Optional[str] = None,
):
    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return ema_t.broker_order_status_reconcile(
        adapter=adapter,
        account_name=account_name,
        account_id=account_id,
        codes=code_list,
    )


@router.post("/accounts/ensure")
def ensure_account(req: EnsureAccountReq):
    return ema_t.ensure_account(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        account_name=req.account_name,
        reset=req.reset,
        initial_cash=req.initial_cash,
        raw_params=req.strategy_params(),
        backfill=req.backfill,
    )


@router.post("/accounts/ensure-optimized")
def ensure_optimized_account(req: EnsureAccountReq):
    return ema_t.ensure_optimized_account(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        reset=req.reset,
        initial_cash=req.initial_cash,
        raw_params=req.strategy_params(),
        backfill=req.backfill,
    )


@router.post("/accounts/ensure-win-rate")
def ensure_win_rate_account(req: EnsureAccountReq):
    return ema_t.ensure_win_rate_account(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        reset=req.reset,
        initial_cash=req.initial_cash,
        raw_params=req.strategy_params(),
        backfill=req.backfill,
    )


@router.post("/accounts/ensure-robust")
def ensure_robust_account(req: EnsureAccountReq):
    return ema_t.ensure_robust_account(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        reset=req.reset,
        initial_cash=req.initial_cash,
        raw_params=req.strategy_params(),
        backfill=req.backfill,
    )


@router.get("/accounts/current/status")
def current_account_status(account_name: str = ema_t.DEFAULT_ACCOUNT_NAME):
    return ema_t.current_account_status(account_name)


@router.get("/accounts/managed/status")
def managed_accounts_status(compact: bool = False):
    return ema_t.managed_accounts_status(compact=compact)


@router.post("/accounts/managed/run-live")
def run_managed_live():
    return ema_t.run_managed_accounts_live(trigger="manual_api")


@router.get("/scan-runs")
def scan_runs(limit: int = 20):
    return ema_t.scan_runtime_status(limit)


@router.get("/quote-audit")
def quote_audit(limit: int = 200):
    return ema_t.quote_audit_status(limit)


@router.get("/runtime-advice")
def runtime_advice():
    return ema_t.runtime_advice()


@router.get("/shadow-report")
def shadow_report(trade_date: Optional[str] = None, limit: int = 200):
    return ema_t.shadow_report(trade_date=trade_date, limit=limit)


@router.get("/realtime-diagnostics")
def realtime_diagnostics(trade_date: Optional[str] = None, limit: int = 120):
    return ema_t.realtime_diagnostics(trade_date=trade_date, limit=limit)


@router.get("/realtime-audit")
def realtime_audit(trade_date: Optional[str] = None, limit: int = 160):
    from app.core.scheduler import get_ema_t_scheduler_status

    return ema_t.realtime_paper_audit(
        trade_date=trade_date,
        scheduler_status=get_ema_t_scheduler_status(),
        limit=limit,
    )


@router.get("/session-acceptance")
def session_acceptance(
    trade_date: Optional[str] = None,
    window_minutes: int = 5,
    limit: int = 1000,
):
    return ema_t.rolling_session_acceptance(
        trade_date=trade_date,
        window_minutes=window_minutes,
        limit=limit,
    )


@router.get("/session-acceptance/snapshots")
def session_acceptance_snapshots(trade_date: Optional[str] = None, limit: int = 50):
    return ema_t.session_acceptance_snapshots(trade_date=trade_date, limit=limit)


@router.post("/session-acceptance/snapshots")
def record_session_acceptance_snapshot(window_minutes: int = 5, trigger: str = "manual_api"):
    return ema_t.record_session_acceptance_snapshot(trigger=trigger, window_minutes=window_minutes)


@router.get("/paper-champion")
def paper_champion():
    return ema_t.paper_champion_report()


@router.get("/live-admission")
def live_admission(adapter: str = "broker", quote_audit_limit: int = 240):
    return ema_t.live_admission_status(adapter=adapter, quote_audit_limit=quote_audit_limit)


@router.get("/go-live-report")
def go_live_report(adapter: str = "broker", window_minutes: int = 5, quote_audit_limit: int = 240):
    from app.core.scheduler import get_ema_t_scheduler_status

    return ema_t.go_live_readiness_report(
        adapter=adapter,
        window_minutes=window_minutes,
        quote_audit_limit=quote_audit_limit,
        scheduler_status=get_ema_t_scheduler_status(),
    )


@router.post("/go-live-report")
def record_go_live_report(adapter: str = "broker", window_minutes: int = 5, quote_audit_limit: int = 240):
    from app.core.scheduler import get_ema_t_scheduler_status

    return ema_t.record_go_live_readiness_report(
        trigger="manual_api",
        adapter=adapter,
        window_minutes=window_minutes,
        quote_audit_limit=quote_audit_limit,
        scheduler_status=get_ema_t_scheduler_status(),
    )


@router.get("/go-live-report/snapshots")
def go_live_report_snapshots(trade_date: Optional[str] = None, limit: int = 50):
    return ema_t.go_live_report_snapshots(trade_date=trade_date, limit=limit)


@router.post("/bridge-rehearsal")
def bridge_rehearsal(
    adapter: str = "broker",
    account_name: str = ema_t.DEFAULT_ACCOUNT_NAME,
    codes: Optional[str] = None,
    send_order: bool = False,
):
    code_list = [item.strip() for item in codes.split(",")] if codes else None
    return ema_t.bridge_contract_rehearsal(
        adapter=adapter,
        account_name=account_name,
        codes=code_list,
        send_order=send_order,
    )


@router.get("/realtime-scheduler/status")
def realtime_scheduler_status():
    from app.core.scheduler import get_ema_t_scheduler_status

    return get_ema_t_scheduler_status()


@router.post("/realtime-scheduler/toggle")
def toggle_realtime_scheduler(enabled: bool = True):
    from app.core.scheduler import set_ema_t_scheduler_enabled

    return set_ema_t_scheduler_enabled(enabled)


@router.get("/accounts/{account_id}/status")
def account_status(account_id: int):
    return ema_t.account_status(account_id)


@router.post("/accounts/{account_id}/run-live")
def run_live(account_id: int):
    return ema_t.run_account_realtime_scan(account_id)


@router.post("/accounts/{account_id}/rebuild")
def rebuild_account(account_id: int, req: EmaTParamsReq):
    # Keep the route shape available for future UI settings edits. Rebuild is
    # delegated through ensure_account so account cash, seed lots, state, and
    # cycle audit data are reset consistently.
    return ema_t.ensure_account(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        account_name=req.account_name,
        reset=True,
        initial_cash=req.initial_cash,
        raw_params=req.strategy_params(),
        backfill=True,
    )


@router.post("/backtest")
def backtest(req: EmaTParamsReq):
    return ema_t.simulate_strategy(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        raw_params=req.strategy_params(),
        initial_cash=req.initial_cash,
    )


@router.post("/optimize")
def optimize(req: EmaTParamsReq):
    return ema_t.optimize_strategy(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        base_params=req.strategy_params(),
    )


@router.post("/optimization-report")
def optimization_report(req: EmaTParamsReq):
    return ema_t.optimization_report(
        codes=req.codes,
        start_date=req.start_date,
        end_date=req.end_date,
        base_params=req.strategy_params(),
    )
