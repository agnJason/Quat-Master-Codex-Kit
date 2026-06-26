"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import Link from "next/link";
import api from "@/lib/api";
import {
  LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, Legend, CartesianGrid,
} from "recharts";

export default function AccountDetailPage() {
  const params = useParams();
  const accountId = params.id as string;
  const queryClient = useQueryClient();
  const [buyCode, setBuyCode] = useState("");
  const [buyPrice, setBuyPrice] = useState("");
  const [buyShares, setBuyShares] = useState("");
  const [sellCode, setSellCode] = useState("");
  const [sellPrice, setSellPrice] = useState("");

  const { data: account, isLoading } = useQuery({
    queryKey: ["paper-account", accountId],
    queryFn: () => api.get(`/api/paper/accounts/${accountId}`).then((r) => r.data),
  });

  const { data: trades } = useQuery({
    queryKey: ["paper-trades", accountId],
    queryFn: () => api.get(`/api/paper/accounts/${accountId}/trades`).then((r) => r.data),
  });

  const { data: snapshots } = useQuery({
    queryKey: ["paper-snapshots", accountId],
    queryFn: () => api.get(`/api/paper/accounts/${accountId}/snapshots?limit=200`).then((r) => r.data),
  });

  const { data: shIndex } = useQuery({
    queryKey: ["index-sh"],
    queryFn: () => api.get("/api/market/index/000001?limit=200").then((r) => r.data),
  });

  const { data: cyIndex } = useQuery({
    queryKey: ["index-cy"],
    queryFn: () => api.get("/api/market/index/399006?limit=200").then((r) => r.data),
  });

  const buyMutation = useMutation({
    mutationFn: (data: { code: string; price: number; shares: number }) =>
      api.post(`/api/paper/accounts/${accountId}/buy`, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["paper-account", accountId] });
      queryClient.invalidateQueries({ queryKey: ["paper-trades", accountId] });
      setBuyCode(""); setBuyPrice(""); setBuyShares("");
    },
  });

  const sellMutation = useMutation({
    mutationFn: (data: { code: string; price: number; shares: number }) =>
      api.post(`/api/paper/accounts/${accountId}/sell`, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["paper-account", accountId] });
      queryClient.invalidateQueries({ queryKey: ["paper-trades", accountId] });
      setSellCode(""); setSellPrice("");
    },
  });

  const backfillMutation = useMutation({
    mutationFn: () => api.post(`/api/paper/accounts/${accountId}/backfill`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["paper-account", accountId] });
      queryClient.invalidateQueries({ queryKey: ["paper-trades", accountId] });
    },
  });

  const runMutation = useMutation({
    mutationFn: () => api.post(`/api/paper/accounts/${accountId}/run-strategy`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["paper-account", accountId] });
      queryClient.invalidateQueries({ queryKey: ["paper-trades", accountId] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: () => api.delete(`/api/paper/accounts/${accountId}`),
    onSuccess: () => { window.location.href = "/paper"; },
  });

  if (isLoading) return <div className="p-6 text-gray-500">Loading...</div>;
  if (!account) return <div className="p-6 text-gray-500">Account not found</div>;

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <header className="flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Link href="/paper" className="text-gray-400 hover:text-white text-sm">&larr; Back</Link>
            <h1 className="text-2xl font-bold text-white">{account.name}</h1>
          </div>
          <p className="text-gray-400 text-sm mt-1">
            Strategy: {account.strategy} | Start: {account.start_date}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => backfillMutation.mutate()}
            disabled={backfillMutation.isPending}
            className="px-4 py-2 bg-gray-700 hover:bg-gray-600 text-white text-sm rounded-lg disabled:opacity-50"
          >
            {backfillMutation.isPending ? "Backfilling..." : "Backfill History"}
          </button>
          <button
            onClick={() => runMutation.mutate()}
            disabled={runMutation.isPending}
            className="px-4 py-2 bg-purple-600 hover:bg-purple-500 text-white text-sm rounded-lg disabled:opacity-50"
          >
            {runMutation.isPending ? "Running..." : "Run Strategy Now"}
          </button>
          <button
            onClick={() => { if (confirm("Delete this account? This cannot be undone.")) deleteMutation.mutate(); }}
            className="px-4 py-2 bg-red-900/50 hover:bg-red-900/70 text-red-300 text-sm rounded-lg"
          >
            Delete
          </button>
        </div>
      </header>
      {backfillMutation.isPending && (
        <p className="text-yellow-400 text-sm bg-yellow-900/20 px-4 py-2 rounded-lg">
          Running strategy from start_date to today... This may take a minute.
        </p>
      )}

      {/* Stats */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
        <StatCard label="NAV" value={`¥${account.nav.toLocaleString()}`} />
        <StatCard label="Cash" value={`¥${Math.round(account.cash).toLocaleString()}`} />
        <StatCard label="Market Value" value={`¥${Math.round(account.market_value).toLocaleString()}`} />
        <StatCard
          label="Total P&L"
          value={`${account.total_pnl >= 0 ? "+" : ""}¥${account.total_pnl.toFixed(0)}`}
          color={account.total_pnl >= 0 ? "text-red-400" : "text-green-400"}
        />
        <StatCard
          label="Return"
          value={`${account.total_pnl_pct >= 0 ? "+" : ""}${account.total_pnl_pct.toFixed(2)}%`}
          color={account.total_pnl_pct >= 0 ? "text-red-400" : "text-green-400"}
        />
      </div>

      {/* Performance Chart */}
      <div className="bg-gray-900 rounded-xl p-5 border border-gray-800">
        <h3 className="font-semibold text-white mb-3">Performance vs Benchmarks</h3>
        <PerformanceChart snapshots={snapshots} shIndex={shIndex} cyIndex={cyIndex} initialCash={account.initial_cash} />
      </div>

      {/* Manual Trade Panel */}
      <div className="bg-gray-900 rounded-xl p-5 border border-gray-800">
        <h3 className="font-semibold text-white mb-3">Manual Trade</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {/* Buy */}
          <div className="space-y-2">
            <p className="text-xs text-red-400 font-medium">BUY</p>
            <div className="flex gap-2">
              <input type="text" value={buyCode} onChange={(e) => setBuyCode(e.target.value)} placeholder="Code" className="bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-sm text-white w-24" />
              <input type="number" value={buyPrice} onChange={(e) => setBuyPrice(e.target.value)} placeholder="Price" className="bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-sm text-white w-24" />
              <input type="number" value={buyShares} onChange={(e) => setBuyShares(e.target.value)} placeholder="Shares" className="bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-sm text-white w-24" />
              <button
                onClick={() => buyMutation.mutate({ code: buyCode, price: parseFloat(buyPrice), shares: parseInt(buyShares) })}
                disabled={!buyCode || !buyPrice || !buyShares}
                className="px-3 py-1.5 bg-red-900/50 text-red-300 text-xs rounded hover:bg-red-900/70 disabled:opacity-40"
              >
                Buy
              </button>
            </div>
          </div>
          {/* Sell */}
          <div className="space-y-2">
            <p className="text-xs text-green-400 font-medium">SELL (shares=0 for all)</p>
            <div className="flex gap-2">
              <input type="text" value={sellCode} onChange={(e) => setSellCode(e.target.value)} placeholder="Code" className="bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-sm text-white w-24" />
              <input type="number" value={sellPrice} onChange={(e) => setSellPrice(e.target.value)} placeholder="Price" className="bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-sm text-white w-24" />
              <button
                onClick={() => sellMutation.mutate({ code: sellCode, price: parseFloat(sellPrice), shares: 0 })}
                disabled={!sellCode || !sellPrice}
                className="px-3 py-1.5 bg-green-900/50 text-green-300 text-xs rounded hover:bg-green-900/70 disabled:opacity-40"
              >
                Sell All
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Positions */}
      <div className="bg-gray-900 rounded-xl p-5 border border-gray-800">
        <h3 className="font-semibold text-white mb-3">Positions ({account.positions?.length || 0})</h3>
        {account.positions && account.positions.length > 0 ? (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-gray-800 text-gray-400">
                <th className="text-left py-2 px-2 font-medium">Code</th>
                <th className="text-left py-2 px-2 font-medium">Name</th>
                <th className="text-right py-2 px-2 font-medium">Shares</th>
                <th className="text-right py-2 px-2 font-medium">Cost</th>
                <th className="text-right py-2 px-2 font-medium">Current</th>
                <th className="text-right py-2 px-2 font-medium">Target</th>
                <th className="text-right py-2 px-2 font-medium">Stop</th>
                <th className="text-right py-2 px-2 font-medium">P&L</th>
                <th className="text-right py-2 px-2 font-medium">P&L%</th>
              </tr>
            </thead>
            <tbody>
              {account.positions.map((pos: { code: string; name: string; shares: number; avg_cost: number; current_price: number; pnl: number; pnl_pct: number; target_price?: number; stop_price?: number }) => (
                <tr key={pos.code} className="border-b border-gray-800/50">
                  <td className="py-2 px-2"><Link href={`/stocks/${pos.code}`} className="font-mono text-blue-400 hover:text-blue-300">{pos.code}</Link></td>
                  <td className="py-2 px-2 text-white">{pos.name}</td>
                  <td className="py-2 px-2 text-right text-gray-300">{pos.shares}</td>
                  <td className="py-2 px-2 text-right text-gray-300">{pos.avg_cost.toFixed(2)}</td>
                  <td className="py-2 px-2 text-right text-white">{pos.current_price.toFixed(2)}</td>
                  <td className="py-2 px-2 text-right text-green-400">{pos.target_price ? pos.target_price.toFixed(2) : "-"}</td>
                  <td className="py-2 px-2 text-right text-orange-400">{pos.stop_price ? pos.stop_price.toFixed(2) : "-"}</td>
                  <td className={`py-2 px-2 text-right ${pos.pnl >= 0 ? "text-red-400" : "text-green-400"}`}>
                    {pos.pnl >= 0 ? "+" : ""}{pos.pnl.toFixed(0)}
                  </td>
                  <td className={`py-2 px-2 text-right ${pos.pnl_pct >= 0 ? "text-red-400" : "text-green-400"}`}>
                    {pos.pnl_pct >= 0 ? "+" : ""}{pos.pnl_pct.toFixed(2)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="text-gray-500 text-sm">No positions</p>
        )}
      </div>

      {/* Trade History */}
      <div className="bg-gray-900 rounded-xl p-5 border border-gray-800">
        <h3 className="font-semibold text-white mb-3">Trade History</h3>
        {trades && trades.length > 0 ? (
          <div className="overflow-auto max-h-[400px]">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-gray-900">
                <tr className="border-b border-gray-800 text-gray-400">
                  <th className="text-left py-2 px-2">Date</th>
                  <th className="text-left py-2 px-2">Code</th>
                  <th className="text-left py-2 px-2">Name</th>
                  <th className="text-center py-2 px-2">Dir</th>
                  <th className="text-right py-2 px-2">Price</th>
                  <th className="text-right py-2 px-2">Shares</th>
                  <th className="text-right py-2 px-2">Amount</th>
                  <th className="text-left py-2 px-2">Reason</th>
                </tr>
              </thead>
              <tbody>
                {trades.map((t: { id: number; trade_date: string; code: string; name: string; direction: string; price: number; shares: number; amount: number; reason: string }) => (
                  <tr key={t.id} className="border-b border-gray-800/30">
                    <td className="py-1.5 px-2 text-gray-400">{t.trade_date.slice(5)}</td>
                    <td className="py-1.5 px-2"><Link href={`/stocks/${t.code}`} className="font-mono text-blue-400 hover:text-blue-300">{t.code}</Link></td>
                    <td className="py-1.5 px-2 text-gray-300">{t.name}</td>
                    <td className={`py-1.5 px-2 text-center ${t.direction === "buy" ? "text-red-400" : "text-green-400"}`}>
                      {t.direction === "buy" ? "BUY" : "SELL"}
                    </td>
                    <td className="py-1.5 px-2 text-right text-gray-300">{t.price.toFixed(2)}</td>
                    <td className="py-1.5 px-2 text-right text-gray-300">{t.shares}</td>
                    <td className="py-1.5 px-2 text-right text-white">{Math.round(t.amount).toLocaleString()}</td>
                    <td className="py-1.5 px-2 text-gray-500">{t.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-gray-500 text-sm">No trades yet</p>
        )}
      </div>
    </div>
  );
}

function StatCard({ label, value, color = "text-white" }: { label: string; value: string; color?: string }) {
  return (
    <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
      <p className="text-xs text-gray-400">{label}</p>
      <p className={`text-lg font-bold ${color} mt-1`}>{value}</p>
    </div>
  );
}

function PerformanceChart({ snapshots, shIndex, cyIndex, initialCash }: {
  snapshots: { trade_date: string; nav: number }[] | undefined;
  shIndex: { trade_date: string; close: number }[] | undefined;
  cyIndex: { trade_date: string; close: number }[] | undefined;
  initialCash: number;
}) {
  if (!snapshots || snapshots.length === 0) {
    return <p className="text-gray-500 text-sm h-[200px] flex items-center justify-center">No performance data yet. Run Backfill or wait for daily snapshots.</p>;
  }

  // Sort snapshots ascending
  const sorted = [...snapshots].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
  const startDate = sorted[0].trade_date;

  // Build index lookup (date -> normalized return %)
  const shMap = new Map<string, number>();
  const cyMap = new Map<string, number>();

  if (shIndex) {
    const shSorted = [...shIndex].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
    const shStart = shSorted.find((d) => d.trade_date >= startDate);
    if (shStart) {
      const base = shStart.close;
      shSorted.forEach((d) => {
        if (d.trade_date >= startDate) {
          shMap.set(d.trade_date, ((d.close / base) - 1) * 100);
        }
      });
    }
  }

  if (cyIndex) {
    const cySorted = [...cyIndex].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
    const cyStart = cySorted.find((d) => d.trade_date >= startDate);
    if (cyStart) {
      const base = cyStart.close;
      cySorted.forEach((d) => {
        if (d.trade_date >= startDate) {
          cyMap.set(d.trade_date, ((d.close / base) - 1) * 100);
        }
      });
    }
  }

  // Build chart data
  const chartData = sorted.map((s) => ({
    date: s.trade_date,
    strategy: +((s.nav / initialCash - 1) * 100).toFixed(2),
    sh: shMap.get(s.trade_date) !== undefined ? +(shMap.get(s.trade_date)!.toFixed(2)) : null,
    cy: cyMap.get(s.trade_date) !== undefined ? +(cyMap.get(s.trade_date)!.toFixed(2)) : null,
  }));

  return (
    <ResponsiveContainer width="100%" height={300}>
      <LineChart data={chartData}>
        <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
        <XAxis dataKey="date" tick={{ fontSize: 10, fill: "#9ca3af" }} tickFormatter={(v) => v.slice(5)} />
        <YAxis tick={{ fontSize: 10, fill: "#9ca3af" }} width={50} tickFormatter={(v) => `${v}%`} />
        <Tooltip
          contentStyle={{ backgroundColor: "#1f2937", border: "1px solid #374151", fontSize: 12 }}
          labelStyle={{ color: "#9ca3af" }}
          formatter={(value) => [`${Number(value).toFixed(2)}%`]}
        />
        <Legend wrapperStyle={{ fontSize: 11 }} />
        <Line type="monotone" dataKey="strategy" name="Strategy" stroke="#f59e0b" strokeWidth={2} dot={false} />
        <Line type="monotone" dataKey="sh" name="上证指数" stroke="#6366f1" strokeWidth={1} dot={false} strokeDasharray="4 2" />
        <Line type="monotone" dataKey="cy" name="创业板指" stroke="#ec4899" strokeWidth={1} dot={false} strokeDasharray="4 2" />
      </LineChart>
    </ResponsiveContainer>
  );
}
