"use client";

import { useQuery } from "@tanstack/react-query";
import { marketApi, strategyApi } from "@/lib/api";
import { NorthFlowChart } from "@/components/NorthFlowChart";
import { IndexChart } from "@/components/IndexChart";

export default function MarketPage() {
  const { data: sectors } = useQuery({
    queryKey: ["sector-performance"],
    queryFn: () => strategyApi.getSectorPerformance().then((r) => r.data),
  });

  return (
    <div className="p-6 space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-white">Market Overview</h1>
        <p className="text-gray-400 text-sm mt-1">Index trends, sector heatmap, capital flow</p>
      </header>

      {/* Index Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
          <h2 className="text-lg font-semibold mb-4">Shanghai Composite (000001)</h2>
          <IndexChart code="000001" />
        </div>
        <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
          <h2 className="text-lg font-semibold mb-4">Northbound Capital</h2>
          <NorthFlowChart />
        </div>
      </div>

      {/* Sector Performance */}
      <div className="bg-gray-900 rounded-xl p-6 border border-gray-800">
        <h2 className="text-lg font-semibold mb-4">Sector Performance</h2>
        {sectors && Array.isArray(sectors) && sectors.length > 0 ? (
          <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-2">
            {sectors.slice(0, 30).map((sector: { industry: string; avg_chg: number; stock_count: number }) => (
              <div
                key={sector.industry}
                className={`p-3 rounded-lg border text-center ${
                  sector.avg_chg > 0
                    ? "bg-red-950/30 border-red-900/50"
                    : "bg-green-950/30 border-green-900/50"
                }`}
              >
                <p className="text-xs text-gray-300 truncate">{sector.industry}</p>
                <p className={`text-sm font-bold mt-1 ${
                  sector.avg_chg > 0 ? "text-red-400" : "text-green-400"
                }`}>
                  {sector.avg_chg > 0 ? "+" : ""}{sector.avg_chg}%
                </p>
                <p className="text-xs text-gray-500">{sector.stock_count} stocks</p>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-gray-500 text-sm">No sector data available (industry info not populated)</p>
        )}
      </div>
    </div>
  );
}
