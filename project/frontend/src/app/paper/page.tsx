"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import api from "@/lib/api";
import { RefreshButton } from "@/components/RefreshButton";

interface Account {
  id: number;
  name: string;
  initial_cash: number;
  cash: number;
  strategy: string;
  strategy_params: string;
  auto_run: number;
  start_date: string;
  status: string;
  stop_loss_pct: number;
  take_profit_pct: number;
  max_positions: number;
  position_ratio: number;
  buy_time: string;
  sell_time: string;
  nav: number;
  market_value: number;
  total_pnl: number;
  total_pnl_pct: number;
  n_positions: number;
}

const STRATEGY_LABELS: Record<string, string> = {
  auction_gap: "竞价放量",
  afternoon_smart: "尾盘精选",
  trend_pullback: "趋势回踩",
  north_flow: "情绪择时",
  monthly_swing: "月度突破",
  ema_t: "EMA20 做T",
};

const RISK_COLORS: Record<string, string> = {
  auction_gap: "text-red-400",
  afternoon_smart: "text-orange-400",
  trend_pullback: "text-green-400",
  north_flow: "text-blue-400",
  monthly_swing: "text-yellow-400",
  ema_t: "text-purple-400",
};

export default function PaperTradingPage() {
  const queryClient = useQueryClient();
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    name: "", initial_cash: "100000", strategy: "auction_gap",
    start_date: "", stop_loss_pct: "-8", take_profit_pct: "25",
    max_positions: "5", position_ratio: "0.5", buy_time: "09:30", sell_time: "14:50",
  });

  const { data: accounts, isLoading } = useQuery({
    queryKey: ["paper-accounts"],
    queryFn: () => api.get<Account[]>("/api/paper/accounts").then((r) => r.data),
  });

  const createMutation = useMutation({
    mutationFn: (data: Record<string, unknown>) => api.post("/api/paper/accounts", data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["paper-accounts"] });
      setShowCreate(false);
    },
  });

  const refreshMutation = useMutation({
    mutationFn: () => api.post("/api/paper/refresh-all"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["paper-accounts"] }),
  });

  const totalNav = accounts?.reduce((s, a) => s + a.nav, 0) || 0;
  const totalPnl = accounts?.reduce((s, a) => s + a.total_pnl, 0) || 0;
  const totalInitial = accounts?.reduce((s, a) => s + a.initial_cash, 0) || 1;

  return (
    <div className="p-6 space-y-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Paper Trading</h1>
          <p className="text-gray-400 text-sm mt-1">模拟盘 | Multi-strategy simulation</p>
        </div>
        <div className="flex gap-2">
          <RefreshButton />
          <button
            onClick={() => refreshMutation.mutate()}
            disabled={refreshMutation.isPending}
            className="px-3 py-1.5 text-xs bg-gray-800 border border-gray-700 text-gray-300 rounded-lg hover:bg-gray-700 disabled:opacity-50"
          >
            Recalculate NAV
          </button>
          <button
            onClick={() => setShowCreate(true)}
            className="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium rounded-lg"
          >
            + New Account
          </button>
        </div>
      </header>

      {/* Summary */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <SummaryCard label="Accounts" value={String(accounts?.length || 0)} />
        <SummaryCard label="Total NAV" value={`¥${totalNav.toLocaleString(undefined, {maximumFractionDigits: 0})}`} />
        <SummaryCard label="Total P&L" value={`${totalPnl >= 0 ? "+" : ""}¥${totalPnl.toFixed(0)}`} color={totalPnl >= 0 ? "text-red-400" : "text-green-400"} />
        <SummaryCard label="Total Return" value={`${((totalNav / totalInitial - 1) * 100).toFixed(2)}%`} color={totalPnl >= 0 ? "text-red-400" : "text-green-400"} />
      </div>

      {/* Create Form */}
      {showCreate && (
        <div className="bg-gray-900 rounded-xl p-6 border border-blue-800/50 space-y-4">
          <h3 className="font-semibold text-white">Create New Account</h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Field label="Name" value={form.name} onChange={(v) => setForm({...form, name: v})} placeholder="Account name" />
            <Field label="Initial Cash" value={form.initial_cash} onChange={(v) => setForm({...form, initial_cash: v})} type="number" />
            <div>
              <label className="text-xs text-gray-400 block mb-1">Strategy</label>
              <select value={form.strategy} onChange={(e) => setForm({...form, strategy: e.target.value})}
                className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-1.5 text-sm text-white">
                <option value="auction_gap">竞价放量 (High Risk, T+1)</option>
                <option value="afternoon_smart">尾盘精选 (Med-High, T+1~2)</option>
                <option value="trend_pullback">趋势回踩 (Low Risk, 5d)</option>
                <option value="north_flow">情绪择时 (Low, Risk Overlay)</option>
                <option value="monthly_swing">月度突破 (Med-High, 5-20d)</option>
              </select>
            </div>
            <Field label="Start Date" value={form.start_date} onChange={(v) => setForm({...form, start_date: v})} type="date" />
            <Field label="Stop Loss %" value={form.stop_loss_pct} onChange={(v) => setForm({...form, stop_loss_pct: v})} type="number" />
            <Field label="Take Profit %" value={form.take_profit_pct} onChange={(v) => setForm({...form, take_profit_pct: v})} type="number" />
            <Field label="Max Positions" value={form.max_positions} onChange={(v) => setForm({...form, max_positions: v})} type="number" />
            <Field label="Position Ratio" value={form.position_ratio} onChange={(v) => setForm({...form, position_ratio: v})} type="number" />
            <Field label="Buy Time" value={form.buy_time} onChange={(v) => setForm({...form, buy_time: v})} placeholder="09:30" />
            <Field label="Sell Time" value={form.sell_time} onChange={(v) => setForm({...form, sell_time: v})} placeholder="14:50" />
          </div>
          <div className="flex gap-2">
            <button onClick={() => createMutation.mutate({
              name: form.name, initial_cash: parseFloat(form.initial_cash), strategy: form.strategy,
              start_date: form.start_date || undefined, stop_loss_pct: parseFloat(form.stop_loss_pct),
              take_profit_pct: parseFloat(form.take_profit_pct), max_positions: parseInt(form.max_positions),
              position_ratio: parseFloat(form.position_ratio), buy_time: form.buy_time, sell_time: form.sell_time,
              strategy_params: {},
            })} disabled={!form.name} className="px-4 py-2 bg-blue-600 text-white text-sm rounded-lg disabled:opacity-40">Create</button>
            <button onClick={() => setShowCreate(false)} className="px-4 py-2 bg-gray-800 text-gray-300 text-sm rounded-lg">Cancel</button>
          </div>
        </div>
      )}

      {/* Accounts */}
      {isLoading ? <p className="text-gray-500">Loading...</p> : (
        <div className="space-y-4">
          {accounts?.map((acc) => <AccountRow key={acc.id} account={acc} />)}
          {(!accounts || accounts.length === 0) && (
            <div className="bg-gray-900 rounded-xl p-8 border border-gray-800 text-center text-gray-400">
              No accounts. Create one to start.
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function AccountRow({ account }: { account: Account }) {
  const queryClient = useQueryClient();
  const [runResult, setRunResult] = useState<string | null>(null);
  const runMutation = useMutation({
    mutationFn: () => api.post(`/api/paper/accounts/${account.id}/run-strategy`),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["paper-accounts"] });
      const d = res.data as { n_buys?: number; n_sells?: number; sentiment?: string; note?: string; error?: string };
      if (d.error) {
        setRunResult(d.error);
      } else if (d.n_buys === 0 && d.n_sells === 0) {
        setRunResult(d.note || d.sentiment ? `No trades (${d.note || d.sentiment})` : "No signals");
      } else {
        setRunResult(`Done: +${d.n_buys} buys, -${d.n_sells} sells`);
      }
      setTimeout(() => setRunResult(null), 5000);
    },
  });

  return (
    <div className="bg-gray-900 rounded-xl p-5 border border-gray-800 hover:border-gray-700 transition-colors">
      <div className="flex items-start justify-between">
        <div className="flex items-center gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="font-semibold text-white">{account.name}</h3>
              <span className={`text-xs px-1.5 py-0.5 rounded ${RISK_COLORS[account.strategy] || "text-gray-400"} bg-gray-800`}>
                {STRATEGY_LABELS[account.strategy] || account.strategy}
              </span>
              {account.auto_run ? <span className="text-xs px-1.5 py-0.5 rounded bg-green-900/40 text-green-400">Auto</span> : null}
            </div>
            <p className="text-xs text-gray-500 mt-0.5">
              Start: {account.start_date} | SL: {account.stop_loss_pct}% | TP: {account.take_profit_pct}% | Pos: {account.n_positions}/{account.max_positions} | Ratio: {(account.position_ratio * 100).toFixed(0)}%
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <button onClick={() => runMutation.mutate()} disabled={runMutation.isPending}
            className="px-3 py-1 text-xs bg-purple-900/40 text-purple-300 rounded hover:bg-purple-900/60 disabled:opacity-50">
            {runMutation.isPending ? "..." : "Run"}
          </button>
          <Link href={`/paper/${account.id}`}
            className="px-3 py-1 text-xs bg-blue-900/40 text-blue-300 rounded hover:bg-blue-900/60">
            Detail
          </Link>
        </div>
      </div>

      {/* Run result message */}
      {runResult && (
        <p className="text-xs mt-2 px-2 py-1 rounded bg-gray-800 text-yellow-400">{runResult}</p>
      )}

      {/* Stats Row */}
      <div className="grid grid-cols-5 gap-4 mt-3 pt-3 border-t border-gray-800/50">
        <div><p className="text-xs text-gray-500">NAV</p><p className="text-sm font-semibold text-white">¥{account.nav.toLocaleString(undefined, {maximumFractionDigits: 0})}</p></div>
        <div><p className="text-xs text-gray-500">Cash</p><p className="text-sm text-gray-300">¥{Math.round(account.cash).toLocaleString()}</p></div>
        <div><p className="text-xs text-gray-500">Market Val</p><p className="text-sm text-gray-300">¥{Math.round(account.market_value).toLocaleString()}</p></div>
        <div><p className="text-xs text-gray-500">P&L</p><p className={`text-sm font-semibold ${account.total_pnl >= 0 ? "text-red-400" : "text-green-400"}`}>{account.total_pnl >= 0 ? "+" : ""}{account.total_pnl.toFixed(0)}</p></div>
        <div><p className="text-xs text-gray-500">Return</p><p className={`text-sm font-semibold ${account.total_pnl_pct >= 0 ? "text-red-400" : "text-green-400"}`}>{account.total_pnl_pct >= 0 ? "+" : ""}{account.total_pnl_pct.toFixed(2)}%</p></div>
      </div>
    </div>
  );
}

function SummaryCard({ label, value, color = "text-white" }: { label: string; value: string; color?: string }) {
  return (
    <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
      <p className="text-xs text-gray-400">{label}</p>
      <p className={`text-xl font-bold ${color} mt-1`}>{value}</p>
    </div>
  );
}

function Field({ label, value, onChange, type = "text", placeholder = "" }: {
  label: string; value: string; onChange: (v: string) => void; type?: string; placeholder?: string;
}) {
  return (
    <div>
      <label className="text-xs text-gray-400 block mb-1">{label}</label>
      <input type={type} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder}
        className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-1.5 text-sm text-white" />
    </div>
  );
}
