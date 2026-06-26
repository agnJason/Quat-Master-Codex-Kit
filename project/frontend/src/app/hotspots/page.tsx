"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Hotspot, HotspotDetail, marketApi } from "@/lib/api";

function formatNumber(value?: number, digits = 0) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return value.toFixed(digits);
}

function formatPct(value?: number) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function heatClass(value?: number) {
  if (typeof value !== "number") return "text-gray-400";
  if (value >= 70) return "text-red-300";
  if (value >= 45) return "text-yellow-300";
  return "text-gray-300";
}

function stageClass(stage?: string) {
  if (stage === "爆发") return "border-red-700/60 bg-red-950/40 text-red-300";
  if (stage === "延续" || stage === "趋势") return "border-yellow-700/60 bg-yellow-950/40 text-yellow-300";
  if (stage === "退潮") return "border-green-700/60 bg-green-950/40 text-green-300";
  return "border-gray-700 bg-gray-800 text-gray-300";
}

function leadersText(item: Hotspot) {
  const leaders = item.leaders || [];
  return leaders.length ? leaders.slice(0, 3).join(" / ") : "-";
}

function routeItems(detail?: HotspotDetail) {
  return detail?.route?.length ? detail.route : detail?.timeline || [];
}

export default function HotspotsPage() {
  const [selectedTopic, setSelectedTopic] = useState<string>("");

  const {
    data,
    isLoading,
    isFetching,
    error,
    refetch,
  } = useQuery({
    queryKey: ["market-hotspots"],
    queryFn: () => marketApi.getHotspots({ top: 12, include_details: true }).then((r) => r.data),
  });

  const hotspots = data?.hotspots || [];

  useEffect(() => {
    if (!selectedTopic && hotspots.length > 0) {
      setSelectedTopic(hotspots[0].topic);
    }
  }, [hotspots, selectedTopic]);

  const cachedDetail = useMemo(() => {
    if (!selectedTopic) return undefined;
    return data?.details?.[selectedTopic];
  }, [data?.details, selectedTopic]);

  const detailQuery = useQuery({
    queryKey: ["market-hotspot-detail", selectedTopic],
    queryFn: () => marketApi.getHotspotDetail(selectedTopic).then((r) => r.data),
    enabled: Boolean(selectedTopic) && !cachedDetail,
  });

  const detail = detailQuery.data || cachedDetail;

  return (
    <div className="p-6 space-y-6">
      <header className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Hotspot Themes</h1>
          <p className="text-gray-400 text-sm mt-1">
            本地热点题材 · 热度 / 趋势 / 持续性 / 发酵路线
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className="rounded-lg border border-gray-800 bg-gray-900 px-3 py-2 text-sm text-gray-400">
            {data?.cached_at ? `Updated ${data.cached_at}` : "Waiting for data"}
          </div>
          <button
            onClick={() => refetch()}
            disabled={isFetching}
            className="inline-flex items-center gap-2 rounded-lg border border-orange-800/60 bg-orange-950/40 px-3 py-2 text-sm font-medium text-orange-200 hover:bg-orange-900/50 disabled:opacity-40"
          >
            <svg className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M4 4v6h6M20 20v-6h-6M5 19A9 9 0 0119 5M19 5h-5m5 0v5" />
            </svg>
            {isFetching ? "Refreshing" : "Refresh"}
          </button>
        </div>
      </header>

      <section className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-4">
          <p className="text-xs text-gray-500">Provider</p>
          <p className="text-sm text-white font-semibold mt-1">{data?.provider_used || data?.provider || "-"}</p>
        </div>
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-4">
          <p className="text-xs text-gray-500">Hotspots</p>
          <p className="text-2xl text-white font-bold mt-1">{data?.hotspot_count ?? 0}</p>
        </div>
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-4">
          <p className="text-xs text-gray-500">Selected</p>
          <p className="text-sm text-white font-semibold mt-1">{selectedTopic || "-"}</p>
        </div>
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-4">
          <p className="text-xs text-gray-500">Data Mode</p>
          <p className="text-sm text-white font-semibold mt-1">Local SQLite</p>
        </div>
      </section>

      {error ? (
        <div className="rounded-xl border border-red-900/60 bg-red-950/30 p-4 text-sm text-red-300">
          热点数据加载失败
        </div>
      ) : null}

      {data?.source_errors?.length ? (
        <div className="rounded-xl border border-yellow-900/60 bg-yellow-950/30 p-4 text-xs text-yellow-300">
          {data.source_errors.slice(0, 3).join(" / ")}
        </div>
      ) : null}

      <section className="grid grid-cols-1 xl:grid-cols-[1.1fr_0.9fr] gap-6">
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-white">Theme Ranking</h2>
            <span className="text-xs text-gray-500">Inspired by daily_stock_analysis AlphaSift hotspots</span>
          </div>

          {isLoading ? (
            <p className="text-gray-500 text-sm">Loading hotspots...</p>
          ) : hotspots.length === 0 ? (
            <p className="text-gray-500 text-sm">No hotspot data available.</p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {hotspots.map((item, index) => {
                const selected = selectedTopic === item.topic;
                return (
                  <button
                    key={item.topic}
                    type="button"
                    onClick={() => setSelectedTopic(item.topic)}
                    className={`min-h-[132px] rounded-xl border p-4 text-left transition ${
                      selected
                        ? "border-orange-500/70 bg-orange-950/30 shadow-[0_0_0_1px_rgba(249,115,22,0.18)]"
                        : "border-gray-800 bg-gray-950/40 hover:border-gray-700 hover:bg-gray-900"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 items-start gap-3">
                        <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-full text-xs font-bold ${
                          index < 3 ? "bg-orange-500 text-white" : "bg-gray-800 text-gray-300"
                        }`}>
                          {item.rank || index + 1}
                        </span>
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-white">{item.name || item.topic}</p>
                          <span className={`mt-2 inline-flex rounded-md border px-2 py-0.5 text-xs ${stageClass(item.stage || item.state)}`}>
                            {item.stage || item.state || "观察"}
                          </span>
                        </div>
                      </div>
                      <p className={`text-2xl font-black ${heatClass(item.heat_score)}`}>
                        {formatNumber(item.heat_score)}
                      </p>
                    </div>

                    <div className="mt-4 grid grid-cols-3 gap-2 text-xs">
                      <div>
                        <p className="text-gray-500">涨跌幅</p>
                        <p className={item.change_pct && item.change_pct > 0 ? "text-red-300" : "text-green-300"}>
                          {formatPct(item.change_pct)}
                        </p>
                      </div>
                      <div>
                        <p className="text-gray-500">趋势</p>
                        <p className="text-gray-200">{formatNumber(item.trend_score)}</p>
                      </div>
                      <div>
                        <p className="text-gray-500">持续</p>
                        <p className="text-gray-200">{formatNumber(item.persistence_score)}</p>
                      </div>
                    </div>
                    <p className="mt-3 truncate text-xs text-gray-500">
                      {item.observations || 0} active · {item.sample_stock_count || 0} stocks · {leadersText(item)}
                    </p>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <aside className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <div className="mb-4">
            <h2 className="text-lg font-semibold text-white">{detail?.name || selectedTopic || "Theme Detail"}</h2>
            <p className="mt-1 text-sm leading-6 text-gray-400">
              {detailQuery.isFetching ? "Loading route and constituent stocks..." : detail?.summary || "Select a hotspot theme."}
            </p>
            {detail?.quality_status ? (
              <span className="mt-3 inline-flex rounded-full border border-gray-700 bg-gray-800 px-3 py-1 text-xs text-gray-300">
                {detail.quality_status}
              </span>
            ) : null}
          </div>

          {detail?.source_errors?.length ? (
            <div className="mb-4 rounded-lg border border-yellow-900/60 bg-yellow-950/30 px-3 py-2 text-xs text-yellow-300">
              {detail.source_errors.slice(0, 3).join(" / ")}
            </div>
          ) : null}

          {detail ? (
            <div className="space-y-5">
              <div>
                <p className="mb-3 text-xs font-semibold text-gray-500">Fermentation Route</p>
                <div className="space-y-3">
                  {routeItems(detail).map((item, idx) => (
                    <div key={`${item.title}-${idx}`} className="rounded-lg border border-gray-800 bg-gray-950/50 p-3">
                      <div className="flex items-center justify-between gap-3">
                        <p className="text-sm font-semibold text-white">{item.title}</p>
                        <span className="text-xs text-gray-500">{item.date || item.published_at || "-"}</span>
                      </div>
                      <p className="mt-2 text-xs leading-5 text-gray-400">{item.description}</p>
                      {item.source ? <p className="mt-2 text-[11px] text-gray-600">Source: {item.source}</p> : null}
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <p className="mb-3 text-xs font-semibold text-gray-500">Constituent Stocks</p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {detail.stocks.slice(0, 12).map((stock) => (
                    <Link
                      key={`${stock.code}-${stock.name}`}
                      href={`/stocks/${stock.code}`}
                      className="rounded-lg border border-gray-800 bg-gray-950/50 p-3 transition hover:border-blue-700/70 hover:bg-blue-950/20"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-white">{stock.name || stock.code}</p>
                          <p className="mt-1 text-xs text-gray-500">{stock.code}</p>
                        </div>
                        <span className="rounded-full bg-blue-950/50 px-2 py-1 text-[11px] text-blue-300">
                          {stock.role || "概念股"}
                        </span>
                      </div>
                      <div className="mt-3 flex items-center justify-between text-xs">
                        <span className={stock.change_pct && stock.change_pct > 0 ? "text-red-300" : "text-green-300"}>
                          {formatPct(stock.change_pct)}
                        </span>
                        <span className="text-gray-500">Score {formatNumber(stock.hot_stock_score)}</span>
                      </div>
                    </Link>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <p className="text-gray-500 text-sm">No detail loaded.</p>
          )}
        </aside>
      </section>
    </div>
  );
}
