"use client";

import { useQuery } from "@tanstack/react-query";
import { marketApi } from "@/lib/api";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from "recharts";

export function NorthFlowChart() {
  const { data, isLoading } = useQuery({
    queryKey: ["north-flow"],
    queryFn: () => marketApi.getNorthFlow(60).then((r) => r.data),
  });

  if (isLoading) {
    return <div className="h-64 flex items-center justify-center text-gray-500">Loading...</div>;
  }

  const chartData = data?.slice().reverse().map((item) => ({
    date: item.trade_date,
    total: item.total_net ? +(item.total_net / 1e8).toFixed(2) : 0,
  })) || [];

  return (
    <ResponsiveContainer width="100%" height={280}>
      <BarChart data={chartData}>
        <XAxis
          dataKey="date"
          tick={{ fontSize: 11, fill: "#9ca3af" }}
          tickFormatter={(v) => v.slice(5)}
        />
        <YAxis
          tick={{ fontSize: 11, fill: "#9ca3af" }}
          width={50}
          label={{ value: "Billion", angle: -90, position: "insideLeft", style: { fill: "#6b7280", fontSize: 11 } }}
        />
        <Tooltip
          contentStyle={{ backgroundColor: "#1f2937", border: "1px solid #374151" }}
          labelStyle={{ color: "#9ca3af" }}
          formatter={(value) => [`${value} B`, "Net Flow"]}
        />
        <ReferenceLine y={0} stroke="#4b5563" />
        <Bar
          dataKey="total"
          fill="#10b981"
          radius={[2, 2, 0, 0]}
        />
      </BarChart>
    </ResponsiveContainer>
  );
}
