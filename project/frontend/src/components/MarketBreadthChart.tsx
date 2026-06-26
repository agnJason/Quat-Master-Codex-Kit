"use client";

import { useQuery } from "@tanstack/react-query";
import { strategyApi } from "@/lib/api";
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from "recharts";

export function MarketBreadthChart() {
  const { data, isLoading } = useQuery({
    queryKey: ["market-breadth"],
    queryFn: () => strategyApi.getMarketBreadth(60).then((r) => r.data),
  });

  if (isLoading) {
    return <div className="h-64 flex items-center justify-center text-gray-500">Loading...</div>;
  }

  const chartData = data?.slice().reverse().map((item) => ({
    date: item.trade_date,
    advance: item.advance,
    decline: item.decline,
    ratio: item.ad_ratio,
  })) || [];

  return (
    <ResponsiveContainer width="100%" height={280}>
      <AreaChart data={chartData}>
        <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
        <XAxis
          dataKey="date"
          tick={{ fontSize: 11, fill: "#9ca3af" }}
          tickFormatter={(v) => v.slice(5)}
        />
        <YAxis tick={{ fontSize: 11, fill: "#9ca3af" }} width={50} />
        <Tooltip
          contentStyle={{ backgroundColor: "#1f2937", border: "1px solid #374151" }}
          labelStyle={{ color: "#9ca3af" }}
        />
        <Area
          type="monotone"
          dataKey="advance"
          stackId="1"
          stroke="#ef4444"
          fill="#ef444440"
          name="Advance"
        />
        <Area
          type="monotone"
          dataKey="decline"
          stackId="1"
          stroke="#22c55e"
          fill="#22c55e40"
          name="Decline"
        />
      </AreaChart>
    </ResponsiveContainer>
  );
}
