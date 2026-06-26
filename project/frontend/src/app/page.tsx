"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { marketApi, signalsApi } from "@/lib/api";
import api from "@/lib/api";
import { MarketOverviewCard } from "@/components/MarketOverviewCard";
import { IndexChart } from "@/components/IndexChart";
import { RefreshButton } from "@/components/RefreshButton";
import Link from "next/link";

export default function Dashboard() {
  const queryClient = useQueryClient();
  const { data: overview } = useQuery({
    queryKey: ["market-overview"],
    queryFn: () => marketApi.getOverview().then((r) => r.data),
  });

  const updateMutation = useMutation({
    mutationFn: () => api.post("/api/market/update-now"),
    onSuccess: () => {
      setTimeout(() => queryClient.invalidateQueries(), 3000);
    },
  });

  const { data: indices } = useQuery({
    queryKey: ["indices"],
    queryFn: () => marketApi.getIndices().then((r) => r.data),
  });

  const { data: signals } = useQuery({
    queryKey: ["auction-signals"],
    queryFn: () => signalsApi.getAuctionGap().then((r) => r.data),
  });

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Dashboard</h1>
          <p className="text-gray-400 text-sm mt-1">
            {overview?.trade_date || "--"} | {overview?.total || 0} stocks
          </p>
        </div>
        <div className="flex items-center gap-4">
          <div className="flex gap-3 text-sm">
            <span className="text-red-400">{overview?.advance || 0} advance</span>
            <span className="text-gray-500">|</span>
            <span className="text-green-400">{overview?.decline || 0} decline</span>
          </div>
          <button
            onClick={() => updateMutation.mutate()}
            disabled={updateMutation.isPending}
            className="flex items-center gap-1.5 px-3 py-1.5 text-xs bg-green-900/50 border border-green-800/50 text-green-300 rounded-lg hover:bg-green-900/70 disabled:opacity-50 transition-colors"
          >
            {updateMutation.isPending ? "Updating..." : "Update Data"}
          </button>
          <RefreshButton />
        </div>
      </header>

      {/* Index Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {indices?.map((idx) => (
          <div
            key={idx.code}
            className="bg-gray-900 rounded-xl p-4 border border-gray-800 hover:border-gray-700 transition-colors"
          >
            <p className="text-xs text-gray-400 truncate">{idx.name}</p>
            <p className="text-lg font-bold text-white mt-1">
              {idx.close.toLocaleString()}
            </p>
            <p
              className={`text-sm font-medium ${
                idx.pct_chg > 0 ? "text-red-400" : idx.pct_chg < 0 ? "text-green-400" : "text-gray-400"
              }`}
            >
              {idx.pct_chg > 0 ? "+" : ""}{idx.pct_chg}%
            </p>
          </div>
        ))}
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
          <h2 className="text-lg font-semibold mb-4">上证指数</h2>
          <IndexChart code="000001" />
        </div>
        <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
          <h2 className="text-lg font-semibold mb-4">创业板指</h2>
          <IndexChart code="399006" />
        </div>
      </div>

      {/* Today's Auction Signals */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-semibold">Auction Gap Signals (竞价放量)</h2>
            <p className="text-xs text-gray-400 mt-0.5">
              {signals?.trade_date} | {signals?.count || 0} signals | Hold T+1
            </p>
          </div>
          <Link
            href="/signals"
            className="text-xs text-blue-400 hover:text-blue-300 px-3 py-1.5 bg-blue-900/30 rounded-lg border border-blue-800/50"
          >
            View All
          </Link>
        </div>

        {signals?.signals && signals.signals.length > 0 ? (
          <div className="overflow-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-gray-800 text-gray-400">
                  <th className="text-left py-2 px-3 font-medium">Code</th>
                  <th className="text-left py-2 px-3 font-medium">Name</th>
                  <th className="text-right py-2 px-3 font-medium">Close</th>
                  <th className="text-right py-2 px-3 font-medium">Gap%</th>
                  <th className="text-right py-2 px-3 font-medium">Vol Ratio</th>
                  <th className="text-right py-2 px-3 font-medium">Score</th>
                </tr>
              </thead>
              <tbody>
                {signals.signals.slice(0, 10).map((s) => (
                  <tr key={s.code} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                    <td className="py-2 px-3">
                      <Link href={`/stocks/${s.code}`} className="text-blue-400 font-mono hover:text-blue-300">
                        {s.code}
                      </Link>
                    </td>
                    <td className="py-2 px-3 text-white">{s.name}</td>
                    <td className="py-2 px-3 text-right text-gray-300">{s.close.toFixed(2)}</td>
                    <td className="py-2 px-3 text-right text-red-400">+{s.gap_pct.toFixed(1)}%</td>
                    <td className="py-2 px-3 text-right text-yellow-400">{s.vol_ratio.toFixed(1)}x</td>
                    <td className="py-2 px-3 text-right font-medium text-white">{s.score.toFixed(1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-gray-500 text-sm">No signals for this date</p>
        )}
      </div>
    </div>
  );
}
