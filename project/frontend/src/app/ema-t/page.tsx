"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { emaTApi, EmaTBacktestResult, EmaTOptimizationPick, EmaTParams } from "@/lib/api";

const STORAGE_ACCOUNT_KEY = "quat-master-ema-t-account-id";

function firstDayOfMonth() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-01`;
}

function normalizeCodes(value: string) {
  return value
    .split(/[,，\s]+/)
    .map((item) => item.replace(/\D/g, "").slice(0, 6))
    .filter((item, index, arr) => item.length === 6 && arr.indexOf(item) === index);
}

function formatMoney(value?: number | null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return `¥${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}

function formatNumber(value?: number | null, digits = 2) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return value.toFixed(digits);
}

function formatPct(value?: number | null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function formatAge(value?: number | null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  if (value < 60) return `${value}s`;
  return `${Math.floor(value / 60)}m`;
}

function formatTime(value?: string | null) {
  return value ? value.slice(5, 19) : "-";
}

function formatDuration(value?: number | null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  if (value < 1000) return `${value}ms`;
  return `${(value / 1000).toFixed(1)}s`;
}

function scanHealthLabel(value?: string | null) {
  if (value === "off_session") return "Off session";
  if (value === "no_run") return "No run";
  if (value === "ok") return "OK";
  if (value === "stale") return "Stale";
  if (value === "error") return "Error";
  return value || "-";
}

function scanHealthColor(status?: string | null, ok?: boolean) {
  if (status === "off_session") return "text-gray-300";
  if (ok) return "text-emerald-300";
  if (status === "error") return "text-red-300";
  return "text-amber-300";
}

function adapterStatusColor(status?: string | null, ready?: boolean) {
  if (status === "paper") return "text-gray-300";
  if (ready) return "text-emerald-300";
  if (status === "unknown_adapter") return "text-red-300";
  return "text-amber-300";
}

function quoteProviderColor(ready?: boolean, status?: string | null) {
  if (ready) return "text-emerald-300";
  if (status === "unknown_provider") return "text-red-300";
  return "text-amber-300";
}

function quoteFeedLabel(status?: string | null, ready?: boolean) {
  if (ready || status === "ready") return "Ready";
  if (status === "partial") return "Partial";
  if (status === "unreachable") return "Down";
  if (status === "not_configured") return "Off";
  return status || "-";
}

function quoteFeedColor(status?: string | null, ready?: boolean) {
  if (ready || status === "ready") return "text-emerald-300";
  if (status === "unreachable") return "text-red-300";
  if (status === "not_configured") return "text-gray-300";
  return "text-amber-300";
}

function quoteFeedDataLabel(status?: string | null) {
  if (status === "fresh") return "Fresh";
  if (status === "stale") return "Stale";
  if (status === "off_session") return "Off";
  if (status === "missing") return "Missing";
  return status || "-";
}

function quoteFeedDataColor(status?: string | null) {
  if (status === "fresh") return "text-emerald-300";
  if (status === "stale" || status === "missing") return "text-red-300";
  if (status === "off_session") return "text-amber-300";
  return "text-gray-300";
}

function quoteProbeLabel(value?: string | null) {
  if (value === "pass") return "Pass";
  if (value === "hold") return "Hold";
  if (value === "fail") return "Fail";
  return value || "-";
}

function quoteProbeColor(value?: string | null) {
  if (value === "pass") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "fail") return "text-red-300";
  return "text-gray-300";
}

function quoteSoakLabel(value?: string | null) {
  if (value === "pass") return "Pass";
  if (value === "hold") return "Hold";
  if (value === "fail") return "Fail";
  return value || "-";
}

function quoteSoakColor(value?: string | null, ready?: boolean) {
  if (ready || value === "pass") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "fail") return "text-red-300";
  return "text-gray-300";
}

function shadowLabel(value?: string | null) {
  if (value === "ready") return "Ready";
  if (value === "hold") return "Hold";
  if (value === "watch") return "Watch";
  if (value === "blocked") return "Blocked";
  if (value === "no_data") return "No data";
  return value || "-";
}

function shadowColor(value?: string | null) {
  if (value === "ready") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "watch") return "text-amber-300";
  if (value === "blocked") return "text-red-300";
  if (value === "no_data") return "text-gray-300";
  return "text-gray-300";
}

function diagnosticsLabel(value?: string | null) {
  if (value === "ready") return "Ready";
  if (value === "off_session") return "Off session";
  if (value === "no_scan") return "No scan";
  if (value === "scan_gap") return "Scan gap";
  if (value === "quote_sla_gap") return "Quote gap";
  if (value === "quote_update_gap") return "Quote 5s gap";
  return value || "-";
}

function diagnosticsColor(value?: string | null, ready?: boolean) {
  if (ready || value === "ready") return "text-emerald-300";
  if (value === "off_session" || value === "no_scan") return "text-gray-300";
  if (value === "scan_gap" || value === "quote_sla_gap" || value === "quote_update_gap") return "text-red-300";
  return "text-amber-300";
}

function auditLabel(value?: string | null) {
  if (value === "ready") return "Ready";
  if (value === "hold") return "Hold";
  if (value === "fail") return "Fail";
  if (value === "pass") return "Pass";
  return value || "-";
}

function auditColor(value?: string | null) {
  if (value === "ready" || value === "pass") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "fail") return "text-red-300";
  return "text-gray-300";
}

function adviceLabel(value?: string | null) {
  if (value === "off_session") return "Off session";
  if (value === "ready") return "Ready";
  if (value === "watch") return "Watch";
  if (value === "pause") return "Pause";
  if (value === "manual") return "Manual";
  return value || "-";
}

function adviceClasses(value?: string | null) {
  if (value === "ready") return "border-emerald-800 bg-emerald-950/30 text-emerald-200";
  if (value === "watch") return "border-amber-800 bg-amber-950/30 text-amber-200";
  if (value === "pause") return "border-red-800 bg-red-950/30 text-red-200";
  if (value === "manual") return "border-fuchsia-800 bg-fuchsia-950/30 text-fuchsia-200";
  return "border-gray-800 bg-gray-950/50 text-gray-300";
}

function admissionLabel(value?: string | null) {
  if (value === "go") return "Go";
  if (value === "hold") return "Hold";
  if (value === "block") return "Block";
  return value || "-";
}

function admissionColor(value?: string | null) {
  if (value === "go") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "block") return "text-red-300";
  return "text-gray-300";
}

function goLiveLabel(value?: string | null) {
  if (value === "live_ready") return "Live ready";
  if (value === "shadow_ready") return "Shadow ready";
  if (value === "hold") return "Hold";
  if (value === "block") return "Block";
  return value || "-";
}

function goLiveColor(value?: string | null) {
  if (value === "live_ready" || value === "shadow_ready") return "text-emerald-300";
  if (value === "hold") return "text-amber-300";
  if (value === "block") return "text-red-300";
  return "text-gray-300";
}

function brokerAccountLabel(value?: string | null) {
  if (value === "ready") return "Ready";
  if (value === "watch") return "Watch";
  if (value === "account_cmd_missing") return "Setup";
  if (value === "error") return "Error";
  if (value === "unsupported_adapter") return "N/A";
  return value || "-";
}

function brokerAccountColor(value?: string | null, ready?: boolean) {
  if (ready || value === "ready") return "text-emerald-300";
  if (value === "error") return "text-red-300";
  if (value === "unsupported_adapter") return "text-gray-300";
  return "text-amber-300";
}

function brokerOrderStatusLabel(value?: string | null, ready?: boolean) {
  if (ready || value === "ready") return "Ready";
  if (value === "order_status_cmd_missing") return "Setup";
  if (value === "unsupported_adapter") return "N/A";
  return value || "-";
}

function brokerOrderStatusColor(value?: string | null, ready?: boolean) {
  if (ready || value === "ready") return "text-emerald-300";
  if (value === "unsupported_adapter") return "text-gray-300";
  return "text-amber-300";
}

function eventStatusColor(value?: string | null) {
  if (value === "success") return "text-emerald-300";
  if (value === "failed") return "text-red-300";
  if (value === "pending") return "text-amber-300";
  return "text-gray-300";
}

function backendSchedulerLabel(enabled?: boolean, running?: boolean) {
  if (!running) return "Stopped";
  return enabled ? "On" : "Paused";
}

function backendSchedulerColor(enabled?: boolean, running?: boolean) {
  if (!running) return "text-red-300";
  return enabled ? "text-emerald-300" : "text-amber-300";
}

function verdictLabel(value?: string | null) {
  if (value === "leader") return "Leader";
  if (value === "tradeable") return "Trade";
  if (value === "drag") return "Drag";
  if (value === "watch") return "Watch";
  if (value === "no_trade") return "No trade";
  return value || "-";
}

function verdictColor(value?: string | null) {
  if (value === "leader" || value === "tradeable") return "text-emerald-300";
  if (value === "drag") return "text-red-300";
  if (value === "watch") return "text-amber-300";
  return "text-gray-300";
}

function phaseLabel(value?: string | null) {
  if (value === "wait_rebuy") return "等回补";
  if (value === "wait_resell") return "等卖回";
  return "中性";
}

function cycleSideLabel(value?: string) {
  if (value === "high_sell") return "高抛";
  if (value === "low_buy") return "低吸";
  return value || "-";
}

function signalLabel(value?: string) {
  if (value === "sell_high") return "高位卖出";
  if (value === "rebuy_avg") return "回踩买回";
  if (value === "buy_low") return "低位买入";
  if (value === "resell_avg") return "回归卖出";
  return value || "-";
}

export default function EmaTPage() {
  const queryClient = useQueryClient();
  const [accountId, setAccountId] = useState<number | null>(() => {
    if (typeof window === "undefined") return null;
    const raw = window.localStorage.getItem(STORAGE_ACCOUNT_KEY);
    const parsed = Number(raw);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
  });
  const [autoRun, setAutoRun] = useState(false);
  const [form, setForm] = useState({
    codes: "603986,001309,600703,000021,600667,603283",
    start_date: firstDayOfMonth(),
    ema_span: "20",
    threshold_pct: "3",
    required_crosses: "2",
    t_lot: "100",
    initial_lots: "5",
    max_daily_t: "5",
    entry_wait_minutes: "0",
    stop_open_before_close_minutes: "0",
  });
  const [lastBacktest, setLastBacktest] = useState<EmaTBacktestResult | null>(null);

  useEffect(() => {
    if (accountId) localStorage.setItem(STORAGE_ACCOUNT_KEY, String(accountId));
  }, [accountId]);

  const payload = useMemo<EmaTParams>(() => ({
    codes: normalizeCodes(form.codes),
    start_date: form.start_date,
    ema_span: Number(form.ema_span) || 20,
    threshold_pct: Number(form.threshold_pct) || 3,
    required_crosses: Number(form.required_crosses) || 2,
    t_lot: Number(form.t_lot) || 100,
    initial_lots: Number(form.initial_lots) || 5,
    max_daily_t: Number(form.max_daily_t) || 5,
    lookback_days: 10,
    entry_wait_minutes: Number(form.entry_wait_minutes) || 0,
    stop_open_before_close_minutes: Number(form.stop_open_before_close_minutes) || 0,
    execution_adapter: "paper",
  }), [form]);

  const currentStatusQuery = useQuery({
    queryKey: ["ema-t-current-status"],
    queryFn: () => emaTApi.getCurrentStatus().then((r) => r.data),
    enabled: !accountId,
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const explicitStatusQuery = useQuery({
    queryKey: ["ema-t-status", accountId],
    queryFn: () => emaTApi.getStatus(accountId as number).then((r) => r.data),
    enabled: Boolean(accountId),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const readinessQuery = useQuery({
    queryKey: ["ema-t-readiness"],
    queryFn: () => emaTApi.getReadiness().then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const managedStatusQuery = useQuery({
    queryKey: ["ema-t-managed-status"],
    queryFn: () => emaTApi.getManagedStatus({ compact: true }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const scanRunsQuery = useQuery({
    queryKey: ["ema-t-scan-runs"],
    queryFn: () => emaTApi.getScanRuns(12).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const quoteAuditQuery = useQuery({
    queryKey: ["ema-t-quote-audit"],
    queryFn: () => emaTApi.getQuoteAudit(160).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const runtimeAdviceQuery = useQuery({
    queryKey: ["ema-t-runtime-advice"],
    queryFn: () => emaTApi.getRuntimeAdvice().then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const liveAdmissionQuery = useQuery({
    queryKey: ["ema-t-live-admission"],
    queryFn: () => emaTApi.getLiveAdmission({ adapter: "broker", quote_audit_limit: 240 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const quotePreflightQuery = useQuery({
    queryKey: ["ema-t-quote-provider-preflight"],
    queryFn: () => emaTApi.preflightQuoteProvider().then((r) => r.data),
    refetchInterval: autoRun ? 15000 : 60000,
  });

  const quoteFeedQuery = useQuery({
    queryKey: ["ema-t-quote-feed-status", payload.codes.join(",")],
    queryFn: () => emaTApi.getQuoteFeedStatus({ codes: payload.codes.join(",") }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const shadowReportQuery = useQuery({
    queryKey: ["ema-t-shadow-report"],
    queryFn: () => emaTApi.getShadowReport({ limit: 200 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const realtimeDiagnosticsQuery = useQuery({
    queryKey: ["ema-t-realtime-diagnostics"],
    queryFn: () => emaTApi.getRealtimeDiagnostics({ limit: 160 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const realtimeAuditQuery = useQuery({
    queryKey: ["ema-t-realtime-audit"],
    queryFn: () => emaTApi.getRealtimeAudit({ limit: 160 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const sessionAcceptanceQuery = useQuery({
    queryKey: ["ema-t-session-acceptance"],
    queryFn: () => emaTApi.getSessionAcceptance({ window_minutes: 5, limit: 1000 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const liveEvidenceQuery = useQuery({
    queryKey: ["ema-t-live-evidence"],
    queryFn: () => emaTApi.getLiveEvidence({ limit: 12, window_minutes: 5, adapter: "broker", include_current: true }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const sessionSnapshotsQuery = useQuery({
    queryKey: ["ema-t-session-snapshots"],
    queryFn: () => emaTApi.getSessionAcceptanceSnapshots({ limit: 40 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const paperChampionQuery = useQuery({
    queryKey: ["ema-t-paper-champion"],
    queryFn: () => emaTApi.getPaperChampion().then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const goLiveReportQuery = useQuery({
    queryKey: ["ema-t-go-live-report"],
    queryFn: () => emaTApi.getGoLiveReport({ adapter: "broker", window_minutes: 5, quote_audit_limit: 240 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const goLiveSnapshotsQuery = useQuery({
    queryKey: ["ema-t-go-live-snapshots"],
    queryFn: () => emaTApi.getGoLiveReportSnapshots({ limit: 20 }).then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const brokerPreflightQuery = useQuery({
    queryKey: ["ema-t-broker-preflight"],
    queryFn: () => emaTApi.preflightBrokerBridge({ adapter: "broker", enforce_runtime_guard: true }).then((r) => r.data),
    refetchInterval: autoRun ? 30000 : 60000,
  });

  const brokerAccountQuery = useQuery({
    queryKey: ["ema-t-broker-account"],
    queryFn: () => emaTApi.getBrokerAccountReconcile({ adapter: "broker" }).then((r) => r.data),
    refetchInterval: autoRun ? 30000 : 60000,
  });

  const brokerOrderStatusQuery = useQuery({
    queryKey: ["ema-t-broker-order-status"],
    queryFn: () => emaTApi.getBrokerOrderStatus({ adapter: "broker" }).then((r) => r.data),
    refetchInterval: autoRun ? 30000 : 60000,
  });

  const backendSchedulerQuery = useQuery({
    queryKey: ["ema-t-realtime-scheduler"],
    queryFn: () => emaTApi.getRealtimeSchedulerStatus().then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 15000,
  });

  const syncPreviewQuery = useQuery({
    queryKey: ["ema-t-tv-sync-preview"],
    queryFn: () => emaTApi.previewTradingViewSync().then((r) => r.data),
    refetchInterval: autoRun ? 5000 : 30000,
  });

  const status = accountId ? explicitStatusQuery.data : currentStatusQuery.data;
  const statusFetching = accountId ? explicitStatusQuery.isFetching : currentStatusQuery.isFetching;
  const activeAccountId = accountId ?? status?.account?.id ?? null;
  const readiness = readinessQuery.data;
  const hasManagedAccount = Boolean(managedStatusQuery.data?.accounts?.some((item) => item.status?.account?.id));
  const hasRunnableAccount = Boolean(activeAccountId || hasManagedAccount);
  const lastScan = scanRunsQuery.data?.last_run;
  const scanHealth = scanRunsQuery.data?.health ?? readiness?.scan_health;
  const adapterStatus = readiness?.execution_adapter_status;
  const brokerPreflight = brokerPreflightQuery.data;
  const brokerPreflightGuardBlocked = Boolean(brokerPreflight?.runtime_guard && !brokerPreflight.runtime_guard.allowed);
  const quoteAuditSummary = quoteAuditQuery.data?.summary ?? liveAdmissionQuery.data?.quote_audit_summary ?? runtimeAdviceQuery.data?.quote_audit_summary;
  const backendScheduler = backendSchedulerQuery.data;

  const ensureMutation = useMutation({
    mutationFn: () => emaTApi.ensureAccount({ ...payload, reset: true, backfill: true }),
    onSuccess: (res) => {
      setAccountId(res.data.account_id);
      queryClient.invalidateQueries({ queryKey: ["ema-t-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-acceptance"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-snapshots"] });
    },
  });

  const syncTvMutation = useMutation({
    mutationFn: () => emaTApi.syncTradingViewWatchlist({
      start_date: payload.start_date,
      reset: true,
      backfill: true,
    }),
    onSuccess: (res) => {
      const optimizedId = res.data.optimized?.account_id;
      const winRateId = res.data.win_rate?.account_id;
      const baselineId = res.data.baseline?.account_id;
      if (optimizedId || winRateId || baselineId) setAccountId(optimizedId || winRateId || baselineId || null);
      if (res.data.optimized?.optimization?.best) setLastBacktest(res.data.optimized.optimization.best);
      queryClient.invalidateQueries({ queryKey: ["ema-t-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-tv-sync-preview"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const ensureWinRateMutation = useMutation({
    mutationFn: () => emaTApi.ensureWinRateAccount({ ...payload, reset: true, backfill: true }),
    onSuccess: (res) => {
      if (res.data.account_id) setAccountId(res.data.account_id);
      if (res.data.optimization?.best) setLastBacktest(res.data.optimization.best);
      queryClient.invalidateQueries({ queryKey: ["ema-t-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const ensureRobustMutation = useMutation({
    mutationFn: () => emaTApi.ensureRobustAccount({ ...payload, reset: true, backfill: true }),
    onSuccess: (res) => {
      if (res.data.account_id) setAccountId(res.data.account_id);
      queryClient.invalidateQueries({ queryKey: ["ema-t-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const ensureOptimizedMutation = useMutation({
    mutationFn: () => emaTApi.ensureOptimizedAccount({ ...payload, reset: true, backfill: true }),
    onSuccess: (res) => {
      if (res.data.account_id) setAccountId(res.data.account_id);
      if (res.data.optimization?.best) setLastBacktest(res.data.optimization.best);
      queryClient.invalidateQueries({ queryKey: ["ema-t-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const liveMutation = useMutation({
    mutationFn: () => emaTApi.runManagedLive(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ema-t-status", activeAccountId] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-quote-provider-preflight"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const orderStatusReconcileMutation = useMutation({
    mutationFn: () => emaTApi.reconcileBrokerOrderStatus({
      adapter: "broker",
      account_id: activeAccountId,
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ema-t-status", activeAccountId] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-current-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-managed-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-readiness"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-broker-order-status"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-shadow-report"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
    },
  });

  const bridgeRehearsalMutation = useMutation({
    mutationFn: () => emaTApi.rehearseBridge({
      adapter: "broker",
      account_name: payload.account_name,
      codes: payload.codes.join(","),
      send_order: false,
    }),
  });

  const quoteSoakMutation = useMutation({
    mutationFn: () => emaTApi.runQuoteSoak({
      provider: "bridge",
      account_name: payload.account_name,
      codes: payload.codes.join(","),
      samples: 3,
      interval_seconds: 5,
    }),
  });

  const schedulerToggleMutation = useMutation({
    mutationFn: (enabled: boolean) => emaTApi.toggleRealtimeScheduler(enabled),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-scheduler"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-scan-runs"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-runtime-advice"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-live-admission"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-diagnostics"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-acceptance"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-snapshots"] });
    },
  });

  const recordSessionSnapshotMutation = useMutation({
    mutationFn: () => emaTApi.recordSessionAcceptanceSnapshot({ window_minutes: 5, trigger: "manual_ui" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-acceptance"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-session-snapshots"] });
      queryClient.invalidateQueries({ queryKey: ["ema-t-realtime-scheduler"] });
    },
  });

  const backtestMutation = useMutation({
    mutationFn: () => emaTApi.backtest(payload),
    onSuccess: (res) => setLastBacktest(res.data),
  });

  const optimizeMutation = useMutation({
    mutationFn: () => emaTApi.optimize(payload),
    onSuccess: (res) => {
      const best = res.data.best;
      if (!best) return;
      setLastBacktest(best);
      setForm((prev) => ({
        ...prev,
        threshold_pct: String(best.params.threshold_pct),
        required_crosses: String(best.params.required_crosses),
        entry_wait_minutes: String(best.params.entry_wait_minutes ?? 0),
        stop_open_before_close_minutes: String(best.params.stop_open_before_close_minutes ?? 0),
      }));
    },
  });

  const optimizationReportMutation = useMutation({
    mutationFn: () => emaTApi.optimizationReport(payload),
  });

  useEffect(() => {
    if (!autoRun || !hasRunnableAccount) return;
    const timer = window.setInterval(() => {
      if (!liveMutation.isPending) liveMutation.mutate();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [autoRun, hasRunnableAccount, liveMutation]);

  const account = status?.account;
  const summary = status?.cycle_summary;
  const displayPnl = summary?.net_pnl ?? summary?.gross_pnl;
  const displayWinRate = summary?.net_win_rate ?? summary?.win_rate;
  const runningText = liveMutation.isPending ? "Scanning" : autoRun ? "Auto 5s" : "Idle";
  const syncNeedsUpdate = syncPreviewQuery.data?.needs_sync;
  const runtimeAdvice = runtimeAdviceQuery.data;
  const liveAdmission = liveAdmissionQuery.data;
  const quotePreflight = quotePreflightQuery.data;
  const shadowReport = shadowReportQuery.data;
  const realtimeDiagnostics = realtimeDiagnosticsQuery.data;
  const realtimeAudit = realtimeAuditQuery.data;
  const sessionAcceptance = sessionAcceptanceQuery.data;
  const liveEvidence = liveEvidenceQuery.data;
  const sessionSnapshots = sessionSnapshotsQuery.data;
  const paperChampion = paperChampionQuery.data;
  const goLiveReport = goLiveReportQuery.data;
  const goLiveSnapshots = goLiveSnapshotsQuery.data;
  const brokerAccount = liveAdmission?.broker_account ?? brokerAccountQuery.data;
  const brokerOrderStatus = liveAdmission?.broker_order_status ?? brokerOrderStatusQuery.data;
  const pendingOrderCount = liveAdmission?.pending_orders?.pending_count
    ?? status?.order_events?.filter((event) => event.status === "pending").length
    ?? 0;
  const orderStatusReconcile = orderStatusReconcileMutation.data?.data;
  const bridgeRehearsal = bridgeRehearsalMutation.data?.data;
  const quoteSoak = quoteSoakMutation.data?.data;
  const quoteProviderStatus = readiness?.quote_provider_status ?? liveAdmission?.quote_provider_status ?? runtimeAdvice?.quote_provider_status;
  const quoteFeedStatus = quoteFeedQuery.data;
  const quoteUpdateSummary = quoteAuditQuery.data?.update_cadence
    ?? liveAdmission?.session_acceptance?.quote_update_summary
    ?? liveAdmission?.quote_update_summary
    ?? runtimeAdvice?.quote_update_summary
    ?? realtimeDiagnostics?.quote_update_summary;
  const optimizationReport = optimizationReportMutation.data?.data;
  const robustPick = optimizationReport?.recommendations.robust;
  const activeTPick = optimizationReport?.recommendations.active_t;
  const selectedDiagnostics = optimizationReport?.per_code_diagnostics?.active_t ?? optimizationReport?.per_code_diagnostics?.robust;
  const diagnosticsInSession = Boolean(realtimeDiagnostics?.market_session);
  const diagnosticsIntervalColor = !realtimeDiagnostics
    ? "text-gray-300"
    : diagnosticsInSession && !realtimeDiagnostics.summary.scan_interval_ok
      ? "text-red-300"
      : diagnosticsInSession
        ? "text-emerald-300"
        : "text-gray-300";
  const diagnosticsSlaColor = !realtimeDiagnostics
    ? "text-gray-300"
    : diagnosticsInSession && !realtimeDiagnostics.summary.quote_sla_ok
      ? "text-red-300"
      : diagnosticsInSession
        ? "text-emerald-300"
        : "text-gray-300";
  const diagnosticsSlaValue = !realtimeDiagnostics
    ? "-"
    : !diagnosticsInSession
      ? "Off session"
      : realtimeDiagnostics.summary.quote_fresh_rate == null
        ? "-"
        : `${realtimeDiagnostics.summary.quote_fresh_rate.toFixed(1)}%`;
  const quoteUpdateColor = !quoteUpdateSummary || !quoteUpdateSummary.sample_codes
    ? "text-gray-300"
    : quoteUpdateSummary.ok
      ? "text-emerald-300"
      : "text-red-300";
  const quoteUpdateValue = !quoteUpdateSummary || !quoteUpdateSummary.sample_codes
    ? "-"
    : `${quoteUpdateSummary.ok_codes}/${quoteUpdateSummary.sample_codes}`;
  const shadowQuoteUpdateSummary = shadowReport?.quote_update_summary;
  const shadowQuoteUpdateColor = !shadowQuoteUpdateSummary || !shadowQuoteUpdateSummary.sample_codes
    ? "text-gray-300"
    : shadowQuoteUpdateSummary.ok
      ? "text-emerald-300"
      : "text-red-300";
  const shadowQuoteUpdateValue = !shadowQuoteUpdateSummary || !shadowQuoteUpdateSummary.sample_codes
    ? "-"
    : `${shadowQuoteUpdateSummary.ok_codes}/${shadowQuoteUpdateSummary.sample_codes}`;
  const liveEvidenceRows = [
    ...(liveEvidence?.current_sample ? [liveEvidence.current_sample] : []),
    ...(liveEvidence?.samples ?? []).slice(-6).reverse(),
  ];

  return (
    <div className="p-6 space-y-6">
      <header className="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">EMA20 做T</h1>
          <p className="text-gray-400 text-sm mt-1">1m EMA20 · 5s实时价触发 · 每日最多 {form.max_daily_t} 次T</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className={`rounded-lg border px-3 py-2 text-sm ${autoRun ? "border-green-700/70 bg-green-950/40 text-green-300" : "border-gray-800 bg-gray-900 text-gray-400"}`}>
            {runningText}
          </span>
          <button
            onClick={() => setAutoRun((v) => !v)}
            disabled={!hasRunnableAccount}
            className="px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-200 hover:bg-gray-700 disabled:opacity-40"
          >
            {autoRun ? "Stop Auto" : "Start Auto"}
          </button>
          <button
            onClick={() => schedulerToggleMutation.mutate(!backendScheduler?.enabled)}
            disabled={schedulerToggleMutation.isPending || !backendScheduler?.success}
            className="px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-200 hover:bg-gray-700 disabled:opacity-40"
          >
            Backend 5s {backendScheduler?.enabled ? "Pause" : "Resume"}
          </button>
          <button
            onClick={() => liveMutation.mutate()}
            disabled={!hasRunnableAccount || liveMutation.isPending}
            className="px-3 py-2 bg-purple-900/50 border border-purple-700/60 rounded-lg text-sm text-purple-200 hover:bg-purple-900/70 disabled:opacity-40"
          >
            Run Managed
          </button>
          <button
            onClick={() => orderStatusReconcileMutation.mutate()}
            disabled={!hasRunnableAccount || orderStatusReconcileMutation.isPending}
            className="px-3 py-2 bg-amber-900/40 border border-amber-700/60 rounded-lg text-sm text-amber-200 hover:bg-amber-900/60 disabled:opacity-40"
          >
            {orderStatusReconcileMutation.isPending ? "Reconciling" : "Reconcile Orders"}
          </button>
          <button
            onClick={() => bridgeRehearsalMutation.mutate()}
            disabled={bridgeRehearsalMutation.isPending || payload.codes.length === 0}
            className="px-3 py-2 bg-slate-800 border border-slate-600 rounded-lg text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
          >
            {bridgeRehearsalMutation.isPending ? "Rehearsing" : "Rehearse Bridge"}
          </button>
          <button
            onClick={() => quoteSoakMutation.mutate()}
            disabled={quoteSoakMutation.isPending || payload.codes.length === 0}
            className="px-3 py-2 bg-slate-800 border border-slate-600 rounded-lg text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
          >
            {quoteSoakMutation.isPending ? "Soaking 5s" : "Quote Soak"}
          </button>
          <button
            onClick={() => ensureMutation.mutate()}
            disabled={ensureMutation.isPending || payload.codes.length === 0}
            className="px-4 py-2 bg-blue-600 rounded-lg text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-40"
          >
            {ensureMutation.isPending ? "Building" : "Rebuild Account"}
          </button>
          <button
            onClick={() => ensureOptimizedMutation.mutate()}
            disabled={ensureOptimizedMutation.isPending || payload.codes.length === 0}
            className="px-4 py-2 bg-emerald-700 rounded-lg text-sm font-medium text-white hover:bg-emerald-600 disabled:opacity-40"
          >
            {ensureOptimizedMutation.isPending ? "Optimizing" : "Build Optimized"}
          </button>
          <button
            onClick={() => ensureWinRateMutation.mutate()}
            disabled={ensureWinRateMutation.isPending || payload.codes.length === 0}
            className="px-4 py-2 bg-teal-700 rounded-lg text-sm font-medium text-white hover:bg-teal-600 disabled:opacity-40"
          >
            {ensureWinRateMutation.isPending ? "Optimizing" : "Build Win-Rate"}
          </button>
          <button
            onClick={() => ensureRobustMutation.mutate()}
            disabled={ensureRobustMutation.isPending || payload.codes.length === 0}
            className="px-4 py-2 bg-cyan-700 rounded-lg text-sm font-medium text-white hover:bg-cyan-600 disabled:opacity-40"
          >
            {ensureRobustMutation.isPending ? "Optimizing" : "Build Robust"}
          </button>
          <button
            onClick={() => syncTvMutation.mutate()}
            disabled={syncTvMutation.isPending}
            className="px-4 py-2 bg-indigo-700 rounded-lg text-sm font-medium text-white hover:bg-indigo-600 disabled:opacity-40"
          >
            {syncTvMutation.isPending ? "Syncing" : "Sync TV List"}
          </button>
        </div>
      </header>

      <section className={`rounded-xl border p-4 ${adviceClasses(runtimeAdvice?.level)}`}>
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs uppercase tracking-wide text-current/70">Runtime Advice</span>
              <span className="rounded-full border border-current/30 px-2 py-0.5 text-xs font-semibold">
                {adviceLabel(runtimeAdvice?.level)}
              </span>
              <span className="rounded-full border border-current/20 px-2 py-0.5 text-xs">
                {runtimeAdvice?.action || "-"}
              </span>
            </div>
            <p className="mt-2 text-sm text-current">{runtimeAdvice?.message || "Loading runtime advice"}</p>
          </div>
          <div className="grid grid-cols-3 gap-2 text-right text-xs">
            <div>
              <p className="text-current/60">Data</p>
              <p className="font-semibold">{runtimeAdvice?.live_data_ready ? "ready" : "hold"}</p>
            </div>
            <div>
              <p className="text-current/60">Exec</p>
              <p className="font-semibold">{runtimeAdvice?.execution_ready ? "ready" : "hold"}</p>
            </div>
            <div>
              <p className="text-current/60">Accounts</p>
              <p className="font-semibold">{runtimeAdvice?.accounts?.length ?? 0}</p>
            </div>
          </div>
        </div>
        {(runtimeAdvice?.warnings?.length || 0) > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {runtimeAdvice?.warnings.slice(0, 3).map((warning) => (
              <span key={warning} className="rounded-lg border border-current/20 px-2 py-1 text-xs text-current/80">
                {warning}
              </span>
            ))}
          </div>
        )}
      </section>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <div className="grid grid-cols-1 md:grid-cols-4 xl:grid-cols-10 gap-3">
          <Field label="Codes" value={form.codes} onChange={(v) => setForm({ ...form, codes: v })} className="md:col-span-2" />
          <Field label="Start" type="date" value={form.start_date} onChange={(v) => setForm({ ...form, start_date: v })} />
          <Field label="EMA" type="number" value={form.ema_span} onChange={(v) => setForm({ ...form, ema_span: v })} />
          <Field label="Band %" type="number" value={form.threshold_pct} onChange={(v) => setForm({ ...form, threshold_pct: v })} />
          <Field label="Crosses" type="number" value={form.required_crosses} onChange={(v) => setForm({ ...form, required_crosses: v })} />
          <Field label="T Lot" type="number" value={form.t_lot} onChange={(v) => setForm({ ...form, t_lot: v })} />
          <Field label="Max T/Day" type="number" value={form.max_daily_t} onChange={(v) => setForm({ ...form, max_daily_t: v })} />
          <Field label="Wait Min" type="number" value={form.entry_wait_minutes} onChange={(v) => setForm({ ...form, entry_wait_minutes: v })} />
          <Field label="Stop Min" type="number" value={form.stop_open_before_close_minutes} onChange={(v) => setForm({ ...form, stop_open_before_close_minutes: v })} />
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            onClick={() => backtestMutation.mutate()}
            disabled={backtestMutation.isPending || payload.codes.length === 0}
            className="px-3 py-2 text-sm bg-gray-800 border border-gray-700 rounded-lg text-gray-200 hover:bg-gray-700 disabled:opacity-40"
          >
            {backtestMutation.isPending ? "Testing" : "Backtest"}
          </button>
          <button
            onClick={() => optimizeMutation.mutate()}
            disabled={optimizeMutation.isPending || payload.codes.length === 0}
            className="px-3 py-2 text-sm bg-emerald-900/50 border border-emerald-700/60 rounded-lg text-emerald-200 hover:bg-emerald-900/70 disabled:opacity-40"
          >
            {optimizeMutation.isPending ? "Optimizing" : "Optimize"}
          </button>
          <button
            onClick={() => optimizationReportMutation.mutate()}
            disabled={optimizationReportMutation.isPending || payload.codes.length === 0}
            className="px-3 py-2 text-sm bg-cyan-900/50 border border-cyan-700/60 rounded-lg text-cyan-200 hover:bg-cyan-900/70 disabled:opacity-40"
          >
            {optimizationReportMutation.isPending ? "Reporting" : "Report"}
          </button>
          {ensureMutation.data?.data.backfill && (
            <span className="px-3 py-2 text-sm rounded-lg border border-gray-800 text-gray-400">
              {ensureMutation.data.data.backfill.processed_bars ?? 0} bars · {ensureMutation.data.data.backfill.n_success ?? 0} orders
            </span>
          )}
          {ensureOptimizedMutation.data?.data.optimization?.best && (
            <span className="px-3 py-2 text-sm rounded-lg border border-emerald-800 text-emerald-300">
              best {ensureOptimizedMutation.data.data.optimization.best.params.threshold_pct}% · {ensureOptimizedMutation.data.data.optimization.best.params.required_crosses}x · wait {ensureOptimizedMutation.data.data.optimization.best.params.entry_wait_minutes ?? 0}m
            </span>
          )}
          {ensureWinRateMutation.data?.data.optimization?.best && (
            <span className="px-3 py-2 text-sm rounded-lg border border-teal-800 text-teal-300">
              win {ensureWinRateMutation.data.data.optimization.best.win_rate ?? "-"}% · {ensureWinRateMutation.data.data.optimization.best.params.required_crosses}x
            </span>
          )}
          {ensureRobustMutation.data?.data.optimization_report?.best && (
            <span className="px-3 py-2 text-sm rounded-lg border border-cyan-800 text-cyan-300">
              robust account {ensureRobustMutation.data.data.optimization_report.best.params?.threshold_pct}% · {ensureRobustMutation.data.data.optimization_report.best.params?.required_crosses}x
            </span>
          )}
          {robustPick && (
            <span className="px-3 py-2 text-sm rounded-lg border border-cyan-800 text-cyan-300">
              robust {robustPick.params?.threshold_pct}% · {robustPick.params?.required_crosses}x · win {robustPick.win_rate ?? "-"}% · {formatMoney(robustPick.total_t_pnl)}
            </span>
          )}
          <span className={`px-3 py-2 text-sm rounded-lg border ${syncNeedsUpdate ? "border-amber-800 text-amber-300" : "border-emerald-800 text-emerald-300"}`}>
            TV sync {syncNeedsUpdate ? "diff" : "ok"}
          </span>
          {syncTvMutation.data?.data.success && (
            <span className="px-3 py-2 text-sm rounded-lg border border-indigo-800 text-indigo-300">
              synced {syncTvMutation.data.data.preview_after?.desired_codes.length ?? 0} codes
            </span>
          )}
        </div>
      </section>

      <div className="grid grid-cols-2 lg:grid-cols-6 gap-4">
        <Metric label="Account" value={account ? `#${account.id}` : "-"} />
        <Metric label="Cash" value={formatMoney(account?.cash)} />
        <Metric label="Cycles" value={`${summary?.closed ?? 0}/${summary?.total ?? 0}`} />
        <Metric label="Net T P&L" value={formatMoney(displayPnl)} color={(displayPnl ?? 0) >= 0 ? "text-red-400" : "text-green-400"} />
        <Metric label="Net Win" value={displayWinRate == null ? "-" : `${displayWinRate.toFixed(1)}%`} />
        <Metric label="Today" value={`${status?.today_limit.opened_cycles ?? 0}/${payload.max_daily_t}`} />
      </div>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <Metric label="TV A股" value={`${readiness?.tradingview_watchlist?.codes?.length ?? payload.codes.length}`} />
          <Metric
            label="Quotes"
            value={readiness?.market_session ? `${readiness.fresh_quotes ?? 0}/${readiness.total_quotes ?? 0}` : "Off session"}
            color={readiness?.live_data_ready ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Admission"
            value={admissionLabel(liveAdmission?.status)}
            color={admissionColor(liveAdmission?.status)}
          />
          <Metric
            label="Go Live"
            value={goLiveLabel(goLiveReport?.status)}
            color={goLiveColor(goLiveReport?.status)}
          />
          <Metric
            label="Go Live Snap"
            value={goLiveSnapshots?.latest ? `${goLiveLabel(goLiveSnapshots.latest.status)} #${goLiveSnapshots.latest.id}` : "-"}
            color={goLiveColor(goLiveSnapshots?.latest?.status)}
          />
          <Metric
            label="Live Gate"
            value={auditLabel(liveAdmission?.session_acceptance?.status)}
            color={auditColor(
              liveAdmission?.session_acceptance?.status === "warmup"
                ? "hold"
                : liveAdmission?.session_acceptance?.status === "ready"
                  ? "pass"
                  : liveAdmission?.session_acceptance?.status,
            )}
          />
          <Metric
            label="Quote SLA"
            value={quoteAuditSummary?.fresh_rate == null ? "-" : `${quoteAuditSummary.fresh_rate.toFixed(1)}%`}
            color={(quoteAuditSummary?.fresh_rate ?? 100) >= 95 ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Quote 5s"
            value={quoteUpdateValue}
            color={quoteUpdateColor}
          />
          <Metric
            label="Max Lag"
            value={formatAge(quoteAuditSummary?.max_age_seconds)}
            color={(quoteAuditSummary?.max_age_seconds ?? 0) <= 15 ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Upd Gap"
            value={formatAge(quoteUpdateSummary?.max_update_gap_seconds)}
            color={(quoteUpdateSummary?.max_update_gap_seconds ?? 0) <= 6 ? quoteUpdateColor : "text-red-300"}
          />
          <Metric label="Adapter" value={readiness?.params?.execution_adapter || payload.execution_adapter || "paper"} />
          <Metric
            label="Quote Provider"
            value={quoteProviderStatus?.provider || readiness?.quote_provider || "-"}
            color={quoteProviderColor(quoteProviderStatus?.ready, quoteProviderStatus?.status)}
          />
          <Metric
            label="Quote Feed"
            value={quoteFeedLabel(quoteFeedStatus?.status, quoteFeedStatus?.ready)}
            color={quoteFeedColor(quoteFeedStatus?.status, quoteFeedStatus?.ready)}
          />
          <Metric
            label="Feed Codes"
            value={quoteFeedStatus ? `${quoteFeedStatus.quote_count}/${quoteFeedStatus.expected_codes}` : "-"}
            color={quoteFeedStatus?.ready ? "text-emerald-300" : quoteFeedStatus?.configured ? "text-amber-300" : "text-gray-300"}
          />
          <Metric
            label="Feed Push"
            value={formatAge(quoteFeedStatus?.last_push_age_seconds)}
            color={quoteFeedStatus?.publisher_alive ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Feed Age"
            value={quoteFeedStatus?.max_age_seconds == null ? quoteFeedDataLabel(quoteFeedStatus?.quote_data_status) : formatAge(quoteFeedStatus.max_age_seconds)}
            color={quoteFeedDataColor(quoteFeedStatus?.quote_data_status)}
          />
          <Metric
            label="Quote Probe"
            value={quoteProbeLabel(quotePreflight?.status)}
            color={quoteProbeColor(quotePreflight?.status)}
          />
          <Metric
            label="Quote Soak"
            value={quoteSoakMutation.isPending ? "Running" : quoteSoakLabel(quoteSoak?.status)}
            color={quoteSoakMutation.isPending ? "text-amber-300" : quoteSoakColor(quoteSoak?.status, quoteSoak?.ready)}
          />
          <Metric
            label="Soak Gap"
            value={formatAge(quoteSoak?.quote_update_summary?.max_update_gap_seconds)}
            color={!quoteSoak ? "text-gray-300" : quoteSoak.ready ? "text-emerald-300" : "text-red-300"}
          />
          <Metric
            label="Soak Rate"
            value={quoteSoak?.quote_update_summary?.overall_update_rate == null ? "-" : `${quoteSoak.quote_update_summary.overall_update_rate.toFixed(1)}%`}
            color={!quoteSoak ? "text-gray-300" : quoteSoak.ready ? "text-emerald-300" : "text-red-300"}
          />
          <Metric
            label="Soak Samples"
            value={quoteSoak ? `${quoteSoak.quote_update_summary?.ok_codes ?? 0}/${quoteSoak.quote_update_summary?.sample_codes ?? 0}` : "-"}
            color={!quoteSoak ? "text-gray-300" : quoteSoak.ready ? "text-emerald-300" : "text-red-300"}
          />
          <Metric
            label="Backend 5s"
            value={backendSchedulerLabel(backendScheduler?.enabled, backendScheduler?.running)}
            color={backendSchedulerColor(backendScheduler?.enabled, backendScheduler?.running)}
          />
          <Metric
            label="Backend Jobs"
            value={`${backendScheduler?.jobs?.filter((job) => job.enabled).length ?? 0}/${backendScheduler?.jobs?.length ?? 0}`}
            color={backendScheduler?.enabled ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Catch-up"
            value={backendScheduler?.startup_catchup_disabled ? "Safe" : "On"}
            color={backendScheduler?.startup_catchup_disabled ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Gate Jobs"
            value={`${backendScheduler?.acceptance_jobs?.filter((job) => job.enabled).length ?? 0}/${backendScheduler?.acceptance_jobs?.length ?? 0}`}
            color={backendScheduler?.acceptance_enabled ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Shadow"
            value={shadowLabel(shadowReport?.readiness)}
            color={shadowColor(shadowReport?.readiness)}
          />
          <Metric
            label="Shadow 5s"
            value={shadowQuoteUpdateValue}
            color={shadowQuoteUpdateColor}
          />
          <Metric
            label="Shadow Actions"
            value={`${shadowReport?.summary.actions ?? 0}/${shadowReport?.summary.successful_actions ?? 0}`}
            color={(shadowReport?.summary.actions ?? 0) === (shadowReport?.summary.successful_actions ?? 0) ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Cadence"
            value={diagnosticsLabel(realtimeDiagnostics?.status)}
            color={diagnosticsColor(realtimeDiagnostics?.status, realtimeDiagnostics?.ready)}
          />
          <Metric
            label="Audit"
            value={realtimeAudit ? `${auditLabel(realtimeAudit.status)} ${realtimeAudit.summary.passed}/${realtimeAudit.summary.checks}` : "-"}
            color={auditColor(realtimeAudit?.status)}
          />
          <Metric
            label="Session Gate"
            value={auditLabel(sessionAcceptance?.status)}
            color={auditColor(sessionAcceptance?.status === "warmup" ? "hold" : sessionAcceptance?.status === "ready" ? "pass" : sessionAcceptance?.status)}
          />
          <Metric
            label="Evidence"
            value={liveEvidence?.ready ? "Ready" : liveEvidence ? "Hold" : "-"}
            color={liveEvidence?.ready ? "text-emerald-300" : liveEvidence ? "text-amber-300" : "text-gray-300"}
          />
          <Metric
            label="Gate Snap"
            value={sessionSnapshots?.latest ? `${auditLabel(sessionSnapshots.latest.status)} #${sessionSnapshots.latest.id}` : "-"}
            color={auditColor(sessionSnapshots?.latest?.status === "ready" ? "pass" : sessionSnapshots?.latest?.status)}
          />
          <Metric
            label="Champion"
            value={paperChampion?.champion?.account_name?.replace("EMA20 做T", "") || "-"}
            color={paperChampion?.champion?.migration_status === "ready" ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Avg 5s"
            value={diagnosticsInSession ? formatAge(realtimeDiagnostics?.scan_interval_summary.avg_interval_seconds) : "-"}
            color={diagnosticsIntervalColor}
          />
          <Metric
            label="P95 5s"
            value={diagnosticsInSession ? formatAge(realtimeDiagnostics?.scan_interval_summary.p95_interval_seconds) : "-"}
            color={diagnosticsIntervalColor}
          />
          <Metric
            label="Scan Cost"
            value={formatDuration(realtimeDiagnostics?.scan_interval_summary.avg_duration_ms)}
            color={(realtimeDiagnostics?.scan_interval_summary.avg_duration_ms ?? 0) <= 1000 ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Diag SLA"
            value={diagnosticsSlaValue}
            color={diagnosticsSlaColor}
          />
          <Metric
            label="Diag Actions"
            value={`${realtimeDiagnostics?.summary.actions ?? 0}/${realtimeDiagnostics?.summary.successful_actions ?? 0}`}
            color={(realtimeDiagnostics?.summary.actions ?? 0) === (realtimeDiagnostics?.summary.successful_actions ?? 0) ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric label="Live Adapter" value={adapterStatus?.status || "-"} color={adapterStatusColor(adapterStatus?.status, adapterStatus?.ready)} />
          <Metric
            label="Risk Limit"
            value={adapterStatus?.risk_limits ? `${adapterStatus.risk_limits.max_order_shares} sh · ${formatMoney(adapterStatus.risk_limits.max_order_notional)}` : "-"}
            color="text-gray-300"
          />
          <Metric
            label="Broker Account"
            value={brokerAccountLabel(brokerAccount?.status)}
            color={brokerAccountColor(brokerAccount?.status, brokerAccount?.ready)}
          />
          <Metric
            label="Broker Cash"
            value={formatMoney(brokerAccount?.cash)}
            color={brokerAccount?.ready ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Guard"
            value={adapterStatus?.runtime_guard_enabled ? "On" : adapterStatus?.mode === "paper" ? "Paper" : "-"}
            color={adapterStatus?.runtime_guard_enabled || adapterStatus?.mode === "paper" ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Bridge"
            value={brokerPreflight?.success ? "OK" : brokerPreflightGuardBlocked ? "Guard" : brokerPreflight?.error ? "Setup" : "-"}
            color={brokerPreflight?.success ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Rehearsal"
            value={bridgeRehearsal ? `${bridgeRehearsal.summary.ok_count}/${bridgeRehearsal.summary.total_count}` : "-"}
            color={!bridgeRehearsal ? "text-gray-300" : bridgeRehearsal.ready ? "text-emerald-300" : "text-amber-300"}
          />
          <Metric
            label="Order Status"
            value={brokerOrderStatusLabel(brokerOrderStatus?.status, brokerOrderStatus?.ready)}
            color={brokerOrderStatusColor(brokerOrderStatus?.status, brokerOrderStatus?.ready)}
          />
          <Metric
            label="Pending Orders"
            value={String(pendingOrderCount)}
            color={pendingOrderCount > 0 ? "text-amber-300" : "text-emerald-300"}
          />
          <Metric
            label="Order Reconcile"
            value={orderStatusReconcile ? `${orderStatusReconcile.applied}/${orderStatusReconcile.pending_count}` : "-"}
            color={!orderStatusReconcile ? "text-gray-300" : orderStatusReconcile.success ? "text-emerald-300" : "text-red-300"}
          />
          <Metric label="Watchlist" value={readiness?.tradingview_watchlist?.watchlist_id ? `#${readiness.tradingview_watchlist.watchlist_id}` : "-"} />
          <Metric label="Sync" value={syncNeedsUpdate ? "Diff" : "OK"} color={syncNeedsUpdate ? "text-amber-300" : "text-emerald-300"} />
          <Metric label="Scan Health" value={scanHealthLabel(scanHealth?.status)} color={scanHealthColor(scanHealth?.status, scanHealth?.ok)} />
          <Metric label="Scan Age" value={formatAge(scanHealth?.last_run_age_seconds)} color={scanHealth?.ok ? "text-emerald-300" : "text-amber-300"} />
          <Metric label="Last Scan" value={formatTime(lastScan?.finished_at)} color={lastScan?.success ? "text-emerald-300" : "text-amber-300"} />
          <Metric label="Scan Quotes" value={lastScan ? `${lastScan.processed_quotes}/${lastScan.skipped_quotes}` : "-"} />
        </div>
        {realtimeAudit && (
          <div className="mt-5 border-t border-gray-800 pt-4">
            <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
              <h2 className="text-lg font-semibold text-white">Realtime Audit</h2>
              <span className={`text-sm ${auditColor(realtimeAudit.status)}`}>
                {auditLabel(realtimeAudit.status)} · {realtimeAudit.summary.passed} pass · {realtimeAudit.summary.held} hold · {realtimeAudit.summary.failed} fail
              </span>
            </div>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-gray-500">
                  <tr className="border-b border-gray-800">
                    <th className="py-2 text-left font-medium">Check</th>
                    <th className="py-2 text-right font-medium">Status</th>
                    <th className="py-2 text-right font-medium">Gate</th>
                    <th className="py-2 text-left font-medium">Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {realtimeAudit.checks.map((check) => (
                    <tr key={check.key} className="border-b border-gray-800/60">
                      <td className="py-3 text-gray-200">{check.label}</td>
                      <td className={`py-3 text-right ${auditColor(check.status)}`}>{auditLabel(check.status)}</td>
                      <td className="py-3 text-right text-gray-500">{check.required ? "Required" : "Info"}</td>
                      <td className="py-3 text-gray-400">{check.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {sessionAcceptance && (
          <div className="mt-5 border-t border-gray-800 pt-4">
            <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <h2 className="text-lg font-semibold text-white">Session Gate</h2>
                <p className="text-xs text-gray-500">
                  {sessionSnapshots?.summary.total ?? 0} snapshots · latest {sessionSnapshots?.latest ? formatTime(sessionSnapshots.latest.generated_at) : "-"}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`text-sm ${auditColor(sessionAcceptance.status === "warmup" ? "hold" : sessionAcceptance.status === "ready" ? "pass" : sessionAcceptance.status)}`}>
                  {auditLabel(sessionAcceptance.status)} · {sessionAcceptance.summary.scan_runs}/{sessionAcceptance.summary.min_required_runs} scans · {sessionAcceptance.window_minutes}m
                </span>
                <button
                  onClick={() => recordSessionSnapshotMutation.mutate()}
                  disabled={recordSessionSnapshotMutation.isPending}
                  className="rounded-lg border border-gray-700 px-3 py-1.5 text-xs text-gray-200 hover:bg-gray-800 disabled:opacity-50"
                >
                  {recordSessionSnapshotMutation.isPending ? "Recording" : "Record Gate"}
                </button>
              </div>
            </div>
            <div className="mt-3 grid grid-cols-2 md:grid-cols-4 gap-3">
              <Metric label="Recent Scans" value={`${sessionAcceptance.summary.scan_runs}/${sessionAcceptance.summary.expected_runs}`} color={sessionAcceptance.ready ? "text-emerald-300" : "text-amber-300"} />
              <Metric label="P95 Interval" value={formatAge(sessionAcceptance.scan_interval_summary.p95_interval_seconds)} color={(sessionAcceptance.scan_interval_summary.p95_interval_seconds ?? 0) <= 8 ? "text-emerald-300" : "text-amber-300"} />
              <Metric label="Fresh Quotes" value={sessionAcceptance.quote_summary.fresh_rate == null ? "-" : `${sessionAcceptance.quote_summary.fresh_rate.toFixed(1)}%`} color={(sessionAcceptance.quote_summary.fresh_rate ?? 100) >= 95 ? "text-emerald-300" : "text-amber-300"} />
              <Metric label="Recent Actions" value={`${sessionAcceptance.summary.successful_actions}/${sessionAcceptance.summary.actions}`} color={sessionAcceptance.summary.actions === sessionAcceptance.summary.successful_actions ? "text-emerald-300" : "text-amber-300"} />
            </div>
            {sessionSnapshots?.latest && (
              <div className="mt-3 rounded-lg border border-gray-800 p-3 text-sm">
                <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
                  <span className="text-gray-300">Latest snapshot #{sessionSnapshots.latest.id}</span>
                  <span className={auditColor(sessionSnapshots.latest.status === "ready" ? "pass" : sessionSnapshots.latest.status)}>
                    {auditLabel(sessionSnapshots.latest.status)} · {sessionSnapshots.latest.scan_runs}/{sessionSnapshots.latest.min_required_runs} scans · quotes {sessionSnapshots.latest.quote_fresh_rate == null ? "-" : `${sessionSnapshots.latest.quote_fresh_rate.toFixed(1)}%`}
                  </span>
                </div>
              </div>
            )}
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-gray-500">
                  <tr className="border-b border-gray-800">
                    <th className="py-2 text-left font-medium">Gate</th>
                    <th className="py-2 text-right font-medium">Status</th>
                    <th className="py-2 text-left font-medium">Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {sessionAcceptance.checks.map((check) => (
                    <tr key={check.key} className="border-b border-gray-800/60">
                      <td className="py-3 text-gray-200">{check.key}</td>
                      <td className={`py-3 text-right ${auditColor(check.status)}`}>{auditLabel(check.status)}</td>
                      <td className="py-3 text-gray-400">{check.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {liveEvidence && (
          <div className="mt-5 border-t border-gray-800 pt-4">
            <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <h2 className="text-lg font-semibold text-white">Live Evidence</h2>
                <p className="text-xs text-gray-500">
                  {liveEvidence.sample_count} samples · latest {formatTime(liveEvidence.current_sample?.sample_at ?? liveEvidence.latest_file_sample?.sample_at)}
                </p>
              </div>
              <span className={`text-sm ${liveEvidence.ready ? "text-emerald-300" : "text-amber-300"}`}>
                {liveEvidence.ready ? "Ready" : "Hold"} · feed {liveEvidence.summary.publisher_alive_samples}/{liveEvidence.summary.samples} · gate {liveEvidence.summary.session_ready_samples}/{liveEvidence.summary.samples}
              </span>
            </div>
            <p className="mt-2 text-sm text-gray-400">{liveEvidence.message}</p>
            <div className="mt-3 grid grid-cols-2 md:grid-cols-5 gap-3">
              <Metric
                label="Evidence Feed"
                value={liveEvidence.current_sample?.feed_ready ? "Ready" : "Hold"}
                color={liveEvidence.current_sample?.feed_ready ? "text-emerald-300" : "text-amber-300"}
              />
              <Metric
                label="Evidence Push"
                value={formatAge(liveEvidence.current_sample?.last_push_age_seconds)}
                color={liveEvidence.current_sample?.publisher_alive ? "text-emerald-300" : "text-amber-300"}
              />
              <Metric
                label="Evidence Quote"
                value={quoteFeedDataLabel(liveEvidence.current_sample?.quote_data_status)}
                color={quoteFeedDataColor(liveEvidence.current_sample?.quote_data_status)}
              />
              <Metric
                label="Evidence Gate"
                value={auditLabel(liveEvidence.current_sample?.session_status)}
                color={auditColor(liveEvidence.current_sample?.session_status === "ready" ? "pass" : liveEvidence.current_sample?.session_status)}
              />
              <Metric
                label="Evidence Admit"
                value={admissionLabel(liveEvidence.current_sample?.admission_status)}
                color={admissionColor(liveEvidence.current_sample?.admission_status)}
              />
            </div>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-gray-500">
                  <tr className="border-b border-gray-800">
                    <th className="py-2 text-left font-medium">Time</th>
                    <th className="py-2 text-right font-medium">Feed</th>
                    <th className="py-2 text-right font-medium">Push</th>
                    <th className="py-2 text-right font-medium">Quote</th>
                    <th className="py-2 text-right font-medium">Session</th>
                    <th className="py-2 text-right font-medium">Admission</th>
                  </tr>
                </thead>
                <tbody>
                  {liveEvidenceRows.map((row, index) => (
                    <tr key={`${row.sample_at || "sample"}-${index}`} className="border-b border-gray-800/60">
                      <td className="py-3 text-gray-400">{formatTime(row.sample_at)}</td>
                      <td className={`py-3 text-right ${row.feed_ready ? "text-emerald-300" : "text-amber-300"}`}>{row.feed_codes || "-"}</td>
                      <td className={`py-3 text-right ${row.publisher_alive ? "text-emerald-300" : "text-amber-300"}`}>{formatAge(row.last_push_age_seconds)}</td>
                      <td className={`py-3 text-right ${quoteFeedDataColor(row.quote_data_status)}`}>
                        {quoteFeedDataLabel(row.quote_data_status)}
                        <span className="block text-xs text-gray-600">{formatAge(row.quote_max_age_seconds)}</span>
                      </td>
                      <td className={`py-3 text-right ${auditColor(row.session_status === "ready" ? "pass" : row.session_status)}`}>
                        {auditLabel(row.session_status)}
                        <span className="block text-xs text-gray-600">{row.session_scan_runs ?? 0}/{row.session_min_required_runs ?? 0}</span>
                      </td>
                      <td className={`py-3 text-right ${admissionColor(row.admission_status)}`}>
                        {admissionLabel(row.admission_status)}
                        <span className="block text-xs text-gray-600">{row.admission_action || "-"}</span>
                      </td>
                    </tr>
                  ))}
                  {liveEvidenceRows.length === 0 && (
                    <tr><td colSpan={6} className="py-8 text-center text-gray-500">No evidence</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-gray-500">
              <tr className="border-b border-gray-800">
                <th className="py-2 text-left font-medium">Code</th>
                <th className="py-2 text-right font-medium">Price</th>
                <th className="py-2 text-right font-medium">Quote Time</th>
                <th className="py-2 text-right font-medium">Age</th>
                <th className="py-2 text-right font-medium">Fresh</th>
              </tr>
            </thead>
            <tbody>
              {readiness?.quotes?.map((quote) => (
                <tr key={quote.code} className="border-b border-gray-800/60">
                  <td className="py-3 font-mono text-blue-300">{quote.code}</td>
                  <td className="py-3 text-right text-gray-300">{formatNumber(quote.price)}</td>
                  <td className="py-3 text-right text-gray-500">{quote.datetime?.slice(5, 19) || "-"}</td>
                  <td className="py-3 text-right text-gray-500">{formatAge(quote.age_seconds)}</td>
                  <td className={`py-3 text-right ${quote.fresh ? "text-emerald-300" : "text-amber-300"}`}>{quote.fresh ? "yes" : "no"}</td>
                </tr>
              ))}
              {(!readiness?.quotes || readiness.quotes.length === 0) && (
                <tr><td colSpan={5} className="py-8 text-center text-gray-500">No quotes</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {paperChampion && (
        <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold text-white">Paper Champion</h2>
              <p className="text-xs text-gray-500">
                {paperChampion.champion?.account_name || "-"} · score {formatNumber(paperChampion.champion?.score)}
              </p>
            </div>
            <span className={paperChampion.champion?.migration_status === "ready" ? "text-sm text-emerald-300" : "text-sm text-amber-300"}>
              {paperChampion.champion?.migration_status === "ready" ? "Clean migration" : "Wait open cycle"}
            </span>
          </div>
          <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="rounded-lg border border-gray-800 p-3">
              <p className="text-xs text-gray-500">Best Net</p>
              <p className="mt-1 text-sm text-gray-200">{paperChampion.best_net?.account_name || "-"}</p>
              <p className="text-xs text-gray-400">{formatMoney(paperChampion.best_net?.metrics.net_pnl)} · {formatNumber(paperChampion.best_net?.metrics.net_win_rate, 1)}%</p>
            </div>
            <div className="rounded-lg border border-gray-800 p-3">
              <p className="text-xs text-gray-500">Best Win</p>
              <p className="mt-1 text-sm text-gray-200">{paperChampion.best_win_rate?.account_name || "-"}</p>
              <p className="text-xs text-gray-400">{formatNumber(paperChampion.best_win_rate?.metrics.net_win_rate, 1)}% · {formatMoney(paperChampion.best_win_rate?.metrics.net_pnl)}</p>
            </div>
            <div className="rounded-lg border border-gray-800 p-3">
              <p className="text-xs text-gray-500">Clean Candidate</p>
              <p className="mt-1 text-sm text-gray-200">{paperChampion.clean_migration_candidate?.account_name || "-"}</p>
              <p className="text-xs text-gray-400">{paperChampion.clean_migration_candidate?.migration_message || "-"}</p>
            </div>
          </div>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-gray-500">
                <tr className="border-b border-gray-800">
                  <th className="py-2 text-left font-medium">Rank</th>
                  <th className="py-2 text-right font-medium">Score</th>
                  <th className="py-2 text-right font-medium">Net P&L</th>
                  <th className="py-2 text-right font-medium">Win</th>
                  <th className="py-2 text-right font-medium">Closed</th>
                  <th className="py-2 text-right font-medium">Open T</th>
                  <th className="py-2 text-right font-medium">Live Move</th>
                </tr>
              </thead>
              <tbody>
                {paperChampion.ranked.map((candidate) => (
                  <tr key={candidate.account_name} className="border-b border-gray-800/60">
                    <td className="py-3 text-gray-200">{candidate.account_name}</td>
                    <td className="py-3 text-right text-gray-300">{formatNumber(candidate.score)}</td>
                    <td className={`py-3 text-right ${candidate.metrics.net_pnl >= 0 ? "text-red-300" : "text-green-300"}`}>{formatMoney(candidate.metrics.net_pnl)}</td>
                    <td className="py-3 text-right text-gray-300">{formatNumber(candidate.metrics.net_win_rate, 1)}%</td>
                    <td className="py-3 text-right text-gray-300">{candidate.metrics.closed_cycles}</td>
                    <td className={candidate.open_cycles ? "py-3 text-right text-amber-300" : "py-3 text-right text-emerald-300"}>{candidate.open_cycles}</td>
                    <td className={candidate.migration_status === "ready" ? "py-3 text-right text-emerald-300" : "py-3 text-right text-amber-300"}>
                      {candidate.migration_status === "ready" ? "Ready" : "Hold"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {paperChampion.warnings.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {paperChampion.warnings.map((warning) => (
                <span key={warning} className="rounded-lg border border-amber-900/70 px-2 py-1 text-xs text-amber-300">{warning}</span>
              ))}
            </div>
          )}
        </section>
      )}

      {goLiveReport && (
        <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold text-white">Go-Live Report</h2>
              <p className="text-xs text-gray-500">
                {goLiveReport.trade_date} · {formatTime(goLiveReport.generated_at)} · {goLiveSnapshots?.summary.total ?? 0} saved · latest {goLiveSnapshots?.latest ? formatTime(goLiveSnapshots.latest.generated_at) : "-"}
              </p>
              <p className="mt-1 text-xs text-gray-400">{goLiveReport.message}</p>
            </div>
            <span className={`text-sm ${goLiveColor(goLiveReport.status)}`}>
              {goLiveLabel(goLiveReport.status)} · shadow {goLiveReport.shadow_ready ? "ready" : "hold"} · live {goLiveReport.live_ready ? "ready" : "hold"}
            </span>
          </div>
          <div className="mt-4 grid grid-cols-2 md:grid-cols-4 gap-3">
            <Metric label="Shadow Account" value={goLiveReport.recommended.shadow_account?.replace("EMA20 做T", "") || "-"} color={goLiveReport.shadow_ready ? "text-emerald-300" : "text-amber-300"} />
            <Metric label="Live Account" value={goLiveReport.recommended.live_account?.replace("EMA20 做T", "") || "-"} color={goLiveReport.live_ready ? "text-emerald-300" : "text-amber-300"} />
            <Metric label="Checks" value={`${goLiveReport.summary.passed}/${goLiveReport.summary.checks}`} color={goLiveReport.summary.failed ? "text-red-300" : goLiveReport.summary.held ? "text-amber-300" : "text-emerald-300"} />
            <Metric label="Gate Window" value={`${goLiveReport.session_acceptance?.window_minutes ?? 5}m`} color={goLiveReport.session_acceptance?.ready ? "text-emerald-300" : "text-amber-300"} />
          </div>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-gray-500">
                <tr className="border-b border-gray-800">
                  <th className="py-2 text-left font-medium">Check</th>
                  <th className="py-2 text-right font-medium">Status</th>
                  <th className="py-2 text-right font-medium">Shadow</th>
                  <th className="py-2 text-right font-medium">Live</th>
                  <th className="py-2 text-left font-medium">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {goLiveReport.checks.map((check) => (
                  <tr key={check.key} className="border-b border-gray-800/60">
                    <td className="py-3 text-gray-200">{check.label}</td>
                    <td className={`py-3 text-right ${auditColor(check.status)}`}>{auditLabel(check.status)}</td>
                    <td className="py-3 text-right text-gray-500">{check.required_for_shadow ? "Required" : "Info"}</td>
                    <td className="py-3 text-right text-gray-500">{check.required_for_live ? "Required" : "Info"}</td>
                    <td className="py-3 text-gray-400">{check.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {goLiveReport.next_actions.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {goLiveReport.next_actions.map((action) => (
                <span key={action} className="rounded-lg border border-amber-900/70 px-2 py-1 text-xs text-amber-300">{action}</span>
              ))}
            </div>
          )}
        </section>
      )}

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <h2 className="text-lg font-semibold text-white">Managed Accounts</h2>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-gray-500">
              <tr className="border-b border-gray-800">
                <th className="py-2 text-left font-medium">Account</th>
                <th className="py-2 text-right font-medium">Params</th>
                <th className="py-2 text-right font-medium">Cash</th>
                <th className="py-2 text-right font-medium">Cycles</th>
                <th className="py-2 text-right font-medium">Win</th>
                <th className="py-2 text-right font-medium">P&L</th>
                <th className="py-2 text-right font-medium">Open</th>
              </tr>
            </thead>
            <tbody>
              {managedStatusQuery.data?.accounts?.map((item) => {
                const managed = item.status;
                return (
                  <tr key={item.account_name} className="border-b border-gray-800/60">
                    <td className="py-3 text-gray-200">{item.account_name}</td>
                    <td className="py-3 text-right text-gray-400">
                      {managed?.params
                        ? `${managed.params.threshold_pct}% · ${managed.params.required_crosses}x · w${managed.params.entry_wait_minutes ?? 0}/s${managed.params.stop_open_before_close_minutes ?? 0}`
                        : "-"}
                    </td>
                    <td className="py-3 text-right text-gray-300">{formatMoney(managed?.account.cash)}</td>
                    <td className="py-3 text-right text-gray-300">{managed ? `${managed.cycle_summary.closed}/${managed.cycle_summary.total}` : "-"}</td>
                    <td className="py-3 text-right text-gray-300">{(managed?.cycle_summary.net_win_rate ?? managed?.cycle_summary.win_rate) == null ? "-" : `${(managed?.cycle_summary.net_win_rate ?? managed?.cycle_summary.win_rate ?? 0).toFixed(1)}%`}</td>
                    <td className={`py-3 text-right ${((managed?.cycle_summary.net_pnl ?? managed?.cycle_summary.gross_pnl) ?? 0) >= 0 ? "text-red-400" : "text-green-400"}`}>{formatMoney(managed?.cycle_summary.net_pnl ?? managed?.cycle_summary.gross_pnl)}</td>
                    <td className="py-3 text-right">
                      {managed?.account.id ? (
                        <button
                          onClick={() => setAccountId(managed.account.id)}
                          className="rounded-lg border border-gray-700 px-2 py-1 text-xs text-gray-200 hover:bg-gray-800"
                        >
                          #{managed.account.id}
                        </button>
                      ) : (
                        <span className="text-gray-600">-</span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {(!managedStatusQuery.data?.accounts || managedStatusQuery.data.accounts.length === 0) && (
                <tr><td colSpan={7} className="py-8 text-center text-gray-500">No managed accounts</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <h2 className="text-lg font-semibold text-white">Recent Scan Runs</h2>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-gray-500">
              <tr className="border-b border-gray-800">
                <th className="py-2 text-left font-medium">Time</th>
                <th className="py-2 text-left font-medium">Trigger</th>
                <th className="py-2 text-right font-medium">Accounts</th>
                <th className="py-2 text-right font-medium">Quotes</th>
                <th className="py-2 text-right font-medium">Actions</th>
                <th className="py-2 text-right font-medium">Duration</th>
                <th className="py-2 text-right font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {scanRunsQuery.data?.runs?.map((run) => (
                <tr key={run.id} className="border-b border-gray-800/60">
                  <td className="py-3 text-gray-400">{formatTime(run.finished_at)}</td>
                  <td className="py-3 text-gray-300">{run.trigger}</td>
                  <td className="py-3 text-right text-gray-400">{run.account_names.length}</td>
                  <td className="py-3 text-right text-gray-300">{run.processed_quotes}/{run.skipped_quotes}</td>
                  <td className="py-3 text-right text-gray-300">{run.n_success}/{run.n_actions}</td>
                  <td className="py-3 text-right text-gray-500">{formatDuration(run.duration_ms)}</td>
                  <td className={`py-3 text-right ${run.success ? "text-emerald-300" : "text-amber-300"}`}>
                    {run.success ? "ok" : run.error || "warn"}
                  </td>
                </tr>
              ))}
              {(!scanRunsQuery.data?.runs || scanRunsQuery.data.runs.length === 0) && (
                <tr><td colSpan={7} className="py-8 text-center text-gray-500">No scan runs</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {lastBacktest && (
        <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-4">
            <Metric label="Backtest NAV" value={formatMoney(lastBacktest.final_nav)} />
            <Metric label="Return" value={formatPct(lastBacktest.total_return_pct)} color={lastBacktest.total_return_pct >= 0 ? "text-red-400" : "text-green-400"} />
            <Metric label="T P&L" value={formatMoney(lastBacktest.total_t_pnl)} color={lastBacktest.total_t_pnl >= 0 ? "text-red-400" : "text-green-400"} />
            <Metric label="Closed T" value={String(lastBacktest.closed_cycles)} />
            <Metric label="Win Rate" value={lastBacktest.win_rate == null ? "-" : `${lastBacktest.win_rate.toFixed(1)}%`} />
            <Metric label="Avg T" value={formatMoney(lastBacktest.avg_t_pnl)} />
            <Metric label="Profit Factor" value={formatNumber(lastBacktest.profit_factor)} />
          </div>
        </section>
      )}

      {optimizationReport && (
        <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold text-white">Optimization Report</h2>
              <p className="text-xs text-gray-500">{optimizationReport.start_date} to {optimizationReport.end_date} · {optimizationReport.codes.length} stocks</p>
            </div>
            <span className="text-xs text-gray-500">{formatTime(optimizationReport.generated_at)}</span>
          </div>
          <div className="mt-4 grid grid-cols-1 md:grid-cols-4 gap-3">
            <PickCard title="Profit" pick={optimizationReport.recommendations.profit} />
            <PickCard title="Win Rate" pick={optimizationReport.recommendations.win_rate} />
            <PickCard title="Robust" pick={optimizationReport.recommendations.robust} />
            <PickCard title="Active T" pick={activeTPick} />
          </div>
          {(optimizationReport.notes?.length || 0) > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {optimizationReport.notes?.slice(0, 3).map((note) => (
                <span key={note} className="rounded-lg border border-gray-800 px-2 py-1 text-xs text-gray-400">{note}</span>
              ))}
            </div>
          )}
          {selectedDiagnostics && (
            <div className="mt-5 border-t border-gray-800 pt-4">
              <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-gray-200">Active-T Per-Stock Diagnostics</h3>
                  <p className="text-xs text-gray-500">
                    {selectedDiagnostics.summary.positive_codes} positive · {selectedDiagnostics.summary.negative_codes} drag · {formatMoney(selectedDiagnostics.summary.net_pnl)}
                  </p>
                </div>
                <span className="text-xs text-gray-500">
                  enabled {activeTPick?.t_enabled_codes?.length ?? activeTPick?.params?.t_enabled_codes?.length ?? "-"} · traded {selectedDiagnostics.summary.traded_codes}/{selectedDiagnostics.summary.codes}
                </span>
              </div>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-gray-500">
                    <tr className="border-b border-gray-800">
                      <th className="py-2 text-left font-medium">Code</th>
                      <th className="py-2 text-right font-medium">Verdict</th>
                      <th className="py-2 text-right font-medium">T P&L</th>
                      <th className="py-2 text-right font-medium">Closed</th>
                      <th className="py-2 text-right font-medium">Win</th>
                      <th className="py-2 text-right font-medium">Avg T</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedDiagnostics.items
                      .slice()
                      .sort((a, b) => (a.net_pnl ?? 0) - (b.net_pnl ?? 0))
                      .map((row) => (
                        <tr key={row.code} className="border-b border-gray-900">
                          <td className="py-2 text-gray-200">{row.code}</td>
                          <td className={`py-2 text-right ${verdictColor(row.verdict)}`}>{verdictLabel(row.verdict)}</td>
                          <td className={`py-2 text-right ${(row.net_pnl ?? 0) >= 0 ? "text-red-300" : "text-green-300"}`}>{formatMoney(row.net_pnl)}</td>
                          <td className="py-2 text-right text-gray-300">{row.closed_cycles}</td>
                          <td className="py-2 text-right text-gray-300">{row.win_rate == null ? "-" : `${row.win_rate.toFixed(1)}%`}</td>
                          <td className="py-2 text-right text-gray-300">{formatMoney(row.avg_t_pnl)}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}

      <section className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-white">Positions</h2>
            <span className="text-xs text-gray-500">{statusFetching ? "Refreshing" : "Live"}</span>
          </div>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-gray-500">
                <tr className="border-b border-gray-800">
                  <th className="py-2 text-left font-medium">Stock</th>
                  <th className="py-2 text-right font-medium">Shares</th>
                  <th className="py-2 text-right font-medium">Cost</th>
                  <th className="py-2 text-right font-medium">Buy Date</th>
                </tr>
              </thead>
              <tbody>
                {status?.positions.map((pos) => (
                  <tr key={pos.code} className="border-b border-gray-800/60">
                    <td className="py-3 text-gray-200">{pos.name || pos.code}<span className="ml-2 text-xs text-blue-300 font-mono">{pos.code}</span></td>
                    <td className="py-3 text-right text-gray-300">{pos.shares}</td>
                    <td className="py-3 text-right text-gray-300">{formatNumber(pos.avg_cost)}</td>
                    <td className="py-3 text-right text-gray-500">{pos.buy_date}</td>
                  </tr>
                ))}
                {(!status?.positions || status.positions.length === 0) && (
                  <tr><td colSpan={4} className="py-8 text-center text-gray-500">No positions</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <h2 className="text-lg font-semibold text-white">States</h2>
          <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
            {status?.states.map((state) => (
              <article key={state.code} className="rounded-lg border border-gray-800 bg-gray-950/40 p-4">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-blue-300">{state.code}</span>
                  <span className="rounded-full border border-gray-700 px-2 py-0.5 text-xs text-gray-300">{phaseLabel(state.phase)}</span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 text-xs text-gray-500">
                  <span>上穿 {state.high_cross_count}</span>
                  <span>下穿 {state.low_cross_count}</span>
                  <span>{state.last_zone || "-"}</span>
                  <span>{(state.last_quote_datetime || state.last_bar_datetime)?.slice(5, 19) || "-"}</span>
                </div>
                <p className="mt-2 text-xs text-gray-500">
                  {state.last_quote_price ? `现价 ${formatNumber(state.last_quote_price)}` : "等待实时价"}
                </p>
                {state.opened_price && <p className="mt-1 text-xs text-amber-300">{cycleSideLabel(state.opened_side || undefined)} {formatNumber(state.opened_price)}</p>}
              </article>
            ))}
            {(!status?.states || status.states.length === 0) && <p className="text-sm text-gray-500">No state</p>}
          </div>
        </div>
      </section>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <h2 className="text-lg font-semibold text-white">Recent Cycles</h2>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-gray-500">
              <tr className="border-b border-gray-800">
                <th className="py-2 text-left font-medium">Stock</th>
                <th className="py-2 text-left font-medium">Side</th>
                <th className="py-2 text-right font-medium">Open</th>
                <th className="py-2 text-right font-medium">Close</th>
                <th className="py-2 text-right font-medium">P&L</th>
                <th className="py-2 text-right font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {status?.cycles.slice(0, 12).map((cycle) => (
                <tr key={cycle.id} className="border-b border-gray-800/60">
                  <td className="py-3 text-gray-200">{cycle.name || cycle.code}<span className="ml-2 text-xs text-blue-300 font-mono">{cycle.code}</span></td>
                  <td className="py-3 text-gray-300">{cycleSideLabel(cycle.side)}</td>
                  <td className="py-3 text-right text-gray-300">{formatNumber(cycle.open_price)}<span className="block text-xs text-gray-600">{cycle.open_datetime.slice(5, 16)}</span></td>
                  <td className="py-3 text-right text-gray-300">{formatNumber(cycle.close_price)}<span className="block text-xs text-gray-600">{cycle.close_datetime?.slice(5, 16) || "-"}</span></td>
                  <td className={`py-3 text-right ${((cycle.net_pnl ?? cycle.gross_pnl) ?? 0) >= 0 ? "text-red-400" : "text-green-400"}`}>{formatMoney(cycle.net_pnl ?? cycle.gross_pnl)}</td>
                  <td className="py-3 text-right text-gray-400">{cycle.status}</td>
                </tr>
              ))}
              {(!status?.cycles || status.cycles.length === 0) && (
                <tr><td colSpan={6} className="py-8 text-center text-gray-500">No cycles</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-5">
        <h2 className="text-lg font-semibold text-white">Execution Audit</h2>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-gray-500">
              <tr className="border-b border-gray-800">
                <th className="py-2 text-left font-medium">Time</th>
                <th className="py-2 text-left font-medium">Stock</th>
                <th className="py-2 text-left font-medium">Signal</th>
                <th className="py-2 text-left font-medium">Client ID</th>
                <th className="py-2 text-right font-medium">Price</th>
                <th className="py-2 text-right font-medium">EMA</th>
                <th className="py-2 text-right font-medium">Status</th>
                <th className="py-2 text-right font-medium">Error</th>
              </tr>
            </thead>
            <tbody>
              {status?.order_events?.slice(0, 12).map((event) => (
                <tr key={event.id} className="border-b border-gray-800/60">
                  <td className="py-3 text-gray-400">{event.trade_datetime.slice(5, 19)}</td>
                  <td className="py-3 text-gray-200"><span className="font-mono text-blue-300">{event.code}</span></td>
                  <td className="py-3 text-gray-300">
                    {signalLabel(event.signal)}
                    <span className={`ml-2 text-xs ${event.direction === "buy" ? "text-red-300" : "text-green-300"}`}>{event.direction}</span>
                  </td>
                  <td className="py-3 font-mono text-xs text-gray-500">{event.client_order_id ? event.client_order_id.slice(0, 24) : "-"}</td>
                  <td className="py-3 text-right text-gray-300">{formatNumber(event.price)}</td>
                  <td className="py-3 text-right text-gray-500">{formatNumber(event.ema)}</td>
                  <td className={`py-3 text-right ${eventStatusColor(event.status)}`}>{event.status}</td>
                  <td className="py-3 text-right text-gray-500">{event.error || "-"}</td>
                </tr>
              ))}
              {(!status?.order_events || status.order_events.length === 0) && (
                <tr><td colSpan={8} className="py-8 text-center text-gray-500">No execution events</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function Field({ label, value, onChange, type = "text", className = "" }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  className?: string;
}) {
  return (
    <label className={`block ${className}`}>
      <span className="text-xs text-gray-500">{label}</span>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 w-full bg-gray-950 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
      />
    </label>
  );
}

function Metric({ label, value, color = "text-white" }: { label: string; value: string; color?: string }) {
  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl p-4">
      <p className="text-xs text-gray-500">{label}</p>
      <p className={`mt-1 text-xl font-bold ${color}`}>{value}</p>
    </div>
  );
}

function PickCard({ title, pick }: { title: string; pick?: EmaTOptimizationPick | null }) {
  if (!pick) {
    return (
      <article className="rounded-lg border border-gray-800 bg-gray-950/40 p-4">
        <p className="text-sm font-semibold text-gray-300">{title}</p>
        <p className="mt-4 text-sm text-gray-500">No candidate</p>
      </article>
    );
  }
  return (
    <article className="rounded-lg border border-gray-800 bg-gray-950/40 p-4">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm font-semibold text-gray-200">{title}</p>
        <span className="rounded-full border border-gray-700 px-2 py-0.5 text-xs text-cyan-300">
          {pick.params?.threshold_pct}% · {pick.params?.required_crosses}x
        </span>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
        <span className="text-gray-500">T P&L <b className={(pick.total_t_pnl ?? 0) >= 0 ? "text-red-300" : "text-green-300"}>{formatMoney(pick.total_t_pnl)}</b></span>
        <span className="text-gray-500">Win <b className="text-gray-200">{pick.win_rate == null ? "-" : `${pick.win_rate.toFixed(1)}%`}</b></span>
        <span className="text-gray-500">Closed <b className="text-gray-200">{pick.closed_cycles ?? "-"}</b></span>
        <span className="text-gray-500">PF <b className="text-gray-200">{formatNumber(pick.profit_factor)}</b></span>
        <span className="text-gray-500">Wait <b className="text-gray-200">{pick.params?.entry_wait_minutes ?? 0}m</b></span>
        <span className="text-gray-500">Stop <b className="text-gray-200">{pick.params?.stop_open_before_close_minutes ?? 0}m</b></span>
      </div>
      {pick.stability_score != null && (
        <p className="mt-3 text-xs text-cyan-300">stability {formatNumber(pick.stability_score)}</p>
      )}
      {(pick.t_enabled_codes?.length || pick.params?.t_enabled_codes?.length || 0) > 0 && (
        <p className="mt-2 text-xs text-emerald-300">
          active T {(pick.t_enabled_codes || pick.params?.t_enabled_codes || []).join(", ")}
        </p>
      )}
      {(pick.excluded_codes?.length || 0) > 0 && (
        <p className="mt-2 text-xs text-amber-300">exclude {pick.excluded_codes?.join(", ")}</p>
      )}
      {(pick.flags?.length || 0) > 0 && (
        <p className="mt-2 text-xs text-amber-300">{pick.flags?.slice(0, 2).join(", ")}</p>
      )}
    </article>
  );
}
