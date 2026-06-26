"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import { marketApi } from "@/lib/api";

export default function StocksPage() {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const pageSize = 50;

  const { data: stocks, isLoading } = useQuery({
    queryKey: ["stocks"],
    queryFn: () => marketApi.getStocks().then((r) => r.data),
  });

  const filtered = stocks?.filter(
    (s) =>
      !s.code.startsWith("000000") &&
      (search === "" ||
        s.code.includes(search) ||
        s.name.includes(search))
  ) || [];

  const paged = filtered.slice(page * pageSize, (page + 1) * pageSize);
  const totalPages = Math.ceil(filtered.length / pageSize);

  return (
    <div className="p-6 space-y-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Stocks</h1>
          <p className="text-gray-400 text-sm mt-1">{filtered.length} active stocks</p>
        </div>
        <input
          type="text"
          placeholder="Search code or name..."
          value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(0); }}
          className="bg-gray-800 border border-gray-700 rounded-lg px-4 py-2 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-blue-500 w-64"
        />
      </header>

      {/* Table */}
      <div className="bg-gray-900 rounded-xl border border-gray-800 overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-gray-800 text-gray-400">
              <th className="text-left py-3 px-4 font-medium">Code</th>
              <th className="text-left py-3 px-4 font-medium">Name</th>
              <th className="text-left py-3 px-4 font-medium">Market</th>
              <th className="text-left py-3 px-4 font-medium">Industry</th>
              <th className="text-center py-3 px-4 font-medium">ST</th>
              <th className="text-right py-3 px-4 font-medium">Action</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={6} className="py-8 text-center text-gray-500">Loading...</td>
              </tr>
            ) : (
              paged.map((stock) => (
                <tr key={stock.code} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                  <td className="py-2.5 px-4 font-mono text-blue-400">{stock.code}</td>
                  <td className="py-2.5 px-4 text-white">{stock.name}</td>
                  <td className="py-2.5 px-4 text-gray-400">{stock.market}</td>
                  <td className="py-2.5 px-4 text-gray-400">{stock.industry || "-"}</td>
                  <td className="py-2.5 px-4 text-center">
                    {stock.is_st && <span className="text-xs bg-yellow-900/50 text-yellow-400 px-1.5 py-0.5 rounded">ST</span>}
                  </td>
                  <td className="py-2.5 px-4 text-right">
                    <Link
                      href={`/stocks/${stock.code}`}
                      className="text-xs text-blue-400 hover:text-blue-300"
                    >
                      Detail
                    </Link>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="flex items-center justify-between text-sm">
        <p className="text-gray-500">
          Page {page + 1} of {totalPages}
        </p>
        <div className="flex gap-2">
          <button
            onClick={() => setPage(Math.max(0, page - 1))}
            disabled={page === 0}
            className="px-3 py-1.5 bg-gray-800 border border-gray-700 rounded text-gray-300 disabled:opacity-40 hover:bg-gray-700"
          >
            Prev
          </button>
          <button
            onClick={() => setPage(Math.min(totalPages - 1, page + 1))}
            disabled={page >= totalPages - 1}
            className="px-3 py-1.5 bg-gray-800 border border-gray-700 rounded text-gray-300 disabled:opacity-40 hover:bg-gray-700"
          >
            Next
          </button>
        </div>
      </div>
    </div>
  );
}
