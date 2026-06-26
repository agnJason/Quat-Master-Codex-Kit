"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useQueries, useQuery } from "@tanstack/react-query";
import { IntradayLineChart } from "@/components/IntradayLineChart";
import { IntradayLine, marketApi, RealtimeQuote } from "@/lib/api";

type TPhase = "neutral" | "wait_rebuy" | "wait_resell";
type TSignal = "none" | "manual_buy" | "manual_sell" | "sell_high" | "buy_low" | "rebuy_avg" | "resell_avg";

interface WatchItem {
  code: string;
  lowBuy?: number;
  highSell?: number;
  thresholdPct?: number;
  tPhase?: TPhase;
  tTriggerPrice?: number;
  tTriggeredAt?: string;
}

interface TAlert {
  signal: TSignal;
  label: string;
  detail: string;
  className: string;
  nextPhase?: TPhase;
  avg?: number;
  deviationPct?: number;
  upper?: number;
  lower?: number;
}

const STORAGE_KEY = "quat-master-watchlist";
const MAX_WATCH = 5;
const DEFAULT_THRESHOLD_PCT = 3;

function normalizeCode(value: string) {
  return value.replace(/\D/g, "").slice(0, 6);
}

function formatPrice(value?: number) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(2) : "-";
}

function formatPct(value?: number) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function parsePositive(value: string) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined;
}

function latestIntradayPoint(intraday?: IntradayLine) {
  if (!intraday?.points?.length) return undefined;
  return intraday.points[intraday.points.length - 1];
}

function effectivePrice(quote?: RealtimeQuote, intraday?: IntradayLine) {
  if (typeof quote?.price === "number" && quote.price > 0) return quote.price;
  return latestIntradayPoint(intraday)?.price;
}

function phaseLabel(phase?: TPhase) {
  if (phase === "wait_rebuy") return "等待回均买回";
  if (phase === "wait_resell") return "等待回均卖出";
  return "等待偏离";
}

function tAlertState(item: WatchItem, quote?: RealtimeQuote, intraday?: IntradayLine): TAlert {
  const price = effectivePrice(quote, intraday);
  const thresholdPct = item.thresholdPct ?? DEFAULT_THRESHOLD_PCT;
  const latestPoint = latestIntradayPoint(intraday);
  const avg = latestPoint?.avg_price;

  if (typeof price !== "number" || price <= 0) {
    return {
      signal: "none",
      label: "等待报价",
      detail: "实时价格未返回，暂不判断做 T 提醒。",
      className: "bg-gray-800 text-gray-400 border-gray-700",
    };
  }

  if (intraday?.source !== "tencent_minute" || typeof avg !== "number" || avg <= 0) {
    return {
      signal: "none",
      label: "等待分时",
      detail: intraday?.message || "当日分时线未返回，暂不判断做 T 提醒。",
      className: "bg-gray-800 text-gray-400 border-gray-700",
    };
  }

  const phase = item.tPhase ?? "neutral";
  const deviationPct = (price / avg - 1) * 100;
  const upper = avg * (1 + thresholdPct / 100);
  const lower = avg * (1 - thresholdPct / 100);

  if (phase === "wait_rebuy") {
    if (price <= avg) {
      return {
        signal: "rebuy_avg",
        label: "回均买回",
        detail: "此前高抛已触发，现价已回到分时均价线附近，提醒买回。",
        className: "bg-blue-950/50 text-blue-300 border-blue-700/70",
        avg,
        deviationPct,
        upper,
        lower,
      };
    }
    return {
      signal: "none",
      label: "等回均买回",
      detail: "此前高抛已触发，价格仍高于分时均价线，继续等待回落到均价线。",
      className: "bg-amber-950/50 text-amber-300 border-amber-700/70",
      avg,
      deviationPct,
      upper,
      lower,
    };
  }

  if (phase === "wait_resell") {
    if (price >= avg) {
      return {
        signal: "resell_avg",
        label: "回均卖出",
        detail: "此前低吸已触发，现价已回到分时均价线附近，提醒卖出。",
        className: "bg-purple-950/50 text-purple-300 border-purple-700/70",
        avg,
        deviationPct,
        upper,
        lower,
      };
    }
    return {
      signal: "none",
      label: "等回均卖出",
      detail: "此前低吸已触发，价格仍低于分时均价线，继续等待反弹到均价线。",
      className: "bg-amber-950/50 text-amber-300 border-amber-700/70",
      avg,
      deviationPct,
      upper,
      lower,
    };
  }

  if (price >= upper) {
    return {
      signal: "sell_high",
      label: "高抛卖出",
      detail: `现价高于分时均价 ${thresholdPct.toFixed(1)}% 以上，提醒先卖出，后续回到均价线再买回。`,
      className: "bg-red-950/50 text-red-300 border-red-700/70",
      nextPhase: "wait_rebuy",
      avg,
      deviationPct,
      upper,
      lower,
    };
  }

  if (price <= lower) {
    return {
      signal: "buy_low",
      label: "低吸买入",
      detail: `现价低于分时均价 ${thresholdPct.toFixed(1)}% 以上，提醒先买入，后续回到均价线再卖出。`,
      className: "bg-emerald-950/50 text-emerald-300 border-emerald-700/70",
      nextPhase: "wait_resell",
      avg,
      deviationPct,
      upper,
      lower,
    };
  }

  return {
    signal: "none",
    label: "盯盘中",
    detail: `现价距离分时均价 ${formatPct(deviationPct)}，未达到 ${thresholdPct.toFixed(1)}% 做 T 阈值。`,
    className: "bg-gray-800 text-gray-300 border-gray-700",
    avg,
    deviationPct,
    upper,
    lower,
  };
}

function manualAlertState(item: WatchItem, quote?: RealtimeQuote) {
  const price = quote?.price;
  if (typeof price !== "number" || price <= 0) return { signal: "none" as TSignal };
  if (item.highSell && price >= item.highSell) {
    return { signal: "manual_sell" as TSignal, label: "手动高抛价触发" };
  }
  if (item.lowBuy && price <= item.lowBuy) {
    return { signal: "manual_buy" as TSignal, label: "手动低吸价触发" };
  }
  return { signal: "none" as TSignal };
}

export default function WatchPage() {
  const [mounted, setMounted] = useState(false);
  const [items, setItems] = useState<WatchItem[]>([]);
  const [codeInput, setCodeInput] = useState("");
  const [lowInput, setLowInput] = useState("");
  const [highInput, setHighInput] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMounted(true);
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as WatchItem[];
        setItems(
          parsed.slice(0, MAX_WATCH).map((item) => ({
            ...item,
            thresholdPct: item.thresholdPct ?? DEFAULT_THRESHOLD_PCT,
            tPhase: item.tPhase ?? "neutral",
          }))
        );
      }
    } catch {
      setItems([]);
    }
  }, []);

  useEffect(() => {
    if (mounted) {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    }
  }, [items, mounted]);

  const codes = useMemo(() => items.map((item) => item.code), [items]);

  const {
    data: quotes,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ["watch-realtime", codes],
    queryFn: () => marketApi.getRealtimeQuotes(codes).then((r) => r.data),
    enabled: mounted && codes.length > 0,
    refetchInterval: 5000,
  });

  const intradayQueries = useQueries({
    queries: codes.map((code) => ({
      queryKey: ["watch-intraday", code],
      queryFn: () => marketApi.getIntradayLine(code, { limit: 260 }).then((r) => r.data),
      enabled: mounted,
      refetchInterval: 15000,
      staleTime: 10000,
    })),
  });
  const isIntradayFetching = intradayQueries.some((query) => query.isFetching);

  const quoteByCode = useMemo(() => {
    const map = new Map<string, RealtimeQuote>();
    quotes?.forEach((quote) => map.set(quote.code, quote));
    return map;
  }, [quotes]);

  const intradayByCode = useMemo(() => {
    const map = new Map<string, IntradayLine>();
    codes.forEach((code, index) => {
      const data = intradayQueries[index]?.data;
      if (data) map.set(code, data);
    });
    return map;
  }, [codes, intradayQueries]);

  useEffect(() => {
    if (!mounted || items.length === 0) return;

    // eslint-disable-next-line react-hooks/set-state-in-effect
    setItems((prev) => {
      let changed = false;
      const next = prev.map((item) => {
        const alert = tAlertState(item, quoteByCode.get(item.code), intradayByCode.get(item.code));
        const phase = item.tPhase ?? "neutral";
        if (phase !== "neutral" || !alert.nextPhase) return item;

        changed = true;
        return {
          ...item,
          tPhase: alert.nextPhase,
          tTriggerPrice: quoteByCode.get(item.code)?.price,
          tTriggeredAt: new Date().toISOString(),
        };
      });
      return changed ? next : prev;
    });
  }, [items.length, intradayByCode, mounted, quoteByCode]);

  const alertByCode = useMemo(() => {
    const map = new Map<string, TAlert>();
    items.forEach((item) => map.set(item.code, tAlertState(item, quoteByCode.get(item.code), intradayByCode.get(item.code))));
    return map;
  }, [items, intradayByCode, quoteByCode]);

  const triggeredCount = items.filter((item) => {
    const manual = manualAlertState(item, quoteByCode.get(item.code));
    const alert = alertByCode.get(item.code);
    return manual.signal !== "none" || ["sell_high", "buy_low", "rebuy_avg", "resell_avg"].includes(alert?.signal ?? "none");
  }).length;

  const addItem = () => {
    const code = normalizeCode(codeInput);
    const lowBuy = parsePositive(lowInput);
    const highSell = parsePositive(highInput);

    if (code.length !== 6) {
      setError("请输入6位股票代码");
      return;
    }
    if (items.length >= MAX_WATCH && !items.some((item) => item.code === code)) {
      setError("盯盘列表最多5只股票");
      return;
    }
    if (lowInput && !lowBuy) {
      setError("低吸价无效");
      return;
    }
    if (highInput && !highSell) {
      setError("高抛价无效");
      return;
    }
    if (lowBuy && highSell && lowBuy >= highSell) {
      setError("低吸价应低于高抛价");
      return;
    }

    const nextItem: WatchItem = {
      code,
      lowBuy,
      highSell,
      thresholdPct: DEFAULT_THRESHOLD_PCT,
      tPhase: "neutral",
    };

    setItems((prev) => {
      const exists = prev.some((item) => item.code === code);
      if (exists) {
        return prev.map((item) => (item.code === code ? { ...item, ...nextItem } : item));
      }
      return [...prev, nextItem].slice(0, MAX_WATCH);
    });
    setCodeInput("");
    setLowInput("");
    setHighInput("");
    setError("");
  };

  const updateItem = (code: string, patch: Partial<WatchItem>) => {
    setItems((prev) => prev.map((item) => (item.code === code ? { ...item, ...patch } : item)));
  };

  const resetTAlert = (code: string) => {
    updateItem(code, { tPhase: "neutral", tTriggerPrice: undefined, tTriggeredAt: undefined });
  };

  const removeItem = (code: string) => {
    setItems((prev) => prev.filter((item) => item.code !== code));
  };

  return (
    <div className="p-6 space-y-6">
      <header className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Realtime Watch</h1>
          <p className="text-gray-400 text-sm mt-1">做 T 分时均价提醒 · {items.length}/{MAX_WATCH}</p>
        </div>
        <div className="flex items-center gap-3">
          <div className={`rounded-lg border px-3 py-2 text-sm ${
            triggeredCount > 0
              ? "border-yellow-700/70 bg-yellow-950/40 text-yellow-300"
              : "border-gray-800 bg-gray-900 text-gray-400"
          }`}>
            {triggeredCount > 0 ? `${triggeredCount} alerts` : "No alerts"}
          </div>
          <button
            onClick={() => {
              refetch();
              intradayQueries.forEach((query) => query.refetch());
            }}
            disabled={isFetching || isIntradayFetching || items.length === 0}
            className="px-3 py-2 text-sm bg-gray-800 border border-gray-700 rounded-lg text-gray-200 hover:bg-gray-700 disabled:opacity-40"
          >
            {isFetching || isIntradayFetching ? "Refreshing" : "Refresh"}
          </button>
        </div>
      </header>

      <section className="bg-gray-900 border border-gray-800 rounded-xl p-4">
        <div className="grid grid-cols-1 md:grid-cols-[1fr_1fr_1fr_auto] gap-3">
          <input
            value={codeInput}
            onChange={(e) => setCodeInput(normalizeCode(e.target.value))}
            onKeyDown={(e) => { if (e.key === "Enter") addItem(); }}
            placeholder="股票代码"
            className="bg-gray-950 border border-gray-700 rounded-lg px-3 py-2.5 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-blue-500"
          />
          <input
            type="number"
            min="0"
            step="0.01"
            value={lowInput}
            onChange={(e) => setLowInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") addItem(); }}
            placeholder="可选手动低吸价"
            className="bg-gray-950 border border-gray-700 rounded-lg px-3 py-2.5 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-emerald-500"
          />
          <input
            type="number"
            min="0"
            step="0.01"
            value={highInput}
            onChange={(e) => setHighInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") addItem(); }}
            placeholder="可选手动高抛价"
            className="bg-gray-950 border border-gray-700 rounded-lg px-3 py-2.5 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-red-500"
          />
          <button
            onClick={addItem}
            disabled={items.length >= MAX_WATCH && !items.some((item) => item.code === normalizeCode(codeInput))}
            className="px-4 py-2.5 bg-blue-600 hover:bg-blue-500 disabled:bg-gray-800 disabled:text-gray-500 rounded-lg text-sm font-medium text-white"
          >
            Add
          </button>
        </div>
        {error && <p className="text-sm text-red-400 mt-3">{error}</p>}
      </section>

      {items.length === 0 ? (
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-10 text-center">
          <p className="text-gray-400">No watch stocks</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {items.map((item) => {
            const quote = quoteByCode.get(item.code);
            const intraday = intradayByCode.get(item.code);
            const tAlert = alertByCode.get(item.code) ?? tAlertState(item, quote, intraday);
            const manual = manualAlertState(item, quote);
            const pct = quote?.pct_chg ?? 0;
            const isUp = pct >= 0;
            const thresholdPct = item.thresholdPct ?? DEFAULT_THRESHOLD_PCT;
            const tTriggered = ["sell_high", "buy_low", "rebuy_avg", "resell_avg"].includes(tAlert.signal);
            const manualTriggered = manual.signal !== "none";

            return (
              <article
                key={item.code}
                className={`bg-gray-900 border rounded-xl p-4 ${
                  tTriggered || manualTriggered ? "border-yellow-700/60" : "border-gray-800"
                }`}
              >
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <Link href={`/stocks/${item.code}`} className="text-lg font-semibold text-white hover:text-blue-300">
                      {quote?.name || item.code}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-gray-500">
                      <span className="font-mono text-blue-300">{item.code}</span>
                      <span>{quote?.source || "loading"}</span>
                      {intraday?.trade_date && <span>分时 {intraday.trade_date}</span>}
                      {quote?.trade_time && <span>{quote.trade_time}</span>}
                      <span>{phaseLabel(item.tPhase)}</span>
                    </div>
                  </div>
                  <span className={`rounded-full border px-2.5 py-1 text-xs ${tAlert.className}`}>
                    {tAlert.label}
                  </span>
                </div>

                <div className="mt-5 grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div>
                    <p className="text-xs text-gray-500">Price</p>
                    <p className="text-2xl font-bold text-white mt-1">{formatPrice(quote?.price)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">Change</p>
                    <p className={`text-lg font-semibold mt-1 ${isUp ? "text-red-400" : "text-emerald-400"}`}>
                      {formatPct(quote?.pct_chg)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">分时均价</p>
                    <p className="text-sm text-gray-200 mt-1">{formatPrice(tAlert.avg)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">Distance</p>
                    <p className={`text-sm mt-1 ${(tAlert.deviationPct ?? 0) >= 0 ? "text-red-300" : "text-emerald-300"}`}>
                      {formatPct(tAlert.deviationPct)}
                    </p>
                  </div>
                </div>

                <div className="mt-4 rounded-lg border border-gray-800 bg-gray-950/50 p-3">
                  <p className="text-sm text-gray-200">{tAlert.detail}</p>
                  <div className="mt-2 grid grid-cols-3 gap-2 text-xs text-gray-500">
                    <span>上轨 {formatPrice(tAlert.upper)}</span>
                    <span>均价 {formatPrice(tAlert.avg)}</span>
                    <span>下轨 {formatPrice(tAlert.lower)}</span>
                  </div>
                  {manualTriggered && <p className="mt-2 text-xs text-yellow-300">{manual.label}</p>}
                </div>

                <div className="mt-4 h-[220px]">
                  {intraday?.points && intraday.points.length > 0 ? (
                    <IntradayLineChart
                      points={intraday.points}
                      height={220}
                      referenceLines={[
                        { price: tAlert.avg, color: "#38bdf8", title: "均价" },
                        { price: tAlert.upper, color: "#ef4444", title: `+${thresholdPct.toFixed(1)}%` },
                        { price: tAlert.lower, color: "#22c55e", title: `-${thresholdPct.toFixed(1)}%` },
                        { price: quote?.price, color: "#f59e0b", title: "Now" },
                      ]}
                    />
                  ) : (
                    <div className="h-full rounded-lg border border-gray-800 bg-gray-950/40 flex items-center justify-center text-sm text-gray-500">
                      Loading intraday line
                    </div>
                  )}
                </div>

                {intraday?.message && <p className="mt-2 text-xs text-gray-500">{intraday.message}</p>}

                <div className="mt-5 grid grid-cols-2 sm:grid-cols-[1fr_1fr_1fr_auto] gap-3">
                  <label className="block">
                    <span className="text-xs text-gray-500">偏离%</span>
                    <input
                      type="number"
                      min="0.5"
                      max="20"
                      step="0.5"
                      value={thresholdPct}
                      onChange={(e) =>
                        updateItem(item.code, {
                          thresholdPct: Math.max(0.5, Math.min(20, Number(e.target.value) || DEFAULT_THRESHOLD_PCT)),
                          tPhase: "neutral",
                          tTriggerPrice: undefined,
                          tTriggeredAt: undefined,
                        })
                      }
                      className="mt-1 w-full bg-gray-950 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
                    />
                  </label>
                  <label className="block">
                    <span className="text-xs text-gray-500">手动低吸</span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={item.lowBuy ?? ""}
                      onChange={(e) => updateItem(item.code, { lowBuy: e.target.value ? Number(e.target.value) : undefined })}
                      className="mt-1 w-full bg-gray-950 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                    />
                  </label>
                  <label className="block">
                    <span className="text-xs text-gray-500">手动高抛</span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={item.highSell ?? ""}
                      onChange={(e) => updateItem(item.code, { highSell: e.target.value ? Number(e.target.value) : undefined })}
                      className="mt-1 w-full bg-gray-950 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-red-500"
                    />
                  </label>
                  <div className="flex flex-col gap-2 sm:self-end">
                    <button
                      onClick={() => resetTAlert(item.code)}
                      className="px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-300 hover:bg-gray-700"
                    >
                      Reset T
                    </button>
                    <button
                      onClick={() => removeItem(item.code)}
                      className="px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-300 hover:bg-gray-700"
                    >
                      Remove
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
