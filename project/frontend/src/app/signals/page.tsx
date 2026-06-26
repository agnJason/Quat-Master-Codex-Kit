"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import api from "@/lib/api";
import { RefreshButton } from "@/components/RefreshButton";

interface Strategy {
  id: string;
  name: string;
  description: string;
  risk: string;
  holding: string;
  expected_monthly: string;
}

export default function SignalsPage() {
  const queryClient = useQueryClient();
  const [selectedStrategy, setSelectedStrategy] = useState("auction_gap");

  const { data: strategies } = useQuery({
    queryKey: ["strategies-list"],
    queryFn: () => api.get<Strategy[]>("/api/signals/strategies").then((r) => r.data),
  });

  const { data: signals, isLoading } = useQuery({
    queryKey: ["signals", selectedStrategy],
    queryFn: () => api.get(`/api/signals/${selectedStrategy}`).then((r) => r.data),
  });

  const { data: schedulerStatus } = useQuery({
    queryKey: ["scheduler-status"],
    queryFn: () => api.get("/api/signals/scheduler/status").then((r) => r.data),
  });

  const scanMutation = useMutation({
    mutationFn: () => api.post("/api/signals/run-scan"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["signals"] }),
  });

  const toggleMutation = useMutation({
    mutationFn: (enabled: boolean) => api.post(`/api/signals/scheduler/toggle?enabled=${enabled}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["scheduler-status"] }),
  });

  const currentStrat = strategies?.find((s) => s.id === selectedStrategy);
  const isAutoRunning = schedulerStatus?.running && schedulerStatus?.jobs?.some(
    (j: { id: string; next_run: string }) => j.id === "auction_scan" && j.next_run
  );

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Strategy Signals</h1>
          <p className="text-gray-400 text-sm mt-1">Multi-strategy signal scanner</p>
        </div>
        <div className="flex items-center gap-2">
          <RefreshButton />
          <button
            onClick={() => scanMutation.mutate()}
            disabled={scanMutation.isPending}
            className="px-3 py-1.5 text-xs bg-purple-900/50 border border-purple-800/50 text-purple-300 rounded-lg hover:bg-purple-900/70 disabled:opacity-50"
          >
            {scanMutation.isPending ? "Scanning..." : "Manual Scan"}
          </button>
        </div>
      </header>

      {/* Scheduler Status & Toggle */}
      <div className="flex items-center gap-4 bg-gray-900 rounded-lg px-4 py-3 border border-gray-800">
        <span className="text-xs text-gray-400">Auto-run (9:25 daily):</span>
        <button
          onClick={() => toggleMutation.mutate(!isAutoRunning)}
          className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors ${
            isAutoRunning ? "bg-green-600" : "bg-gray-600"
          }`}
        >
          <span className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform ${
            isAutoRunning ? "translate-x-4.5" : "translate-x-0.5"
          }`} />
        </button>
        <span className={`text-xs ${isAutoRunning ? "text-green-400" : "text-gray-500"}`}>
          {isAutoRunning ? "Enabled" : "Disabled"}
        </span>
        {schedulerStatus?.jobs?.[0]?.next_run && (
          <span className="text-xs text-gray-500 ml-auto">
            Next: {schedulerStatus.jobs[0].next_run.slice(0, 19)}
          </span>
        )}
      </div>

      {/* Strategy Selector */}
      <div className="flex items-center gap-3">
        <select
          value={selectedStrategy}
          onChange={(e) => setSelectedStrategy(e.target.value)}
          className="bg-gray-800 border border-gray-700 rounded-lg px-4 py-2.5 text-sm text-white focus:outline-none focus:border-blue-500"
        >
          {strategies?.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} - {s.description}
            </option>
          ))}
        </select>
      </div>

      {/* Strategy Info Card */}
      {currentStrat && (
        <div className="bg-gradient-to-r from-blue-900/20 to-purple-900/20 rounded-xl p-4 border border-blue-800/30">
          <div className="grid grid-cols-2 md:grid-cols-5 gap-4 text-sm">
            <div>
              <p className="text-xs text-gray-400">Strategy</p>
              <p className="text-white font-medium">{currentStrat.name}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Risk</p>
              <p className={`font-medium ${
                currentStrat.risk === "low" ? "text-green-400" :
                currentStrat.risk === "medium" ? "text-yellow-400" : "text-red-400"
              }`}>{currentStrat.risk}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Holding Period</p>
              <p className="text-white">{currentStrat.holding}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Expected Monthly</p>
              <p className="text-yellow-400 font-medium">{currentStrat.expected_monthly}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Signals Today</p>
              <p className="text-white font-bold">{signals?.count || 0}</p>
            </div>
          </div>
        </div>
      )}

      {/* Exit Rules for afternoon_smart */}
      {selectedStrategy === "afternoon_smart" && (
        <div className="bg-yellow-900/10 rounded-xl p-4 border border-yellow-800/30 text-sm">
          <h3 className="font-semibold text-yellow-300 mb-2">Exit Rules (何时卖出)</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-gray-300">
            <div>
              <p className="text-xs text-yellow-400 mb-1">Sell at Target/Stop:</p>
              <ul className="text-xs space-y-0.5 list-disc list-inside">
                <li>盘中触及 <span className="text-green-400">Target Price</span> → 立即卖出</li>
                <li>盘中触及 <span className="text-orange-400">Stop Price</span> → 止损卖出</li>
              </ul>
            </div>
            <div>
              <p className="text-xs text-yellow-400 mb-1">Dynamic Exit (尾盘判断):</p>
              <ul className="text-xs space-y-0.5 list-disc list-inside">
                <li>T+1 开盘跳空 &gt; 2% → 开盘直接卖</li>
                <li>T+1 收盘弱 (close_str&lt;0.4 或 跌&gt;3%) → 尾盘卖</li>
                <li>T+1 收盘仍强 → 继续持有到 T+2</li>
                <li>T+2 无论如何 → 尾盘卖出 (最长持有2天)</li>
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* Signals Table */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <h2 className="text-lg font-semibold mb-4">
          Signals
          <span className="text-sm text-gray-400 ml-2">{signals?.trade_date}</span>
        </h2>

        {isLoading ? (
          <p className="text-gray-500">Loading...</p>
        ) : signals?.signals && signals.signals.length > 0 ? (
          <div className="overflow-auto max-h-[500px]">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-gray-900">
                <tr className="border-b border-gray-800 text-gray-400">
                  <th className="text-left py-2.5 px-3 font-medium">#</th>
                  <th className="text-left py-2.5 px-3 font-medium">Code</th>
                  <th className="text-left py-2.5 px-3 font-medium">Name</th>
                  <th className="text-right py-2.5 px-3 font-medium">Close</th>
                  {selectedStrategy === "auction_gap" && (
                    <>
                      <th className="text-right py-2.5 px-3 font-medium">Gap%</th>
                      <th className="text-right py-2.5 px-3 font-medium">Vol Ratio</th>
                    </>
                  )}
                  {selectedStrategy === "trend_pullback" && (
                    <>
                      <th className="text-right py-2.5 px-3 font-medium">MA10</th>
                      <th className="text-right py-2.5 px-3 font-medium">Vol Ratio</th>
                    </>
                  )}
                  {selectedStrategy === "monthly_swing" && (
                    <>
                      <th className="text-right py-2.5 px-3 font-medium">Breakout%</th>
                      <th className="text-right py-2.5 px-3 font-medium">Vol Ratio</th>
                    </>
                  )}
                  {selectedStrategy === "north_flow" && (
                    <>
                      <th className="text-right py-2.5 px-3 font-medium">Chg%</th>
                      <th className="text-right py-2.5 px-3 font-medium">MktCap(B)</th>
                    </>
                  )}
                  {selectedStrategy === "afternoon_smart" && (
                    <>
                      <th className="text-right py-2.5 px-3 font-medium">Gap%</th>
                      <th className="text-right py-2.5 px-3 font-medium">Target</th>
                      <th className="text-right py-2.5 px-3 font-medium">Stop</th>
                    </>
                  )}
                  <th className="text-right py-2.5 px-3 font-medium">Score</th>
                </tr>
              </thead>
              <tbody>
                {signals.signals.map((s: Record<string, number | string>, idx: number) => (
                  <tr key={s.code as string} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                    <td className="py-2 px-3 text-gray-500">{idx + 1}</td>
                    <td className="py-2 px-3">
                      <Link href={`/stocks/${s.code}`} className="text-blue-400 font-mono hover:text-blue-300">
                        {s.code as string}
                      </Link>
                    </td>
                    <td className="py-2 px-3 text-white">{s.name as string}</td>
                    <td className="py-2 px-3 text-right text-gray-300">{(s.close as number)?.toFixed(2)}</td>
                    {selectedStrategy === "auction_gap" && (
                      <>
                        <td className="py-2 px-3 text-right text-red-400">+{(s.gap_pct as number)?.toFixed(1)}%</td>
                        <td className="py-2 px-3 text-right text-yellow-400">{(s.vol_ratio as number)?.toFixed(1)}x</td>
                      </>
                    )}
                    {selectedStrategy === "trend_pullback" && (
                      <>
                        <td className="py-2 px-3 text-right text-gray-300">{(s.ma10 as number)?.toFixed(2)}</td>
                        <td className="py-2 px-3 text-right text-yellow-400">{(s.vol_ratio as number)?.toFixed(2)}</td>
                      </>
                    )}
                    {selectedStrategy === "monthly_swing" && (
                      <>
                        <td className="py-2 px-3 text-right text-red-400">+{(s.breakout_pct as number)?.toFixed(1)}%</td>
                        <td className="py-2 px-3 text-right text-yellow-400">{(s.vol_ratio as number)?.toFixed(1)}x</td>
                      </>
                    )}
                    {selectedStrategy === "north_flow" && (
                      <>
                        <td className={`py-2 px-3 text-right ${(s.pct_chg as number) > 0 ? "text-red-400" : "text-green-400"}`}>
                          {(s.pct_chg as number)?.toFixed(2)}%
                        </td>
                        <td className="py-2 px-3 text-right text-gray-300">{((s.total_mv as number) / 10000)?.toFixed(0)}</td>
                      </>
                    )}
                    {selectedStrategy === "afternoon_smart" && (
                      <>
                        <td className="py-2 px-3 text-right text-red-400">+{(s.gap_pct as number)?.toFixed(1)}%</td>
                        <td className="py-2 px-3 text-right text-green-400">{(s.target_price as number)?.toFixed(2)} (+{(s.target_pct as number)?.toFixed(1)}%)</td>
                        <td className="py-2 px-3 text-right text-orange-400">{(s.stop_price as number)?.toFixed(2)} (-{(s.stop_pct as number)?.toFixed(1)}%)</td>
                      </>
                    )}
                    <td className="py-2 px-3 text-right">
                      <span className="bg-blue-900/40 text-blue-300 px-2 py-0.5 rounded text-xs">
                        {(s.score as number)?.toFixed(1)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="text-center py-8">
            <p className="text-gray-500">No signals for this strategy/date</p>
          </div>
        )}
      </div>
    </div>
  );
}
