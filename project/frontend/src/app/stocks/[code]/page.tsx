"use client";

import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { dataApi, marketApi } from "@/lib/api";
import { KlineChart } from "@/components/KlineChart";

export default function StockDetailPage() {
  const params = useParams();
  const code = params.code as string;

  const { data: detail, isLoading } = useQuery({
    queryKey: ["stock-detail", code],
    queryFn: () => dataApi.getStockDetail(code).then((r) => r.data),
  });

  const { data: kline } = useQuery({
    queryKey: ["kline", code],
    queryFn: () => marketApi.getKline(code, { limit: 120 }).then((r) => r.data),
  });

  if (isLoading) {
    return <div className="p-6 text-gray-500">Loading...</div>;
  }

  if (!detail || !detail.info) {
    return <div className="p-6 text-gray-500">Stock not found</div>;
  }

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <header className="flex items-center gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">
            {detail.info.name}
            <span className="text-gray-400 text-lg ml-3 font-mono">{code}</span>
          </h1>
          <div className="flex gap-3 mt-1 text-sm text-gray-400">
            <span>Market: {detail.info.market}</span>
            {detail.info.industry && <span>Industry: {detail.info.industry}</span>}
            {detail.info.is_st && <span className="text-yellow-400">ST</span>}
          </div>
        </div>
      </header>

      {/* Stats Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        {detail.latest_price && (
          <>
            <StatCard label="Close" value={detail.latest_price.close?.toFixed(2)} />
            <StatCard
              label="Change"
              value={`${detail.latest_price.pct_chg?.toFixed(2)}%`}
              color={detail.latest_price.pct_chg > 0 ? "text-red-400" : "text-green-400"}
            />
          </>
        )}
        {detail.performance.return_5d !== undefined && (
          <StatCard
            label="5D Return"
            value={`${detail.performance.return_5d}%`}
            color={detail.performance.return_5d > 0 ? "text-red-400" : "text-green-400"}
          />
        )}
        {detail.performance.return_20d !== undefined && (
          <StatCard
            label="20D Return"
            value={`${detail.performance.return_20d}%`}
            color={detail.performance.return_20d > 0 ? "text-red-400" : "text-green-400"}
          />
        )}
        {detail.valuation?.pe_ttm && (
          <StatCard label="PE(TTM)" value={detail.valuation.pe_ttm.toFixed(1)} />
        )}
        {detail.valuation?.pb && (
          <StatCard label="PB" value={detail.valuation.pb.toFixed(2)} />
        )}
      </div>

      {/* K-line Chart */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <h2 className="text-lg font-semibold mb-4">K-Line (120 Days)</h2>
        {kline && kline.length > 0 ? (
          <KlineChart data={kline} height={450} />
        ) : (
          <div className="h-[450px] flex items-center justify-center text-gray-500">
            No data available
          </div>
        )}
      </div>
    </div>
  );
}

function StatCard({ label, value, color = "text-white" }: { label: string; value: string | undefined; color?: string }) {
  return (
    <div className="bg-gray-900 rounded-lg p-3 border border-gray-800">
      <p className="text-xs text-gray-400">{label}</p>
      <p className={`text-lg font-bold ${color} mt-0.5`}>{value ?? "--"}</p>
    </div>
  );
}
