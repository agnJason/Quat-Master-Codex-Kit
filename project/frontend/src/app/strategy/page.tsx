"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { strategyApi } from "@/lib/api";

export default function StrategyPage() {
  const [factor, setFactor] = useState("momentum");
  const [candidateDate, setCandidateDate] = useState<string | null>(null);
  const wasRefreshingRef = useRef(false);
  const wasPreviewingRef = useRef(false);
  const wasBetaRefreshingRef = useRef(false);
  const queryClient = useQueryClient();

  const { data: ranking, isLoading } = useQuery({
    queryKey: ["factor-ranking", factor],
    queryFn: () => strategyApi.getFactorRanking(factor, 50).then((r) => r.data),
  });

  const { data: backtest } = useQuery({
    queryKey: ["backtest-summary"],
    queryFn: () => strategyApi.getBacktestSummary().then((r) => r.data),
  });

  const { data: chinext } = useQuery({
    queryKey: ["chinext-beater-summary", candidateDate ?? "latest"],
    queryFn: () => strategyApi.getChinextBeater(candidateDate).then((r) => r.data),
  });

  const { data: refreshStatus } = useQuery({
    queryKey: ["chinext-beater-refresh-status"],
    queryFn: () => strategyApi.getChinextBeaterRefreshStatus().then((r) => r.data),
    refetchInterval: 5000,
  });

  const { data: intradayPreview } = useQuery({
    queryKey: ["chinext-intraday-preview"],
    queryFn: () => strategyApi.getChinextIntradayPreview().then((r) => r.data),
    refetchInterval: 5000,
  });

  const { data: betaValue } = useQuery({
    queryKey: ["beta-value"],
    queryFn: () => strategyApi.getBetaValue().then((r) => r.data),
    refetchInterval: 15000,
  });

  const { data: betaStatus } = useQuery({
    queryKey: ["beta-value-status"],
    queryFn: () => strategyApi.getBetaValueStatus().then((r) => r.data),
    refetchInterval: 5000,
  });

  const refreshMutation = useMutation({
    mutationFn: () => strategyApi.refreshChinextBeater().then((r) => r.data),
    onSuccess: () => {
      setCandidateDate(null);
      queryClient.invalidateQueries({ queryKey: ["chinext-beater-refresh-status"] });
      queryClient.invalidateQueries({ queryKey: ["chinext-beater-summary"] });
    },
  });

  const previewMutation = useMutation({
    mutationFn: () => strategyApi.refreshChinextIntradayPreview().then((r) => r.data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["chinext-intraday-preview"] });
    },
  });

  const betaRefreshMutation = useMutation({
    mutationFn: () => strategyApi.refreshBetaValue().then((r) => r.data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["beta-value-status"] });
      queryClient.invalidateQueries({ queryKey: ["beta-value"] });
    },
  });

  const currentRefresh = refreshStatus ?? chinext?.refresh_status;
  const currentPreview = intradayPreview ?? chinext?.intraday_preview;
  const previewStatus = currentPreview?.status;
  const currentBetaStatus = betaStatus ?? betaValue?.status;
  const currentRefreshRunning = Boolean(currentRefresh?.running);
  const previewStatusRunning = Boolean(previewStatus?.running);
  const betaStatusRunning = Boolean(currentBetaStatus?.running);
  const refreshRunning = Boolean(currentRefreshRunning || refreshMutation.isPending);
  const previewRunning = Boolean(previewStatusRunning || previewMutation.isPending);
  const betaRunning = Boolean(betaStatusRunning || betaRefreshMutation.isPending);
  const candidateDates = chinext?.candidate_dates ?? [];
  const selectedCandidateDate = candidateDate ?? chinext?.selected_candidate_date ?? "";
  const strictBetaCount = betaValue?.recommendations?.filter((item) => item.mode === "strict").length ?? 0;
  const betaPrimaryValidation = betaValue?.validation?.primary_filter;
  const betaTacticalValidation = betaValue?.validation?.tactical_plan;

  const formatRatioPct = (value?: number | null) =>
    value == null ? "N/A" : `${value > 0 ? "+" : ""}${(value * 100).toFixed(2)}%`;

  const formatPointPct = (value?: number | null) =>
    value == null ? "N/A" : `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;

  useEffect(() => {
    if (wasRefreshingRef.current && !currentRefreshRunning) {
      queryClient.invalidateQueries({ queryKey: ["chinext-beater-summary"] });
    }
    wasRefreshingRef.current = currentRefreshRunning;
  }, [currentRefreshRunning, queryClient]);

  useEffect(() => {
    if (wasPreviewingRef.current && !previewStatusRunning) {
      queryClient.invalidateQueries({ queryKey: ["chinext-intraday-preview"] });
      queryClient.invalidateQueries({ queryKey: ["chinext-beater-summary"] });
    }
    wasPreviewingRef.current = previewStatusRunning;
  }, [previewStatusRunning, queryClient]);

  useEffect(() => {
    if (wasBetaRefreshingRef.current && !betaStatusRunning) {
      queryClient.invalidateQueries({ queryKey: ["beta-value"] });
    }
    wasBetaRefreshingRef.current = betaStatusRunning;
  }, [betaStatusRunning, queryClient]);

  return (
    <div className="p-6 space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-white">Strategy</h1>
        <p className="text-gray-400 text-sm mt-1">Factor ranking and backtest results</p>
      </header>

      {/* Beta Value After-close Plan */}
      <section className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold">Beta Value 收盘布局</h2>
              <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] uppercase tracking-wide text-emerald-300">
                After Close
              </span>
              {strictBetaCount === 0 && (
                <span className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300">
                  No strong signal
                </span>
              )}
            </div>
            <p className="mt-1 text-sm text-gray-400">
              Agent Beta support discipline + high-win breakout filter, no auto order placement
            </p>
          </div>
          <div className="flex flex-col gap-2 lg:items-end">
            <button
              type="button"
              onClick={() => betaRefreshMutation.mutate()}
              disabled={betaRunning}
              className={`inline-flex items-center justify-center rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
                betaRunning
                  ? "cursor-not-allowed border-gray-700 bg-gray-800 text-gray-500"
                  : "border-emerald-500/40 bg-emerald-500/10 text-emerald-200 hover:bg-emerald-500/20"
              }`}
            >
              {betaRunning ? "Refreshing..." : "Run Beta Value"}
            </button>
            <div className="text-xs text-gray-500 lg:text-right">
              <p>Trade date: {betaValue?.trade_date ?? "N/A"}</p>
              <p>Generated: {betaValue?.generated_at ? betaValue.generated_at.replace("T", " ") : "N/A"}</p>
            </div>
          </div>
        </div>

        {currentBetaStatus && (
          <div className="mt-5 rounded-lg border border-gray-800 bg-gray-950/70 px-4 py-3">
            <div className="flex flex-col gap-1 md:flex-row md:items-center md:justify-between">
              <p className="text-sm text-gray-300">
                Refresh status: <span className="font-mono text-white">{currentBetaStatus.status}</span>
                {currentBetaStatus.trigger ? <span className="text-gray-500"> via {currentBetaStatus.trigger}</span> : null}
              </p>
              <p className="text-xs text-gray-500">
                {currentBetaStatus.running
                  ? `Started ${currentBetaStatus.started_at ?? ""}`
                  : `Finished ${currentBetaStatus.finished_at ?? currentBetaStatus.recommendation_generated_at ?? "N/A"}`}
              </p>
            </div>
            {currentBetaStatus.message && <p className="mt-1 text-xs text-gray-500">{currentBetaStatus.message}</p>}
          </div>
        )}

        <div className="mt-5 grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <p className="text-xs text-gray-500">Market</p>
            <p className="mt-1 text-base font-semibold text-white">{betaValue?.market?.level ?? "N/A"}</p>
            <p className="text-xs text-gray-500">Score {betaValue?.market?.score ?? "N/A"}</p>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <p className="text-xs text-gray-500">Breadth</p>
            <p className="mt-1 text-base font-semibold text-white">{formatRatioPct(betaValue?.market?.advance_ratio)}</p>
            <p className="text-xs text-gray-500">Avg {formatPointPct(betaValue?.market?.avg_chg)}</p>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <p className="text-xs text-gray-500">Primary Win</p>
            <p className="mt-1 text-base font-semibold text-white">{formatPointPct(betaPrimaryValidation?.win_rate)}</p>
            <p className="text-xs text-gray-500">{betaPrimaryValidation?.trade_count ?? 0} signals / {betaPrimaryValidation?.hold_days ?? 20}D</p>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <p className="text-xs text-gray-500">Primary Avg</p>
            <p className="mt-1 text-base font-semibold text-red-400">{formatPointPct(betaPrimaryValidation?.avg_return)}</p>
            <p className="text-xs text-gray-500">Median {formatPointPct(betaPrimaryValidation?.median_return)}</p>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <p className="text-xs text-gray-500">Tactical Win</p>
            <p className="mt-1 text-base font-semibold text-white">{formatPointPct(betaTacticalValidation?.win_rate)}</p>
            <p className="text-xs text-gray-500">{betaTacticalValidation?.trade_count ?? 0} planned trades</p>
          </div>
        </div>

        {betaValue?.market?.message && (
          <div className="mt-4 rounded-lg border border-amber-500/20 bg-amber-500/5 px-4 py-3 text-sm text-amber-100">
            {betaValue.market.message}
          </div>
        )}

        <div className="mt-5 grid gap-4 xl:grid-cols-[0.8fr_1.2fr]">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="mb-3 text-sm font-semibold text-white">Sectors</h3>
            <div className="space-y-2">
              {(betaValue?.sectors ?? []).slice(0, 6).map((sector) => (
                <div key={sector.sector} className="flex items-center justify-between gap-3 border-b border-gray-800/60 pb-2 last:border-b-0 last:pb-0">
                  <div>
                    <p className="text-sm text-white">{sector.sector}</p>
                    <p className="text-xs text-gray-500">{sector.view} · {sector.candidate_count} candidate</p>
                  </div>
                  <div className="text-right">
                    <p className="text-sm font-semibold text-red-400">{sector.score.toFixed(1)}</p>
                    <p className="text-xs text-gray-500">5D {formatPointPct(sector.ret5)}</p>
                  </div>
                </div>
              ))}
              {(betaValue?.sectors ?? []).length === 0 && (
                <p className="py-6 text-center text-sm text-gray-500">No sector data yet</p>
              )}
            </div>
          </div>

          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <div className="mb-3 flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold text-white">Recommendations</h3>
              <p className="text-xs text-gray-500">
                Strict {strictBetaCount} / Total {betaValue?.recommendations?.length ?? 0}
              </p>
            </div>
            <div className="space-y-3">
              {(betaValue?.recommendations ?? []).map((item) => (
                <div key={`${item.code}-${item.setup}`} className="rounded-lg border border-gray-800 bg-gray-900/70 p-4">
                  <div className="flex flex-col gap-2 md:flex-row md:items-start md:justify-between">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <Link href={`/stocks/${item.code}`} className="font-mono text-sm text-blue-400 hover:text-blue-300">
                          {item.code}
                        </Link>
                        <span className="text-sm font-semibold text-white">{item.name}</span>
                        <span className={`rounded border px-1.5 py-0.5 text-[11px] ${
                          item.mode === "strict"
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                            : "border-amber-500/30 bg-amber-500/10 text-amber-300"
                        }`}>
                          {item.mode}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-gray-500">{item.sector} · {item.setup} · score {item.score.toFixed(1)}</p>
                    </div>
                    <div className="grid grid-cols-4 gap-3 text-right text-xs md:min-w-[360px]">
                      <div>
                        <p className="text-gray-500">Close</p>
                        <p className="font-semibold text-white">{item.close.toFixed(2)}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">Buy</p>
                        <p className="font-semibold text-emerald-300">{item.buy_low.toFixed(2)}-{item.buy_high.toFixed(2)}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">Stop</p>
                        <p className="font-semibold text-green-400">{item.stop_price.toFixed(2)}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">Target</p>
                        <p className="font-semibold text-red-400">{item.target_price.toFixed(2)}</p>
                      </div>
                    </div>
                  </div>

                  <div className="mt-3 grid gap-2 text-xs text-gray-500 md:grid-cols-5">
                    <p>20D <span className="text-red-300">{formatPointPct(item.ret20)}</span></p>
                    <p>60D <span className="text-red-300">{formatPointPct(item.ret60)}</span></p>
                    <p>Slope <span className="text-gray-300">{formatPointPct(item.ma20_slope5)}</span></p>
                    <p>Day Str <span className="text-gray-300">{formatPointPct(item.day_close_strength)}</span></p>
                    <p>R/R <span className="text-gray-300">{item.risk_reward ?? "N/A"}</span></p>
                  </div>

                  <div className="mt-3 grid gap-3 lg:grid-cols-[1fr_0.9fr]">
                    <div>
                      <p className="text-xs font-medium text-gray-300">Reasons</p>
                      <ul className="mt-1 space-y-1">
                        {item.reasons.slice(0, 4).map((reason) => (
                          <li key={reason} className="text-xs leading-relaxed text-gray-500">{reason}</li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <p className="text-xs font-medium text-gray-300">Plan</p>
                      <p className="mt-1 text-xs leading-relaxed text-gray-500">{item.position_size} · {item.sell_plan}</p>
                      {item.miss_reasons.length > 0 && (
                        <p className="mt-1 text-xs text-amber-300">Watch miss: {item.miss_reasons.join(", ")}</p>
                      )}
                    </div>
                  </div>
                </div>
              ))}
              {(betaValue?.recommendations ?? []).length === 0 && (
                <p className="py-8 text-center text-sm text-gray-500">
                  No Beta Value recommendations yet. Run Beta Value after daily data refresh.
                </p>
              )}
            </div>
          </div>
        </div>

        <div className="mt-4 grid gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="mb-2 text-sm font-semibold text-white">Entry Rules</h3>
            <ul className="space-y-1.5">
              {(betaValue?.rules?.entry ?? []).map((rule) => (
                <li key={rule} className="text-xs leading-relaxed text-gray-500">{rule}</li>
              ))}
            </ul>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="mb-2 text-sm font-semibold text-white">Execution</h3>
            <ul className="space-y-1.5">
              {(betaValue?.rules?.execution ?? []).map((rule) => (
                <li key={rule} className="text-xs leading-relaxed text-gray-500">{rule}</li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      {/* ChiNext Beater Strategy */}
      <section className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between mb-5">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-semibold">ChiNext Beater</h2>
              <span className="text-[11px] uppercase tracking-wide text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded px-2 py-0.5">
                Scheduled Research
              </span>
            </div>
            <p className="text-sm text-gray-400 mt-1">
              Close signal, next-open execution, T+1 sell constraint
            </p>
          </div>
          <div className="flex flex-col gap-2 lg:items-end">
            <div className="flex flex-wrap gap-2 lg:justify-end">
              <button
                type="button"
                onClick={() => previewMutation.mutate()}
                disabled={previewRunning}
                className={`inline-flex items-center justify-center rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
                  previewRunning
                    ? "border-gray-700 bg-gray-800 text-gray-500 cursor-not-allowed"
                    : "border-cyan-500/40 bg-cyan-500/10 text-cyan-200 hover:bg-cyan-500/20"
                }`}
              >
                {previewRunning ? "Previewing..." : "Run Preview"}
              </button>
              <button
                type="button"
                onClick={() => refreshMutation.mutate()}
                disabled={refreshRunning}
                className={`inline-flex items-center justify-center rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
                  refreshRunning
                    ? "border-gray-700 bg-gray-800 text-gray-500 cursor-not-allowed"
                    : "border-blue-500/40 bg-blue-500/10 text-blue-200 hover:bg-blue-500/20"
                }`}
              >
                {refreshRunning ? "Refreshing..." : "Run Now"}
              </button>
            </div>
            <div className="text-xs text-gray-500 lg:text-right">
              <p>Generated: {chinext?.generated_at ? chinext.generated_at.replace("T", " ") : "N/A"}</p>
              <p>Benchmark: {chinext?.benchmark?.name ?? "ChiNext"} {chinext?.benchmark?.total_return ?? ""}</p>
            </div>
          </div>
        </div>

        {currentRefresh && (
          <div className="mb-5 rounded-lg border border-gray-800 bg-gray-950/70 px-4 py-3">
            <div className="flex flex-col gap-1 md:flex-row md:items-center md:justify-between">
              <p className="text-sm text-gray-300">
                Refresh status: <span className="font-mono text-white">{currentRefresh.status}</span>
                {currentRefresh.trigger ? <span className="text-gray-500"> via {currentRefresh.trigger}</span> : null}
              </p>
              <p className="text-xs text-gray-500">
                {currentRefresh.running
                  ? `Started ${currentRefresh.started_at ?? ""}`
                  : `Finished ${currentRefresh.finished_at ?? currentRefresh.report_generated_at ?? "N/A"}`}
              </p>
            </div>
            {currentRefresh.message && (
              <p className="mt-1 text-xs text-gray-500">{currentRefresh.message}</p>
            )}
            {currentRefresh.stderr_tail && currentRefresh.status !== "success" && (
              <pre className="mt-2 max-h-24 overflow-auto whitespace-pre-wrap rounded bg-red-950/30 p-2 text-xs text-red-200">
                {currentRefresh.stderr_tail}
              </pre>
            )}
          </div>
        )}

        {currentPreview && (
          <div className="mb-5 rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-4">
            <div className="flex flex-col gap-2 lg:flex-row lg:items-start lg:justify-between">
              <div>
                <h3 className="text-sm font-semibold text-white">14:30 Intraday Preview</h3>
                <p className="mt-1 text-xs text-gray-500">
                  {currentPreview.description ?? "Realtime preview before the final daily-bar confirmation."}
                </p>
              </div>
              <div className="text-xs text-gray-500 lg:text-right">
                <p>
                  Status: <span className="font-mono text-cyan-200">{previewStatus?.status ?? "idle"}</span>
                  {previewStatus?.trigger ? <span> via {previewStatus.trigger}</span> : null}
                </p>
                <p>
                  Updated: {previewStatus?.finished_at ?? previewStatus?.preview_generated_at ?? "N/A"}
                </p>
              </div>
            </div>

            <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-5">
              <div>
                <p className="text-xs text-gray-500">Universe</p>
                <p className="text-sm font-semibold text-white">{previewStatus?.universe_count ?? 0}</p>
              </div>
              <div>
                <p className="text-xs text-gray-500">Quotes</p>
                <p className="text-sm font-semibold text-white">{previewStatus?.quote_count ?? 0}</p>
              </div>
              <div>
                <p className="text-xs text-gray-500">Candidates</p>
                <p className="text-sm font-semibold text-white">{previewStatus?.candidate_count ?? currentPreview.candidates.length}</p>
              </div>
              <div>
                <p className="text-xs text-gray-500">Market</p>
                <p className={previewStatus?.market_ok ? "text-sm font-semibold text-emerald-300" : "text-sm font-semibold text-amber-300"}>
                  {previewStatus?.market_ok == null ? "N/A" : previewStatus.market_ok ? "Open" : "Guarded"}
                </p>
              </div>
              <div>
                <p className="text-xs text-gray-500">Breadth</p>
                <p className="text-sm font-semibold text-white">{formatRatioPct(previewStatus?.advance_ratio)}</p>
              </div>
            </div>

            {previewStatus?.message && (
              <p className="mt-3 text-xs text-gray-500">{previewStatus.message}</p>
            )}
            {previewStatus?.stderr_tail && previewStatus.status === "error" && (
              <pre className="mt-2 max-h-24 overflow-auto whitespace-pre-wrap rounded bg-red-950/30 p-2 text-xs text-red-200">
                {previewStatus.stderr_tail}
              </pre>
            )}

            <div className="mt-4 overflow-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-gray-800 text-gray-500">
                    <th className="py-2 pr-2 text-left font-medium">Code</th>
                    <th className="py-2 pr-2 text-left font-medium">Name</th>
                    <th className="py-2 pr-2 text-right font-medium">Price</th>
                    <th className="py-2 pr-2 text-right font-medium">Chg</th>
                    <th className="py-2 pr-2 text-right font-medium">20D</th>
                    <th className="py-2 pr-2 text-right font-medium">Strength</th>
                    <th className="py-2 text-right font-medium">Score</th>
                  </tr>
                </thead>
                <tbody>
                  {currentPreview.candidates.map((item) => (
                    <tr key={item.code} className="border-b border-gray-800/50">
                      <td className="py-2 pr-2 font-mono">
                        <Link href={`/stocks/${item.code}`} className="text-blue-400 hover:text-blue-300">
                          {item.code}
                        </Link>
                      </td>
                      <td className="py-2 pr-2 text-white">{item.name}</td>
                      <td className="py-2 pr-2 text-right text-white">{item.price?.toFixed(2)}</td>
                      <td className="py-2 pr-2 text-right text-red-400">{formatPointPct(item.pct_chg)}</td>
                      <td className="py-2 pr-2 text-right text-red-400">{formatRatioPct(item.ret20)}</td>
                      <td className="py-2 pr-2 text-right text-gray-300">{formatRatioPct(item.close_strength)}</td>
                      <td className="py-2 text-right text-gray-300">{item.score}</td>
                    </tr>
                  ))}
                  {currentPreview.candidates.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-6 text-center text-gray-500">
                        No intraday preview candidates yet
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {chinext?.automation_note && (
          <div className="mb-5 rounded-lg border border-blue-500/30 bg-blue-500/10 px-4 py-3 text-sm text-blue-100">
            {chinext.automation_note}
          </div>
        )}

        <div className="grid gap-4 xl:grid-cols-2">
          {chinext?.variants?.map((variant) => (
            <div
              key={variant.config}
              className="rounded-lg border border-gray-800 bg-gray-950/60 p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-white">{variant.display_name}</p>
                  <p className="text-xs text-gray-500 font-mono mt-0.5">{variant.config}</p>
                </div>
                <span
                  className={`text-[11px] rounded px-2 py-1 border ${
                    variant.role === "selected"
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                      : "border-purple-500/30 bg-purple-500/10 text-purple-300"
                  }`}
                >
                  {variant.role === "selected" ? "Selected" : "Alternative"}
                </span>
              </div>

              <p className="text-sm text-gray-400 mt-3">{variant.description}</p>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4">
                <div>
                  <p className="text-xs text-gray-500">Total</p>
                  <p className="text-base font-semibold text-red-400">{variant.metrics.total_return}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-500">Max DD</p>
                  <p className="text-base font-semibold text-emerald-400">{variant.metrics.max_drawdown}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-500">Win</p>
                  <p className="text-base font-semibold text-white">{variant.metrics.win_rate}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-500">Sharpe</p>
                  <p className="text-base font-semibold text-white">{variant.metrics.sharpe?.toFixed(2)}</p>
                </div>
              </div>

              <div className="grid gap-4 mt-4 md:grid-cols-2">
                <div>
                  <p className="text-xs font-medium text-gray-300 mb-2">Selection</p>
                  <ul className="space-y-1.5">
                    {variant.entry_rules.slice(0, 4).map((rule) => (
                      <li key={rule} className="text-xs text-gray-500 leading-relaxed">{rule}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <p className="text-xs font-medium text-gray-300 mb-2">Sell Rules</p>
                  <ul className="space-y-1.5">
                    {variant.exit_rules.slice(0, 4).map((rule) => (
                      <li key={rule} className="text-xs text-gray-500 leading-relaxed">{rule}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          ))}
        </div>

        <div className="grid gap-4 mt-5 xl:grid-cols-[1.1fr_0.9fr]">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="text-sm font-semibold text-white mb-3">Daily Operation</h3>
            <div className="space-y-3">
              {chinext?.daily_timeline?.map((item) => (
                <div key={`${item.time}-${item.label}`} className="grid grid-cols-[92px_1fr] gap-3">
                  <div className="text-xs font-mono text-blue-300">{item.time}</div>
                  <div>
                    <p className="text-sm text-white">{item.label}</p>
                    <p className="text-xs text-gray-500 mt-0.5">{item.action}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between mb-3">
              <div>
                <h3 className="text-sm font-semibold text-white">Latest Candidates</h3>
                {chinext?.latest_candidates?.[0]?.candidate_mode === "watchlist" && (
                  <p className="mt-0.5 text-xs text-amber-300">No strict signal; showing near-miss watchlist</p>
                )}
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-gray-500">Date</span>
                <select
                  value={selectedCandidateDate}
                  onChange={(event) => setCandidateDate(event.target.value || null)}
                  disabled={candidateDates.length === 0}
                  className="h-8 rounded border border-gray-700 bg-gray-950 px-2 text-xs text-gray-200 outline-none hover:border-gray-600 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {candidateDates.length > 0 ? (
                    candidateDates.map((date) => (
                      <option key={date} value={date}>
                        {date}
                      </option>
                    ))
                  ) : (
                    <option value={selectedCandidateDate}>{selectedCandidateDate || "No date"}</option>
                  )}
                </select>
              </div>
            </div>
            <div className="overflow-auto max-h-64">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-gray-950">
                  <tr className="border-b border-gray-800 text-gray-500">
                    <th className="text-left py-2 pr-2 font-medium">Code</th>
                    <th className="text-left py-2 pr-2 font-medium">Name</th>
                    <th className="text-left py-2 pr-2 font-medium">Mode</th>
                    <th className="text-right py-2 pr-2 font-medium">20D</th>
                    <th className="text-left py-2 pr-2 font-medium">Miss</th>
                    <th className="text-right py-2 font-medium">Score</th>
                  </tr>
                </thead>
                <tbody>
                  {chinext?.latest_candidates?.map((item) => (
                    <tr key={item.code} className="border-b border-gray-800/50">
                      <td className="py-2 pr-2 font-mono">
                        <Link href={`/stocks/${item.code}`} className="text-blue-400 hover:text-blue-300">
                          {item.code}
                        </Link>
                      </td>
                      <td className="py-2 pr-2 text-white">{item.name}</td>
                      <td className="py-2 pr-2">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[11px] ${
                            item.candidate_mode === "watchlist"
                              ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                              : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          }`}
                        >
                          {item.candidate_mode ?? "strict"}
                        </span>
                      </td>
                      <td className="py-2 pr-2 text-right text-red-400">{item.ret20}</td>
                      <td className="py-2 pr-2 text-gray-500">{item.miss_reasons || "-"}</td>
                      <td className="py-2 text-right text-gray-300">{item.score}</td>
                    </tr>
                  ))}
                  {chinext?.latest_candidates?.length === 0 && (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-gray-500">
                        No candidate on {selectedCandidateDate || "the selected trading date"}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div className="mt-4 grid gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="text-sm font-semibold text-white mb-2">Manual Commands</h3>
            <div className="space-y-1">
              {chinext?.manual_commands?.map((cmd) => (
                <p key={cmd} className="text-xs font-mono text-gray-400 break-all">{cmd}</p>
              ))}
            </div>
          </div>
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-4">
            <h3 className="text-sm font-semibold text-white mb-2">Scheduler Link</h3>
            <div className="space-y-1.5">
              {chinext?.scheduler_jobs_related?.map((job) => (
                <p key={`${job.time}-${job.job}`} className="text-xs text-gray-500">
                  <span className="font-mono text-gray-300">{job.time}</span>{" "}
                  <span className="text-gray-300">{job.job}</span>: {job.note}
                </p>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Backtest Summary Card */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <h2 className="text-lg font-semibold mb-3">Backtest Summary</h2>
        {backtest ? (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div>
              <p className="text-xs text-gray-400">Strategy</p>
              <p className="text-sm text-white font-medium">{backtest.strategy}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Period</p>
              <p className="text-sm text-white font-medium">{backtest.period}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Status</p>
              <p className="text-sm text-yellow-400 font-medium">{backtest.status}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Total Return</p>
              <p className="text-sm text-white font-medium">{backtest.total_return ?? "N/A"}</p>
            </div>
          </div>
        ) : (
          <p className="text-gray-500 text-sm">Loading...</p>
        )}
      </div>

      {/* Factor Ranking */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold">Factor Ranking (Top 50)</h2>
          <div className="flex gap-2">
            {["momentum", "turnover", "volatility"].map((f) => (
              <button
                key={f}
                onClick={() => setFactor(f)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                  factor === f
                    ? "bg-blue-600 text-white"
                    : "bg-gray-800 text-gray-400 hover:text-white"
                }`}
              >
                {f.charAt(0).toUpperCase() + f.slice(1)}
              </button>
            ))}
          </div>
        </div>

        {isLoading ? (
          <p className="text-gray-500 text-sm">Computing factors...</p>
        ) : (
          <div className="overflow-auto max-h-[500px]">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-gray-900">
                <tr className="border-b border-gray-800 text-gray-400">
                  <th className="text-left py-2 px-3 font-medium w-12">#</th>
                  <th className="text-left py-2 px-3 font-medium">Code</th>
                  <th className="text-left py-2 px-3 font-medium">Name</th>
                  <th className="text-right py-2 px-3 font-medium">
                    {factor === "momentum" ? "Return %" : factor === "turnover" ? "Avg Turnover" : "Volatility"}
                  </th>
                </tr>
              </thead>
              <tbody>
                {ranking?.map((item, idx) => (
                  <tr key={item.code} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                    <td className="py-2 px-3 text-gray-500">{idx + 1}</td>
                    <td className="py-2 px-3">
                      <Link href={`/stocks/${item.code}`} className="text-blue-400 font-mono hover:text-blue-300">
                        {item.code}
                      </Link>
                    </td>
                    <td className="py-2 px-3 text-white">{item.name}</td>
                    <td className={`py-2 px-3 text-right font-mono ${
                      factor === "momentum"
                        ? item.value > 0 ? "text-red-400" : "text-green-400"
                        : "text-gray-300"
                    }`}>
                      {factor === "momentum" ? `${item.value > 0 ? "+" : ""}${item.value}%` : item.value}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
