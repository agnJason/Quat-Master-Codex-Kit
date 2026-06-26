"use client";

interface Props {
  title: string;
  value: string;
  color?: string;
  subtitle?: string;
}

export function MarketOverviewCard({ title, value, color = "text-white", subtitle }: Props) {
  return (
    <div className="bg-gray-900 rounded-xl p-5 border border-gray-800 hover:border-gray-700 transition-colors">
      <p className="text-sm text-gray-400 mb-1">{title}</p>
      <p className={`text-2xl font-bold ${color}`}>{value}</p>
      {subtitle && <p className="text-xs text-gray-500 mt-1">{subtitle}</p>}
    </div>
  );
}
