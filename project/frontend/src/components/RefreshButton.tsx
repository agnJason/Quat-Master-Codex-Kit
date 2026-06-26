"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import api from "@/lib/api";

export function RefreshButton() {
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      // Invalidate all queries to refetch
      await queryClient.invalidateQueries();
    } finally {
      setTimeout(() => setRefreshing(false), 1000);
    }
  };

  return (
    <button
      onClick={handleRefresh}
      disabled={refreshing}
      className="flex items-center gap-1.5 px-3 py-1.5 text-xs bg-gray-800 border border-gray-700 text-gray-300 rounded-lg hover:bg-gray-700 hover:text-white disabled:opacity-50 transition-colors"
      title="Refresh data"
    >
      <svg
        className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`}
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
      </svg>
      {refreshing ? "Refreshing..." : "Refresh"}
    </button>
  );
}
