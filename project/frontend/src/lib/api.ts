import axios from "axios";

const configuredApiBaseURL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const apiBaseURL =
  typeof window !== "undefined" && window.location.hostname === "127.0.0.1"
    ? configuredApiBaseURL.replace("localhost", "127.0.0.1")
    : configuredApiBaseURL;

const api = axios.create({
  baseURL: apiBaseURL,
  timeout: 30000,
});

api.interceptors.request.use((config) => {
  if (typeof window !== "undefined" && window.location.hostname === "127.0.0.1" && config.baseURL) {
    config.baseURL = config.baseURL.replace("localhost", "127.0.0.1");
  }
  return config;
});

export interface Stock {
  code: string;
  name: string;
  market: string;
  industry: string | null;
  is_st: boolean;
  is_active: boolean;
}

export interface KlineBar {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
  pct_chg: number;
}

export interface MarketOverview {
  trade_date: string;
  total: number;
  advance: number;
  decline: number;
  flat: number;
  avg_chg: number;
}

export interface NorthFlowItem {
  trade_date: string;
  sh_net: number;
  sz_net: number;
  total_net: number;
}

export interface FactorRankItem {
  code: string;
  name: string;
  value: number;
}

export interface MarketBreadthItem {
  trade_date: string;
  advance: number;
  decline: number;
  total: number;
  avg_chg: number;
  ad_ratio: number;
}

export interface ChinextStrategyMetrics {
  total_return?: string | null;
  annual_return?: string | null;
  max_drawdown?: string | null;
  win_rate?: string | null;
  avg_trade_ret?: string | null;
  sharpe?: number;
  round_trips?: number;
  avg_exposure?: string | null;
}

export interface ChinextStrategyVariant {
  config: string;
  display_name: string;
  role: string;
  risk_profile: string;
  description: string;
  entry_rules: string[];
  exit_rules: string[];
  metrics: ChinextStrategyMetrics;
}

export interface ChinextTimelineItem {
  time: string;
  label: string;
  action: string;
}

export interface ChinextCandidate {
  trade_date: string;
  code: string;
  name: string;
  close: number;
  ret20?: string | null;
  ret60?: string | null;
  score: number;
  candidate_mode?: "strict" | "watchlist" | string;
  miss_count?: number;
  miss_reasons?: string;
}

export interface ChinextRefreshStatus {
  running: boolean;
  status: string;
  trigger?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  returncode?: number | null;
  message?: string;
  stdout_tail?: string;
  stderr_tail?: string;
  report_generated_at?: string | null;
  sweep_generated_at?: string | null;
  candidates_generated_at?: string | null;
  accepted?: boolean;
}

export interface ChinextIntradayPreviewStatus {
  running: boolean;
  status: string;
  trigger?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  message?: string;
  preview_generated_at?: string | null;
  preview_date?: string | null;
  source?: string;
  config?: string;
  universe_count?: number;
  quote_count?: number;
  candidate_count?: number;
  market_ok?: boolean | null;
  advance_ratio?: number | null;
  exposure_mult?: number | null;
  data_quality?: string;
  stderr_tail?: string;
  accepted?: boolean;
}

export interface ChinextIntradayCandidate {
  preview_date: string;
  quote_time: string;
  code: string;
  name: string;
  price: number;
  pct_chg?: number | null;
  ret20?: number | null;
  ret60?: number | null;
  close_strength?: number | null;
  score: number;
  note?: string;
}

export interface ChinextIntradayPreview {
  status: ChinextIntradayPreviewStatus;
  candidates: ChinextIntradayCandidate[];
  candidates_path?: string;
  description?: string;
}

export interface ChinextStrategySummary {
  enabled: boolean;
  mode?: string;
  automation_status?: string;
  automation_note?: string;
  generated_at?: string | null;
  report_path?: string;
  benchmark?: {
    code: string;
    name: string;
    total_return?: string | null;
    max_drawdown?: string | null;
    sharpe?: string | null;
  };
  refresh_status?: ChinextRefreshStatus;
  intraday_preview?: ChinextIntradayPreview;
  selected_config?: string | null;
  variants: ChinextStrategyVariant[];
  daily_timeline: ChinextTimelineItem[];
  manual_commands: string[];
  scheduler_jobs_related: Array<{ time: string; job: string; note: string }>;
  candidate_dates?: string[];
  selected_candidate_date?: string | null;
  latest_candidates: ChinextCandidate[];
}

export interface BetaValueStatus {
  running: boolean;
  status: string;
  trigger?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  message?: string;
  recommendation_generated_at?: string | null;
  candidate_count?: number;
  accepted?: boolean;
}

export interface BetaValueValidationItem {
  filter?: string;
  sample_start?: string;
  sample_end?: string;
  hold_days?: number;
  trade_count?: number;
  signal_days?: number;
  avg_signals_per_day?: number;
  win_rate?: number | null;
  avg_return?: number | null;
  median_return?: number | null;
  q10_return?: number | null;
  q90_return?: number | null;
  target_hit_rate?: number | null;
  stop_hit_rate?: number | null;
  message?: string;
}

export interface BetaValueRecommendation {
  rank: number;
  trade_date: string;
  code: string;
  name: string;
  sector: string;
  subsector?: string;
  mode: "strict" | "watchlist" | string;
  setup: string;
  score: number;
  close: number;
  ma20: number;
  ma10?: number;
  ma20_dist_pct?: number;
  ret5?: number | null;
  ret20?: number | null;
  ret60?: number | null;
  ma20_slope5?: number | null;
  close_strength20?: number | null;
  day_close_strength?: number | null;
  vol_ratio?: number;
  volatility20?: number;
  buy_low: number;
  buy_high: number;
  stop_price: number;
  target_price: number;
  stretch_target: number;
  risk_reward?: number | null;
  action: string;
  position_size: string;
  sell_plan: string;
  reasons: string[];
  miss_reasons: string[];
}

export interface BetaValueSector {
  sector: string;
  score: number;
  avg_chg: number;
  ret5?: number | null;
  ret20?: number | null;
  advance_ratio: number;
  candidate_count: number;
  view: string;
}

export interface BetaValueSummary {
  enabled: boolean;
  strategy_id?: string;
  strategy_name?: string;
  generated_at?: string;
  trade_date?: string;
  data_window_start?: string;
  source?: string;
  market?: {
    trade_date?: string;
    score?: number;
    level?: string;
    max_positions?: number;
    advance_ratio?: number;
    avg_chg?: number;
    message?: string;
  };
  validation?: {
    primary_filter?: BetaValueValidationItem;
    tactical_plan?: BetaValueValidationItem;
  };
  recommendations: BetaValueRecommendation[];
  sectors: BetaValueSector[];
  rules?: {
    entry?: string[];
    execution?: string[];
  };
  manual_commands?: string[];
  status?: BetaValueStatus;
  message?: string;
}

export interface DataTableInfo {
  cnt?: number;
  start?: string;
  end?: string;
  error?: string;
}

export interface DataStatus {
  stocks?: DataTableInfo;
  daily_bars?: DataTableInfo;
  index_daily?: DataTableInfo;
  north_flow?: DataTableInfo;
  daily_basic?: DataTableInfo;
  db_size_mb?: number;
  [key: string]: DataTableInfo | number | undefined;
}

export interface StockDetail {
  info: Stock;
  latest_price: KlineBar | null;
  performance: {
    return_5d?: number;
    return_20d?: number;
    return_60d?: number;
  };
  valuation: {
    pe_ttm?: number;
    pb?: number;
    total_mv?: number;
    circ_mv?: number;
  } | null;
}

export interface IndexSummary {
  code: string;
  name: string;
  close: number;
  open: number;
  high: number;
  low: number;
  pct_chg: number;
  volume: number;
  trade_date: string;
}

export interface RealtimeQuote {
  code: string;
  name: string;
  price?: number;
  prev_close?: number;
  open?: number;
  high?: number;
  low?: number;
  pct_chg?: number;
  change?: number;
  volume?: number;
  trade_time?: string;
  source: "tencent" | "db" | "missing";
}

export interface IntradayPoint {
  date: string;
  time: string;
  datetime: string;
  price: number;
  avg_price: number;
  volume?: number;
  amount?: number;
}

export interface IntradayLine {
  code: string;
  name: string;
  trade_date: string;
  prev_close?: number | null;
  source: "tencent_minute" | "db_fallback" | "missing" | string;
  count: number;
  message?: string;
  points: IntradayPoint[];
}

export interface Hotspot {
  topic: string;
  name: string;
  theme_group?: string;
  source?: string;
  rank?: number;
  change_pct?: number;
  heat_score?: number;
  trend_score?: number;
  persistence_score?: number;
  observations?: number;
  state?: string;
  stage?: string;
  sample_stock_count?: number;
  leaders?: string[];
}

export interface HotspotRouteItem {
  title: string;
  description: string;
  source?: string;
  date?: string;
  published_at?: string;
  url?: string;
}

export interface HotspotStock {
  code: string;
  name: string;
  role?: string;
  change_pct?: number;
  ret20?: number;
  hot_stock_score?: number;
  price?: number;
}

export interface HotspotDetail {
  enabled: boolean;
  provider: string;
  topic: string;
  name: string;
  canonical_topic?: string;
  summary: string;
  summary_detail?: Record<string, number | string | null>;
  route: HotspotRouteItem[];
  timeline?: HotspotRouteItem[];
  stocks: HotspotStock[];
  stock_count: number;
  source_errors?: string[];
  quality_status?: string;
  missing_fields?: string[];
  fallback_used?: boolean;
  stale?: boolean;
  stale_age_hours?: number | null;
}

export interface HotspotsResponse {
  enabled: boolean;
  provider: string;
  provider_used?: string;
  fallback_used?: boolean;
  cache_used?: boolean;
  cached_at?: string | null;
  source_errors?: string[];
  stale?: boolean;
  stale_age_hours?: number | null;
  hotspots: Hotspot[];
  hotspot_count: number;
  details?: Record<string, HotspotDetail>;
}

export interface AuctionSignal {
  code: string;
  name: string;
  trade_date: string;
  close: number;
  gap_pct: number;
  vol_ratio: number;
  close_strength: number;
  intraday_ret: number;
  score: number;
}

export interface SignalsResponse {
  trade_date: string;
  count: number;
  strategy: string;
  holding_period: string;
  signals: AuctionSignal[];
}

export interface EmaTParams {
  codes: string[];
  start_date?: string;
  end_date?: string;
  account_name?: string;
  initial_cash?: number;
  ema_span: number;
  threshold_pct: number;
  required_crosses: number;
  t_lot: number;
  initial_lots: number;
  max_daily_t: number;
  lookback_days?: number;
  entry_wait_minutes?: number;
  stop_open_before_close_minutes?: number;
  execution_adapter?: string;
  t_enabled_codes?: string[] | null;
}

export interface EmaTEnsureRequest extends EmaTParams {
  reset?: boolean;
  backfill?: boolean;
}

export interface EmaTState {
  account_id: number;
  code: string;
  phase: "neutral" | "wait_rebuy" | "wait_resell" | string;
  high_cross_count: number;
  low_cross_count: number;
  last_zone?: string | null;
  opened_side?: string | null;
  opened_cycle_id?: number | null;
  opened_price?: number | null;
  opened_datetime?: string | null;
  last_bar_datetime?: string | null;
  last_quote_datetime?: string | null;
  last_quote_price?: number | null;
  last_quote_source?: string | null;
  updated_at: string;
}

export interface EmaTCycle {
  id: number;
  account_id: number;
  code: string;
  name?: string;
  side: "high_sell" | "low_buy" | string;
  shares: number;
  open_price: number;
  open_datetime: string;
  close_price?: number | null;
  close_datetime?: string | null;
  gross_pnl?: number | null;
  net_pnl?: number | null;
  status: "open" | "closed" | string;
  open_reason?: string | null;
  close_reason?: string | null;
}

export interface EmaTPosition {
  code: string;
  name?: string;
  shares: number;
  avg_cost: number;
  buy_date: string;
}

export interface EmaTOrderEvent {
  id: number;
  account_id: number;
  code: string;
  signal: string;
  direction: "buy" | "sell" | string;
  shares: number;
  price: number;
  trade_datetime: string;
  ema?: number | null;
  upper?: number | null;
  lower?: number | null;
  phase_before?: string | null;
  phase_after?: string | null;
  status: "success" | "pending" | "failed" | string;
  adapter: string;
  client_order_id?: string | null;
  reason?: string | null;
  error?: string | null;
  response_json?: string | null;
  cycle_id?: number | null;
  created_at: string;
}

export interface EmaTAccount {
  id: number;
  name: string;
  initial_cash: number;
  cash: number;
  strategy: string;
  strategy_params: string;
  start_date: string;
  status: string;
}

export interface EmaTStatus {
  success: boolean;
  error?: string;
  account: EmaTAccount;
  params: EmaTParams;
  positions: EmaTPosition[];
  states: EmaTState[];
  today_limit: { opened_cycles: number; completed_cycles: number; orders: number };
  cycle_summary: {
    total: number;
    closed: number;
    wins: number;
    win_rate?: number | null;
    gross_pnl: number;
    net_wins?: number;
    net_win_rate?: number | null;
    net_pnl?: number;
  };
  cycles: EmaTCycle[];
  order_events: EmaTOrderEvent[];
  trades: Array<Record<string, string | number | null>>;
}

export interface EmaTQuoteReadiness {
  code: string;
  name?: string;
  available: boolean;
  fresh: boolean;
  price?: number;
  datetime?: string;
  age_seconds?: number | null;
  source?: string;
  in_session_quote?: boolean;
}

export interface EmaTScanHealth {
  ok: boolean;
  status: "off_session" | "no_run" | "ok" | "stale" | "error" | string;
  message: string;
  market_session: boolean;
  now: string;
  target_interval_seconds: number;
  fresh_quote_max_age_seconds: number;
  stale_after_seconds: number;
  last_run_id?: number | null;
  last_run_age_seconds?: number | null;
}

export interface EmaTExecutionAdapterStatus {
  adapter: string;
  ready: boolean;
  status: string;
  mode: "paper" | "live" | "unsupported" | string;
  message: string;
  supported_adapters: string[];
  live_trading_enabled: boolean;
  broker_order_cmd_configured: boolean;
  broker_account_cmd_configured?: boolean;
  broker_order_status_cmd_configured?: boolean;
  runtime_guard_enabled?: boolean;
  allowed_runtime_advice_levels?: string[];
  risk_limits?: {
    max_order_shares: number;
    max_order_notional: number;
    env?: Record<string, string>;
  };
  required_env: {
    enable: string;
    confirm: string;
    broker_order_cmd: string;
    broker_account_cmd?: string;
    broker_order_status_cmd?: string;
  };
}

export interface EmaTQuoteProviderStatus {
  provider: string;
  ready: boolean;
  status: string;
  mode: "public_snapshot" | "external_bridge" | "unsupported" | string;
  source: string;
  message: string;
  supported_providers: string[];
  quote_cmd_configured: boolean;
  required_env: {
    provider: string;
    quote_cmd: string;
  };
  target_interval_seconds: number;
  fresh_quote_max_age_seconds: number;
  quote_update_max_gap_seconds?: number;
}

export interface EmaTQuoteFeedStatus {
  success: boolean;
  configured: boolean;
  ready: boolean;
  status: "ready" | "partial" | "unreachable" | "not_configured" | string;
  provider_status?: EmaTQuoteProviderStatus;
  base_url?: string | null;
  health_url?: string | null;
  snapshot_url?: string | null;
  codes: string[];
  expected_codes: number;
  quote_count: number;
  missing_codes: string[];
  market_session?: boolean;
  publisher_alive?: boolean;
  last_push_at?: string | null;
  last_push_age_seconds?: number | null;
  fresh_quotes?: number;
  fresh_rate?: number | null;
  max_age_seconds?: number | null;
  latest_quote_datetime?: string | null;
  quote_data_status?: "fresh" | "stale" | "off_session" | "missing" | "unknown" | string;
  health?: {
    success?: boolean;
    status?: string;
    quote_count?: number;
    snapshot_path?: string | null;
    last_push_at?: string | null;
    last_push_stored?: number;
    last_push_rejected?: number;
  } | null;
  snapshot?: {
    success?: boolean;
    quote_count?: number;
    feed?: string;
  } | null;
  errors?: string[];
  message: string;
}

export interface EmaTLiveEvidenceCompact {
  sample_at?: string | null;
  feed_ready?: boolean | null;
  feed_codes?: string | null;
  publisher_alive?: boolean | null;
  last_push_age_seconds?: number | null;
  quote_data_status?: string | null;
  quote_max_age_seconds?: number | null;
  quote_latest?: string | null;
  probe_status?: string | null;
  probe_ready?: boolean | null;
  diagnostics_status?: string | null;
  diagnostics_ready?: boolean | null;
  diagnostics_quote_fresh_rate?: number | null;
  diagnostics_quote_update_rate?: number | null;
  session_status?: string | null;
  session_ready?: boolean | null;
  session_scan_runs?: number | null;
  session_min_required_runs?: number | null;
  admission_status?: string | null;
  admission_allowed?: boolean | null;
  admission_action?: string | null;
}

export interface EmaTLiveEvidenceSummary {
  success: boolean;
  generated_at: string;
  samples: number;
  publisher_alive_samples: number;
  fresh_quote_samples: number;
  session_ready_samples: number;
  latest?: EmaTLiveEvidenceCompact | null;
  ready: boolean;
}

export interface EmaTLiveEvidenceStatus {
  success: boolean;
  generated_at: string;
  data_dir: string;
  evidence_path?: string | null;
  summary_path?: string | null;
  sample_count: number;
  samples: EmaTLiveEvidenceCompact[];
  latest_file_sample?: EmaTLiveEvidenceCompact | null;
  persisted_summary?: EmaTLiveEvidenceSummary | null;
  current_sample?: EmaTLiveEvidenceCompact | null;
  summary: EmaTLiveEvidenceSummary;
  ready: boolean;
  message: string;
  error?: string | null;
}

export interface EmaTBrokerBridgePreflight {
  success: boolean;
  adapter: string;
  adapter_status: EmaTExecutionAdapterStatus;
  runtime_guard?: {
    allowed: boolean;
    level: string;
    action?: string;
    message?: string;
    reasons?: string[];
    warnings?: string[];
    allowed_levels?: string[];
  } | null;
  payload?: Record<string, unknown>;
  broker_response?: Record<string, unknown> | null;
  returncode?: number | null;
  error?: string | null;
}

export interface EmaTBrokerAccountPosition {
  code: string;
  name?: string | null;
  shares: number;
  sellable_shares?: number | null;
  price?: number | null;
  market_value?: number | null;
  raw?: Record<string, unknown>;
}

export interface EmaTBrokerAccountExpectedPosition {
  code: string;
  expected_base_shares: number;
  required_sellable_shares: number;
  t_lot: number;
  actual_shares?: number;
  actual_sellable_shares?: number | null;
  price?: number | null;
  aligned?: boolean;
}

export interface EmaTBrokerAccountIssue {
  severity: "block" | "watch" | string;
  name: string;
  code?: string | null;
  message: string;
}

export interface EmaTBrokerAccountStatus {
  success: boolean;
  adapter: string;
  ready: boolean;
  status: string;
  message: string;
  broker_account_cmd_configured?: boolean;
  timeout_seconds?: number;
  required_env?: {
    broker_account_cmd: string;
  };
}

export interface EmaTBrokerAccountReconcile {
  success: boolean;
  ready: boolean;
  status: string;
  adapter: string;
  account_name?: string;
  account_id?: number | null;
  generated_at?: string;
  params?: {
    codes: string[];
    initial_shares: number;
    t_lot: number;
  };
  bridge_status?: EmaTBrokerAccountStatus;
  cash?: number | null;
  required_cash_for_one_low_buy?: number | null;
  positions?: EmaTBrokerAccountPosition[];
  expected_positions?: EmaTBrokerAccountExpectedPosition[];
  issues?: EmaTBrokerAccountIssue[];
  warnings?: EmaTBrokerAccountIssue[];
  summary?: {
    expected_codes: number;
    matched_codes: number;
    aligned_codes: number;
    blocking_issues: number;
    warnings: number;
  };
  message?: string;
  error?: string | null;
}

export interface EmaTBrokerOrderStatusBridge {
  success: boolean;
  adapter: string;
  ready: boolean;
  status: string;
  message: string;
  broker_order_status_cmd_configured: boolean;
  timeout_seconds?: number;
  required_env?: {
    broker_order_status_cmd: string;
  };
}

export interface EmaTBrokerOrderStatusReconcile {
  success: boolean;
  adapter: string;
  account_id?: number;
  account_name?: string;
  pending_count: number;
  checked: number;
  applied: number;
  message?: string;
  error?: string | null;
  results: Array<Record<string, string | number | boolean | null>>;
}

export interface EmaTBridgeRehearsalCheck {
  name: string;
  configured: boolean;
  success: boolean;
  status: "ok" | "missing_cmd" | "failed" | "skipped" | string;
  schema?: string | null;
  returncode?: number | null;
  error?: string | null;
  response?: Record<string, unknown>;
}

export interface EmaTBridgeRehearsal {
  success: boolean;
  ready: boolean;
  adapter: string;
  account_name: string;
  account_id?: number | null;
  codes: string[];
  generated_at: string;
  send_order_requested: boolean;
  send_order_allowed: boolean;
  required_env: Record<string, string>;
  checks: Record<string, EmaTBridgeRehearsalCheck>;
  summary: {
    required_checks: string[];
    required_ok: boolean;
    order_check: "ok" | "skipped" | "failed" | string;
    ok_count: number;
    total_count: number;
  };
}

export interface EmaTPendingLiveOrderSummary {
  success: boolean;
  adapter: string;
  trade_date?: string | null;
  pending_count: number;
  accounts: Array<{
    account_name: string;
    account_id?: number | null;
    exists: boolean;
    pending_count: number;
    codes: string[];
    by_code?: Record<string, number>;
    orders: Array<Record<string, unknown>>;
  }>;
}

export interface EmaTReadiness {
  success: boolean;
  account_ready: boolean;
  live_data_ready: boolean;
  execution_ready: boolean;
  execution_adapter_status?: EmaTExecutionAdapterStatus;
  account_id?: number;
  account_name?: string;
  params?: EmaTParams;
  now?: string;
  market_session?: boolean;
  quote_source?: string;
  quote_provider?: string;
  quote_provider_status?: EmaTQuoteProviderStatus;
  scan_interval_seconds?: number;
  stale_threshold_seconds?: number;
  fresh_quotes?: number;
  total_quotes?: number;
  quotes?: EmaTQuoteReadiness[];
  scan_health?: EmaTScanHealth;
  tradingview_watchlist?: {
    success: boolean;
    codes: string[];
    source?: string;
    source_file?: string;
    watchlist_id?: number;
    watchlist_name?: string;
    modified?: string;
    scanned_files?: number;
    error?: string;
  };
  live_trading_enabled?: boolean;
  error?: string;
}

export interface EmaTRunResult {
  success: boolean;
  account_id?: number;
  mode?: string;
  quote_source?: string;
  quote_provider?: string;
  quote_provider_status?: EmaTQuoteProviderStatus;
  processed_bars?: number;
  processed_quotes?: number;
  skipped_quotes?: number;
  n_actions?: number;
  n_success?: number;
  observations?: Array<Record<string, string | number | boolean | null>>;
  actions?: Array<Record<string, string | number | boolean | null>>;
  error?: string;
}

export interface EmaTBacktestResult {
  success: boolean;
  params: EmaTParams;
  start_date: string;
  end_date: string;
  initial_nav: number;
  final_nav: number;
  cash: number;
  market_value: number;
  total_return_pct: number;
  total_t_pnl: number;
  closed_cycles: number;
  win_rate?: number | null;
  avg_t_pnl?: number | null;
  profit_factor?: number | null;
  max_cycle_win?: number | null;
  max_cycle_loss?: number | null;
  open_cycles: number;
  cycles: Array<Record<string, string | number | null>>;
}

export interface EmaTOptimizeResult {
  success: boolean;
  best?: (EmaTBacktestResult & { score: number }) | null;
  results: Array<EmaTBacktestResult & { score: number }>;
}

export interface EmaTOptimizationPick {
  params?: Partial<EmaTParams>;
  score?: number | null;
  stability_score?: number | null;
  total_t_pnl?: number | null;
  win_rate?: number | null;
  closed_cycles?: number | null;
  avg_t_pnl?: number | null;
  profit_factor?: number | null;
  max_cycle_loss?: number | null;
  open_cycles?: number | null;
  flags?: string[];
  per_code?: EmaTPerCodeDiagnosticItem[];
  source?: string;
  t_enabled_codes?: string[];
  excluded_codes?: string[];
  split?: Record<string, string | number | null>;
}

export interface EmaTPerCodeDiagnosticItem {
  code: string;
  closed_cycles: number;
  wins: number;
  net_pnl: number;
  gross_profit?: number;
  gross_loss?: number;
  win_rate?: number | null;
  avg_t_pnl?: number | null;
  profit_factor?: number | null;
  max_cycle_win?: number | null;
  max_cycle_loss?: number | null;
  open_cycle?: boolean;
  open_side?: string | null;
  holding_shares?: number;
  last_price?: number | null;
  verdict?: "leader" | "tradeable" | "drag" | "watch" | "no_trade" | string;
}

export interface EmaTPerCodeDiagnostics {
  items: EmaTPerCodeDiagnosticItem[];
  leaders: EmaTPerCodeDiagnosticItem[];
  drags: EmaTPerCodeDiagnosticItem[];
  watch: EmaTPerCodeDiagnosticItem[];
  summary: {
    codes: number;
    traded_codes: number;
    positive_codes: number;
    negative_codes: number;
    open_cycle_codes: number;
    net_pnl: number;
  };
}

export interface EmaTOptimizationReport {
  success: boolean;
  generated_at: string;
  codes: string[];
  start_date: string;
  end_date: string;
  recommendations: {
    baseline?: EmaTOptimizationPick | null;
    profit?: EmaTOptimizationPick | null;
    win_rate?: EmaTOptimizationPick | null;
    robust?: EmaTOptimizationPick | null;
    active_t?: EmaTOptimizationPick | null;
  };
  rankings?: {
    score?: EmaTOptimizationPick[];
    profit?: EmaTOptimizationPick[];
    win_rate?: EmaTOptimizationPick[];
    robust?: EmaTOptimizationPick[];
  };
  per_code_diagnostics?: {
    baseline?: EmaTPerCodeDiagnostics | null;
    profit?: EmaTPerCodeDiagnostics | null;
    win_rate?: EmaTPerCodeDiagnostics | null;
    robust?: EmaTPerCodeDiagnostics | null;
    active_t?: EmaTPerCodeDiagnostics | null;
  };
  notes?: string[];
}

export type EmaTManagedAccountStatus = Omit<
  Partial<EmaTStatus>,
  "account" | "params" | "cycle_summary"
> & {
  account: EmaTAccount;
  params: EmaTParams;
  cycle_summary: EmaTStatus["cycle_summary"];
  positions?: EmaTPosition[];
  states?: EmaTState[];
  today_limit?: EmaTStatus["today_limit"];
  detail_mode?: "compact" | string;
};

export interface EmaTManagedAccountItem {
  success: boolean;
  account_name: string;
  status?: EmaTManagedAccountStatus;
  error?: string;
}

export interface EmaTManagedStatus {
  success: boolean;
  compact?: boolean;
  accounts: EmaTManagedAccountItem[];
}

export interface EmaTEnsureOptimizedResult {
  success: boolean;
  account_id?: number;
  account_name?: string;
  params?: EmaTParams;
  seeded?: Array<Record<string, string | number | boolean | null>>;
  backfill?: EmaTRunResult;
  optimization?: {
    success?: boolean;
    best?: EmaTBacktestResult & { score: number };
    top?: Array<EmaTBacktestResult & { score: number }>;
  };
  optimization_report?: {
    success?: boolean;
    best?: EmaTOptimizationPick;
    robust?: EmaTOptimizationPick;
    active_t?: EmaTOptimizationPick;
    profit?: EmaTOptimizationPick;
    win_rate?: EmaTOptimizationPick;
    notes?: string[];
  };
  error?: string;
}

export interface EmaTTradingViewSyncAccountPreview {
  account_name: string;
  account_id?: number | null;
  exists: boolean;
  current_codes: string[];
  missing_codes: string[];
  extra_codes: string[];
  needs_sync: boolean;
  params?: EmaTParams;
}

export interface EmaTTradingViewSyncPreview {
  success: boolean;
  watchlist?: EmaTReadiness["tradingview_watchlist"];
  desired_codes: string[];
  accounts: EmaTTradingViewSyncAccountPreview[];
  needs_sync: boolean;
  error?: string;
}

export interface EmaTTradingViewSyncResult {
  success: boolean;
  preview_before?: EmaTTradingViewSyncPreview;
  baseline?: { success: boolean; account_id?: number; account_name?: string; params?: EmaTParams; backfill?: EmaTRunResult; error?: string };
  optimized?: EmaTEnsureOptimizedResult;
  win_rate?: EmaTEnsureOptimizedResult;
  robust?: EmaTEnsureOptimizedResult;
  preview_after?: EmaTTradingViewSyncPreview;
  error?: string;
}

export interface EmaTScanRun {
  id: number;
  trigger: string;
  account_names: string[];
  success: boolean;
  processed_quotes: number;
  skipped_quotes: number;
  n_actions: number;
  n_success: number;
  started_at: string;
  finished_at: string;
  duration_ms: number;
  error?: string | null;
}

export interface EmaTScanRuns {
  success: boolean;
  last_run?: EmaTScanRun | null;
  runs: EmaTScanRun[];
  health?: EmaTScanHealth;
}

export interface EmaTRealtimeSchedulerJob {
  id: string;
  exists: boolean;
  enabled: boolean;
  next_run?: string | null;
  trigger?: string | null;
}

export interface EmaTRealtimeSchedulerStatus {
  success: boolean;
  running: boolean;
  enabled: boolean;
  interval_seconds: number;
  startup_catchup_disabled?: boolean;
  startup_catchup_env?: string;
  job_ids: string[];
  jobs: EmaTRealtimeSchedulerJob[];
  acceptance_job_ids?: string[];
  acceptance_jobs?: EmaTRealtimeSchedulerJob[];
  acceptance_enabled?: boolean;
  acceptance_latest?: EmaTSessionAcceptanceSnapshot | null;
  acceptance_summary?: {
    total: number;
    ready: number;
    hold: number;
    fail: number;
  } | null;
  go_live_job_ids?: string[];
  go_live_jobs?: EmaTRealtimeSchedulerJob[];
  go_live_enabled?: boolean;
  go_live_latest?: EmaTGoLiveReportSnapshot | null;
  go_live_summary?: {
    total: number;
    shadow_ready: number;
    live_ready: number;
    hold: number;
    block: number;
  } | null;
  last_run?: EmaTScanRun | null;
  scan_health?: EmaTScanHealth | null;
  quote_audit_summary?: EmaTQuoteAuditSummary | null;
  message?: string;
  requested_enabled?: boolean;
  missing_jobs?: string[];
}

export interface EmaTQuoteAuditSummary {
  total: number;
  fresh: number;
  fresh_rate?: number | null;
  status_counts: Record<string, number>;
  max_age_seconds?: number | null;
  avg_age_seconds?: number | null;
  code_fresh_rates?: Record<string, number | null>;
}

export interface EmaTQuoteUpdateCodeSummary {
  samples: number;
  possible_advances: number;
  advances: number;
  duplicates: number;
  regressions: number;
  update_rate?: number | null;
  max_update_gap_seconds?: number | null;
  p95_update_gap_seconds?: number | null;
  latest_quote_datetime?: string | null;
  ok: boolean;
}

export interface EmaTQuoteUpdateCadence {
  ok: boolean;
  sample_codes: number;
  ok_codes: number;
  total_samples: number;
  overall_update_rate?: number | null;
  min_code_update_rate?: number | null;
  max_update_gap_seconds?: number | null;
  p95_update_gap_seconds?: number | null;
  lagging_codes: Array<{ code: string } & EmaTQuoteUpdateCodeSummary>;
  per_code: Record<string, EmaTQuoteUpdateCodeSummary>;
  thresholds: {
    target_interval_seconds: number;
    max_update_gap_seconds: number;
    min_update_rate: number;
  };
}

export interface EmaTQuoteAuditRow {
  id?: number;
  scan_run_id?: number | null;
  account_id?: number | null;
  account_name?: string | null;
  code: string;
  status: string;
  fresh: boolean;
  quote_datetime?: string | null;
  quote_age_seconds?: number | null;
  price?: number | null;
  market_session: boolean;
  skipped_reason?: string | null;
  source?: string | null;
  created_at: string;
}

export interface EmaTQuoteAudit {
  success: boolean;
  summary: EmaTQuoteAuditSummary;
  update_cadence?: EmaTQuoteUpdateCadence;
  checks: EmaTQuoteAuditRow[];
}

export interface EmaTQuoteProviderPreflight {
  success: boolean;
  ready: boolean;
  status: "pass" | "hold" | "fail" | string;
  action: string;
  provider_status: EmaTQuoteProviderStatus;
  market_session: boolean;
  generated_at: string;
  codes: string[];
  fresh_quotes: number;
  total_quotes: number;
  summary: EmaTQuoteAuditSummary;
  checks: EmaTQuoteAuditRow[];
  reasons: string[];
  warnings: string[];
  thresholds: {
    max_quote_age_seconds: number;
    scan_interval_seconds: number;
    max_quote_update_gap_seconds?: number;
  };
}

export interface EmaTQuoteSoak {
  success: boolean;
  ready: boolean;
  status: "pass" | "hold" | "fail" | string;
  action: string;
  generated_at: string;
  provider: string;
  provider_status?: EmaTQuoteProviderStatus;
  codes: string[];
  sample_count: number;
  interval_seconds: number;
  observed_started_at?: string | null;
  observed_finished_at?: string | null;
  market_session?: boolean;
  quote_summary?: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  fetch_errors?: Array<Record<string, string | number | null>>;
  reasons: string[];
  warnings: string[];
  thresholds: {
    poll_interval_seconds: number;
    target_interval_seconds: number;
    max_quote_age_seconds: number;
    min_quote_fresh_rate: number;
    max_update_gap_seconds: number;
    min_update_rate: number;
  };
}

export interface EmaTRuntimeAdviceAccount {
  account_name: string;
  success: boolean;
  account_id?: number | null;
  params?: Partial<EmaTParams>;
  today_opened: number;
  today_max: number;
  open_cycles: number;
  net_win_rate?: number | null;
  net_pnl?: number | null;
}

export interface EmaTRuntimeAdvice {
  success: boolean;
  level: "off_session" | "ready" | "watch" | "pause" | "manual" | string;
  action: string;
  message: string;
  reasons: string[];
  warnings: string[];
  market_session: boolean;
  live_data_ready: boolean;
  execution_ready: boolean;
  quote_provider_status?: EmaTQuoteProviderStatus;
  scan_health?: EmaTScanHealth;
  quote_audit_summary?: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  last_run?: EmaTScanRun | null;
  accounts: EmaTRuntimeAdviceAccount[];
}

export interface EmaTLiveAdmission {
  success: boolean;
  status: "go" | "hold" | "block" | string;
  action: string;
  allowed: boolean;
  adapter: string;
  market_session: boolean;
  generated_at: string;
  reasons: string[];
  warnings: string[];
  thresholds: {
    min_quote_fresh_rate: number;
    max_quote_age_seconds: number;
    scan_stale_after_seconds: number;
    max_quote_update_gap_seconds?: number;
    min_quote_update_rate?: number;
    session_acceptance_window_minutes?: number | null;
  };
  runtime_advice?: {
    level?: string | null;
    action?: string | null;
    message?: string | null;
  };
  scan_health?: EmaTScanHealth;
  session_acceptance?: EmaTSessionAcceptance;
  quote_provider_status?: EmaTQuoteProviderStatus;
  quote_audit_summary?: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  adapter_status?: EmaTExecutionAdapterStatus;
  broker_preflight?: EmaTBrokerBridgePreflight | null;
  broker_account?: EmaTBrokerAccountReconcile | null;
  broker_order_status?: EmaTBrokerOrderStatusBridge | null;
  pending_orders?: EmaTPendingLiveOrderSummary | null;
  accounts: EmaTRuntimeAdviceAccount[];
}

export interface EmaTShadowReport {
  success: boolean;
  trade_date: string;
  generated_at: string;
  market_session: boolean;
  readiness: "ready" | "hold" | "watch" | "blocked" | "no_data" | string;
  reasons: string[];
  summary: {
    scan_runs: number;
    successful_scans: number;
    scan_success_rate?: number | null;
    processed_quotes: number;
    skipped_quotes: number;
    actions: number;
    successful_actions: number;
    quote_fresh_rate?: number | null;
    quote_max_age_seconds?: number | null;
    quote_update_rate?: number | null;
    quote_max_update_gap_seconds?: number | null;
  };
  quote_summary: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  skipped_reason_counts: Record<string, number>;
  recent_actions: Array<Record<string, string | number | boolean | null>>;
  recent_observations: Array<Record<string, string | number | boolean | null>>;
  scan_runs: EmaTScanRun[];
  accounts: EmaTRuntimeAdviceAccount[];
  runtime_advice: {
    level?: string | null;
    action?: string | null;
    message?: string | null;
  };
  live_admission: {
    status?: string | null;
    action?: string | null;
    allowed?: boolean | null;
    message?: string | null;
  };
}

export interface EmaTRealtimeDiagnostics {
  success: boolean;
  trade_date: string;
  generated_at: string;
  market_session: boolean;
  status: "ready" | "off_session" | "no_scan" | "scan_gap" | "quote_sla_gap" | "quote_update_gap" | string;
  ready: boolean;
  message: string;
  summary: {
    scan_runs: number;
    successful_scans: number;
    scan_success_rate?: number | null;
    processed_quotes: number;
    skipped_quotes: number;
    actions: number;
    successful_actions: number;
    quote_fresh_rate?: number | null;
    quote_max_age_seconds?: number | null;
    scan_interval_ok: boolean;
    quote_sla_ok: boolean;
    quote_update_ok?: boolean;
    quote_update_rate?: number | null;
    quote_max_update_gap_seconds?: number | null;
  };
  scan_interval_summary: {
    target_interval_seconds: number;
    stale_after_seconds: number;
    sample_runs: number;
    interval_count: number;
    avg_interval_seconds?: number | null;
    max_interval_seconds?: number | null;
    p95_interval_seconds?: number | null;
    latest_intervals_seconds: number[];
    avg_duration_ms?: number | null;
    max_duration_ms?: number | null;
  };
  scan_health?: EmaTScanHealth;
  quote_summary: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  skipped_reason_counts: Record<string, number>;
  recent_actions: Array<Record<string, string | number | boolean | null>>;
  recent_observations: Array<Record<string, string | number | boolean | null>>;
  runtime_advice: {
    level?: string | null;
    action?: string | null;
    message?: string | null;
  };
  live_admission: {
    status?: string | null;
    action?: string | null;
    allowed?: boolean | null;
    message?: string | null;
  };
}

export interface EmaTRealtimeAuditCheck {
  key: string;
  label: string;
  status: "pass" | "hold" | "fail" | string;
  required: boolean;
  message: string;
  details: Record<string, unknown>;
}

export interface EmaTRealtimeAuditAccount {
  account_name: string;
  success: boolean;
  account_id?: number | null;
  params?: Partial<EmaTParams>;
  today_opened?: number;
  today_max?: number;
  positions?: Array<{
    code: string;
    shares: number;
    expected_shares: number;
    phase: string;
    ok: boolean;
  }>;
  open_cycles?: number;
  net_win_rate?: number | null;
  net_pnl?: number | null;
}

export interface EmaTRealtimeAudit {
  success: boolean;
  trade_date: string;
  generated_at: string;
  market_session: boolean;
  status: "ready" | "hold" | "fail" | string;
  ready: boolean;
  message: string;
  summary: {
    checks: number;
    passed: number;
    held: number;
    failed: number;
    required_failed: number;
    required_held: number;
    accounts: number;
    watchlist_codes: number;
  };
  checks: EmaTRealtimeAuditCheck[];
  accounts: EmaTRealtimeAuditAccount[];
  scheduler?: {
    running?: boolean;
    enabled?: boolean;
    interval_seconds?: number;
    last_run?: EmaTScanRun | null;
    scan_health?: EmaTScanHealth | null;
  };
  diagnostics?: {
    status?: string;
    ready?: boolean;
    summary?: EmaTRealtimeDiagnostics["summary"];
    runtime_advice?: EmaTRealtimeDiagnostics["runtime_advice"];
    live_admission?: EmaTRealtimeDiagnostics["live_admission"];
  };
  session_acceptance?: Partial<EmaTSessionAcceptance> | null;
  runtime_advice?: {
    level?: string | null;
    action?: string | null;
    message?: string | null;
    warnings?: string[];
  };
  live_admission?: {
    status?: string | null;
    action?: string | null;
    allowed?: boolean | null;
    reasons?: string[];
  };
}

export interface EmaTSessionAcceptanceCheck {
  key: string;
  status: "pass" | "hold" | "fail" | string;
  message: string;
}

export interface EmaTSessionAcceptance {
  success: boolean;
  trade_date: string;
  generated_at: string;
  window_minutes: number;
  window_start: string;
  window_end: string;
  market_session: boolean;
  status: "ready" | "hold" | "warmup" | "scan_gap" | "quote_gap" | "quote_update_gap" | string;
  ready: boolean;
  message: string;
  thresholds: {
    target_interval_seconds: number;
    min_scan_coverage_pct: number;
    min_scan_success_rate: number;
    max_p95_interval_seconds: number;
    max_scan_gap_seconds: number;
    min_quote_fresh_rate: number;
    max_quote_age_seconds: number;
    max_quote_update_gap_seconds?: number;
    min_quote_update_rate?: number;
  };
  summary: {
    observation_seconds: number;
    expected_runs: number;
    min_required_runs: number;
    scan_runs: number;
    successful_scans: number;
    scan_success_rate?: number | null;
    actions: number;
    successful_actions: number;
    processed_quotes: number;
    skipped_quotes: number;
  };
  checks: EmaTSessionAcceptanceCheck[];
  scan_interval_summary: EmaTRealtimeDiagnostics["scan_interval_summary"];
  quote_summary: EmaTQuoteAuditSummary;
  quote_update_summary?: EmaTQuoteUpdateCadence;
  recent_scan_runs: EmaTScanRun[];
  recent_actions: Array<Record<string, string | number | boolean | null>>;
  recent_observations: Array<Record<string, string | number | boolean | null>>;
}

export interface EmaTSessionAcceptanceSnapshot {
  id: number;
  trigger: string;
  trade_date: string;
  window_minutes: number;
  status: string;
  ready: boolean;
  market_session: boolean;
  scan_runs: number;
  min_required_runs: number;
  scan_success_rate?: number | null;
  quote_fresh_rate?: number | null;
  p95_interval_seconds?: number | null;
  actions: number;
  successful_actions: number;
  generated_at: string;
  result?: EmaTSessionAcceptance;
}

export interface EmaTSessionAcceptanceSnapshots {
  success: boolean;
  trade_date: string;
  latest?: EmaTSessionAcceptanceSnapshot | null;
  snapshots: EmaTSessionAcceptanceSnapshot[];
  summary: {
    total: number;
    ready: number;
    hold: number;
    fail: number;
  };
}

export interface EmaTSessionAcceptanceSnapshotRecord {
  success: boolean;
  snapshot_id: number;
  trigger: string;
  acceptance: EmaTSessionAcceptance;
}

export interface EmaTPaperChampionCandidate {
  account_name: string;
  success: boolean;
  account_id?: number | null;
  score: number;
  score_components: Record<string, number>;
  migration_status: "ready" | "hold_open_cycle" | string;
  migration_message: string;
  params?: Partial<EmaTParams> & {
    disabled_codes?: string[];
  };
  metrics: {
    closed_cycles: number;
    total_cycles: number;
    net_pnl: number;
    net_win_rate: number;
    net_wins: number;
  };
  open_cycles: number;
  open_states: Array<Record<string, string | number | null>>;
}

export interface EmaTPaperChampion {
  success: boolean;
  generated_at: string;
  champion?: EmaTPaperChampionCandidate | null;
  best_net?: EmaTPaperChampionCandidate | null;
  best_win_rate?: EmaTPaperChampionCandidate | null;
  clean_migration_candidate?: EmaTPaperChampionCandidate | null;
  ranked: EmaTPaperChampionCandidate[];
  warnings: string[];
  notes: string[];
}

export interface EmaTGoLiveCheck {
  key: string;
  label: string;
  status: "pass" | "hold" | "fail" | string;
  message: string;
  required_for_shadow: boolean;
  required_for_live: boolean;
  details: Record<string, unknown>;
}

export interface EmaTGoLiveReport {
  success: boolean;
  generated_at: string;
  trade_date: string;
  market_session: boolean;
  status: "hold" | "block" | "shadow_ready" | "live_ready" | string;
  shadow_ready: boolean;
  live_ready: boolean;
  message: string;
  next_actions: string[];
  summary: {
    checks: number;
    passed: number;
    held: number;
    failed: number;
    shadow_required: number;
    live_required: number;
  };
  recommended: {
    shadow_account?: string | null;
    live_account?: string | null;
    champion_account?: string | null;
    clean_candidate_status?: string | null;
  };
  checks: EmaTGoLiveCheck[];
  watchlist?: EmaTReadiness["tradingview_watchlist"];
  scheduler?: EmaTRealtimeSchedulerStatus;
  session_acceptance?: EmaTSessionAcceptance;
  session_snapshot?: EmaTSessionAcceptanceSnapshotRecord | null;
  session_snapshots?: EmaTSessionAcceptanceSnapshots;
  realtime_diagnostics?: Partial<EmaTRealtimeDiagnostics>;
  realtime_audit?: Partial<EmaTRealtimeAudit>;
  paper_champion?: EmaTPaperChampion;
  live_admission?: EmaTLiveAdmission;
}

export interface EmaTGoLiveReportSnapshot {
  id: number;
  trigger: string;
  trade_date: string;
  status: string;
  shadow_ready: boolean;
  live_ready: boolean;
  market_session: boolean;
  shadow_account?: string | null;
  live_account?: string | null;
  champion_account?: string | null;
  session_status?: string | null;
  admission_status?: string | null;
  checks: number;
  passed: number;
  held: number;
  failed: number;
  generated_at: string;
  result?: EmaTGoLiveReport;
}

export interface EmaTGoLiveReportSnapshots {
  success: boolean;
  trade_date: string;
  latest?: EmaTGoLiveReportSnapshot | null;
  reports: EmaTGoLiveReportSnapshot[];
  summary: {
    total: number;
    shadow_ready: number;
    live_ready: number;
    hold: number;
    block: number;
  };
}

export interface EmaTGoLiveReportRecord {
  success: boolean;
  report_id: number;
  trigger: string;
  report: EmaTGoLiveReport;
}

export const marketApi = {
  getStocks: (params?: { market?: string; industry?: string }) =>
    api.get<Stock[]>("/api/market/stocks", { params }),

  getKline: (code: string, params?: { start_date?: string; end_date?: string; limit?: number }) =>
    api.get<KlineBar[]>(`/api/market/kline/${code}`, { params }),

  getIndex: (code: string, limit?: number) =>
    api.get<KlineBar[]>(`/api/market/index/${code}`, { params: { limit } }),

  getNorthFlow: (days?: number) =>
    api.get<NorthFlowItem[]>("/api/market/north-flow", { params: { days } }),

  getOverview: () =>
    api.get<MarketOverview>("/api/market/overview"),

  getIndices: () =>
    api.get<IndexSummary[]>("/api/market/indices"),

  getRealtimeQuotes: (codes: string[]) =>
    api.get<RealtimeQuote[]>("/api/market/realtime", { params: { codes: codes.join(",") } }),

  getIntradayLine: (code: string, params?: { limit?: number }) =>
    api.get<IntradayLine>(`/api/market/intraday/${code}`, { params }),

  getHotspots: (params?: { top?: number; include_details?: boolean }) =>
    api.get<HotspotsResponse>("/api/market/hotspots", { params }),

  getHotspotDetail: (topic: string) =>
    api.get<HotspotDetail>(`/api/market/hotspots/${encodeURIComponent(topic)}`),
};

export const strategyApi = {
  getFactorRanking: (factor: string, topN?: number) =>
    api.get<FactorRankItem[]>("/api/strategy/factor-ranking", {
      params: { factor, top_n: topN },
    }),

  getMarketBreadth: (days?: number) =>
    api.get<MarketBreadthItem[]>("/api/strategy/market-breadth", { params: { days } }),

  getBacktestSummary: () =>
    api.get("/api/strategy/backtest-summary"),

  getChinextBeater: (candidateDate?: string | null) =>
    api.get<ChinextStrategySummary>("/api/strategy/chinext-beater", {
      params: candidateDate ? { candidate_date: candidateDate } : undefined,
    }),

  getChinextBeaterRefreshStatus: () =>
    api.get<ChinextRefreshStatus>("/api/strategy/chinext-beater/refresh-status"),

  refreshChinextBeater: () =>
    api.post<ChinextRefreshStatus>("/api/strategy/chinext-beater/refresh"),

  getChinextIntradayPreview: () =>
    api.get<ChinextIntradayPreview>("/api/strategy/chinext-beater/intraday-preview"),

  getChinextIntradayPreviewStatus: () =>
    api.get<ChinextIntradayPreviewStatus>("/api/strategy/chinext-beater/intraday-preview/status"),

  refreshChinextIntradayPreview: () =>
    api.post<ChinextIntradayPreviewStatus>("/api/strategy/chinext-beater/intraday-preview"),

  getBetaValue: () =>
    api.get<BetaValueSummary>("/api/strategy/beta-value"),

  getBetaValueStatus: () =>
    api.get<BetaValueStatus>("/api/strategy/beta-value/status"),

  refreshBetaValue: () =>
    api.post<BetaValueStatus>("/api/strategy/beta-value/refresh"),

  getSectorPerformance: () =>
    api.get("/api/strategy/sector-performance"),
};

export const dataApi = {
  getStatus: () => api.get<DataStatus>("/api/data/status"),
  getStockDetail: (code: string) => api.get<StockDetail>(`/api/data/stock/${code}`),
};

export const signalsApi = {
  getAuctionGap: (tradeDate?: string) =>
    api.get<SignalsResponse>("/api/signals/auction-gap", { params: { trade_date: tradeDate } }),

  getAuctionGapHistory: (days?: number) =>
    api.get("/api/signals/auction-gap/history", { params: { days } }),
};

export const emaTApi = {
  getDefaults: () => api.get<Partial<EmaTParams> & { account_name: string }>("/api/ema-t/defaults"),

  ensureAccount: (data: EmaTEnsureRequest) =>
    api.post<{ success: boolean; account_id: number; backfill?: EmaTRunResult; error?: string }>("/api/ema-t/accounts/ensure", data),

  ensureOptimizedAccount: (data: EmaTEnsureRequest) =>
    api.post<EmaTEnsureOptimizedResult>("/api/ema-t/accounts/ensure-optimized", data),

  ensureWinRateAccount: (data: EmaTEnsureRequest) =>
    api.post<EmaTEnsureOptimizedResult>("/api/ema-t/accounts/ensure-win-rate", data),

  ensureRobustAccount: (data: EmaTEnsureRequest) =>
    api.post<EmaTEnsureOptimizedResult>("/api/ema-t/accounts/ensure-robust", data),

  getManagedStatus: (params?: { compact?: boolean }) =>
    api.get<EmaTManagedStatus>("/api/ema-t/accounts/managed/status", { params }),

  getScanRuns: (limit?: number) =>
    api.get<EmaTScanRuns>("/api/ema-t/scan-runs", { params: { limit } }),

  getQuoteAudit: (limit?: number) =>
    api.get<EmaTQuoteAudit>("/api/ema-t/quote-audit", { params: { limit } }),

  getRuntimeAdvice: () =>
    api.get<EmaTRuntimeAdvice>("/api/ema-t/runtime-advice"),

  getShadowReport: (params?: { trade_date?: string; limit?: number }) =>
    api.get<EmaTShadowReport>("/api/ema-t/shadow-report", { params }),

  getRealtimeDiagnostics: (params?: { trade_date?: string; limit?: number }) =>
    api.get<EmaTRealtimeDiagnostics>("/api/ema-t/realtime-diagnostics", { params }),

  getRealtimeAudit: (params?: { trade_date?: string; limit?: number }) =>
    api.get<EmaTRealtimeAudit>("/api/ema-t/realtime-audit", { params }),

  getSessionAcceptance: (params?: { trade_date?: string; window_minutes?: number; limit?: number }) =>
    api.get<EmaTSessionAcceptance>("/api/ema-t/session-acceptance", { params }),

  getSessionAcceptanceSnapshots: (params?: { trade_date?: string; limit?: number }) =>
    api.get<EmaTSessionAcceptanceSnapshots>("/api/ema-t/session-acceptance/snapshots", { params }),

  recordSessionAcceptanceSnapshot: (params?: { window_minutes?: number; trigger?: string }) =>
    api.post<EmaTSessionAcceptanceSnapshotRecord>("/api/ema-t/session-acceptance/snapshots", null, { params }),

  getPaperChampion: () =>
    api.get<EmaTPaperChampion>("/api/ema-t/paper-champion"),

  getGoLiveReport: (params?: { adapter?: string; window_minutes?: number; quote_audit_limit?: number }) =>
    api.get<EmaTGoLiveReport>("/api/ema-t/go-live-report", { params }),

  recordGoLiveReport: (params?: { adapter?: string; window_minutes?: number; quote_audit_limit?: number }) =>
    api.post<EmaTGoLiveReportRecord>("/api/ema-t/go-live-report", null, { params }),

  getGoLiveReportSnapshots: (params?: { trade_date?: string; limit?: number }) =>
    api.get<EmaTGoLiveReportSnapshots>("/api/ema-t/go-live-report/snapshots", { params }),

  getLiveAdmission: (params?: { adapter?: string; quote_audit_limit?: number }) =>
    api.get<EmaTLiveAdmission>("/api/ema-t/live-admission", { params }),

  getRealtimeSchedulerStatus: () =>
    api.get<EmaTRealtimeSchedulerStatus>("/api/ema-t/realtime-scheduler/status"),

  toggleRealtimeScheduler: (enabled: boolean) =>
    api.post<EmaTRealtimeSchedulerStatus>("/api/ema-t/realtime-scheduler/toggle", null, { params: { enabled } }),

  getStatus: (accountId: number) =>
    api.get<EmaTStatus>(`/api/ema-t/accounts/${accountId}/status`),

  getCurrentStatus: () =>
    api.get<EmaTStatus>("/api/ema-t/accounts/current/status"),

  getReadiness: () =>
    api.get<EmaTReadiness>("/api/ema-t/readiness"),

  getExecutionAdapterStatus: (adapter?: string) =>
    api.get<EmaTExecutionAdapterStatus>("/api/ema-t/execution-adapter/status", { params: { adapter } }),

  getQuoteProviderStatus: (provider?: string) =>
    api.get<EmaTQuoteProviderStatus>("/api/ema-t/quote-provider/status", { params: { provider } }),

  getQuoteFeedStatus: (params?: { codes?: string }) =>
    api.get<EmaTQuoteFeedStatus>("/api/ema-t/quote-feed/status", { params }),

  getLiveEvidence: (params?: { limit?: number; window_minutes?: number; adapter?: string; include_current?: boolean }) =>
    api.get<EmaTLiveEvidenceStatus>("/api/ema-t/live-evidence", { params }),

  preflightQuoteProvider: (params?: { provider?: string; codes?: string; account_name?: string }) =>
    api.get<EmaTQuoteProviderPreflight>("/api/ema-t/quote-provider/preflight", { params }),

  runQuoteSoak: (params?: { provider?: string; codes?: string; account_name?: string; samples?: number; interval_seconds?: number }) =>
    api.post<EmaTQuoteSoak>("/api/ema-t/quote-provider/soak", null, { params }),

  preflightBrokerBridge: (params?: { adapter?: string; account_id?: number | null; enforce_runtime_guard?: boolean }) =>
    api.get<EmaTBrokerBridgePreflight>("/api/ema-t/broker-bridge/preflight", { params }),

  getBrokerAccountStatus: (params?: { adapter?: string }) =>
    api.get<EmaTBrokerAccountStatus>("/api/ema-t/broker-account/status", { params }),

  getBrokerAccountReconcile: (params?: { adapter?: string; account_name?: string; codes?: string }) =>
    api.get<EmaTBrokerAccountReconcile>("/api/ema-t/broker-account/reconcile", { params }),

  getBrokerOrderStatus: (params?: { adapter?: string }) =>
    api.get<EmaTBrokerOrderStatusBridge>("/api/ema-t/broker-order-status/status", { params }),

  reconcileBrokerOrderStatus: (params?: { adapter?: string; account_name?: string; account_id?: number | null; codes?: string }) =>
    api.post<EmaTBrokerOrderStatusReconcile>("/api/ema-t/broker-order-status/reconcile", null, { params }),

  rehearseBridge: (params?: { adapter?: string; account_name?: string; codes?: string; send_order?: boolean }) =>
    api.post<EmaTBridgeRehearsal>("/api/ema-t/bridge-rehearsal", null, { params }),

  getTradingViewWatchlist: () =>
    api.get<EmaTReadiness["tradingview_watchlist"]>("/api/ema-t/tradingview-watchlist"),

  previewTradingViewSync: () =>
    api.get<EmaTTradingViewSyncPreview>("/api/ema-t/tradingview-sync/preview"),

  syncTradingViewWatchlist: (data: { start_date?: string; end_date?: string; reset?: boolean; backfill?: boolean }) =>
    api.post<EmaTTradingViewSyncResult>("/api/ema-t/tradingview-sync", data),

  runLive: (accountId: number) =>
    api.post<EmaTRunResult>(`/api/ema-t/accounts/${accountId}/run-live`),

  runManagedLive: () =>
    api.post<EmaTRunResult & { accounts?: EmaTRunResult[]; n_accounts?: number }>("/api/ema-t/accounts/managed/run-live"),

  backtest: (data: EmaTParams) =>
    api.post<EmaTBacktestResult>("/api/ema-t/backtest", data),

  optimize: (data: EmaTParams) =>
    api.post<EmaTOptimizeResult>("/api/ema-t/optimize", data),

  optimizationReport: (data: EmaTParams) =>
    api.post<EmaTOptimizationReport>("/api/ema-t/optimization-report", data),
};

export default api;
