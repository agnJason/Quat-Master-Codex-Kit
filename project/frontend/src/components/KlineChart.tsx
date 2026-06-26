"use client";

import { useEffect, useRef } from "react";
import { createChart, ColorType, CandlestickSeries, HistogramSeries, LineSeries, LineStyle } from "lightweight-charts";
import { KlineBar } from "@/lib/api";

interface MovingAverageOption {
  period: number;
  color?: string;
  lineWidth?: 1 | 2 | 3 | 4;
}

interface ReferenceLineOption {
  price?: number;
  color: string;
  title: string;
}

interface Props {
  data: KlineBar[];
  height?: number;
  movingAverages?: MovingAverageOption[];
  referenceLines?: ReferenceLineOption[];
}

function movingAverageData(data: KlineBar[], period: number) {
  if (period <= 0) return [];
  return data
    .map((item, index) => {
      if (index + 1 < period) return null;
      const window = data.slice(index + 1 - period, index + 1);
      const value = window.reduce((sum, row) => sum + row.close, 0) / period;
      return {
        time: item.trade_date as string,
        value,
      };
    })
    .filter((item): item is { time: string; value: number } => item !== null);
}

export function KlineChart({ data, height = 400, movingAverages = [], referenceLines = [] }: Props) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null);

  useEffect(() => {
    if (!chartContainerRef.current || !data || data.length === 0) return;

    // Clear previous chart
    if (chartRef.current) {
      chartRef.current.remove();
      chartRef.current = null;
    }

    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#111827" },
        textColor: "#9ca3af",
      },
      grid: {
        vertLines: { color: "#1f2937" },
        horzLines: { color: "#1f2937" },
      },
      width: chartContainerRef.current.clientWidth,
      height: height,
      crosshair: {
        mode: 0,
      },
      timeScale: {
        borderColor: "#374151",
        timeVisible: false,
      },
      rightPriceScale: {
        borderColor: "#374151",
      },
    });

    chartRef.current = chart;

    // Candlestick series
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#ef4444",
      downColor: "#22c55e",
      borderUpColor: "#ef4444",
      borderDownColor: "#22c55e",
      wickUpColor: "#ef4444",
      wickDownColor: "#22c55e",
    });

    // Sort data by date ascending
    const sorted = [...data].sort((a, b) => a.trade_date.localeCompare(b.trade_date));

    const candleData = sorted.map((item) => ({
      time: item.trade_date as string,
      open: item.open,
      high: item.high,
      low: item.low,
      close: item.close,
    }));

    candleSeries.setData(candleData);

    movingAverages.forEach((ma) => {
      const period = Math.max(1, Math.floor(ma.period));
      const lineSeries = chart.addSeries(LineSeries, {
        color: ma.color ?? "#38bdf8",
        lineWidth: ma.lineWidth ?? 2,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      lineSeries.setData(movingAverageData(sorted, period));
    });

    referenceLines.forEach((line) => {
      if (typeof line.price !== "number" || !Number.isFinite(line.price) || line.price <= 0) return;
      candleSeries.createPriceLine({
        price: line.price,
        color: line.color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: line.title,
      });
    });

    // Volume histogram
    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });

    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    const volumeData = sorted.map((item) => ({
      time: item.trade_date as string,
      value: item.volume,
      color: item.pct_chg >= 0 ? "#ef444480" : "#22c55e80",
    }));

    volumeSeries.setData(volumeData);

    chart.timeScale().fitContent();

    // Resize handler
    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({
          width: chartContainerRef.current.clientWidth,
        });
      }
    };

    window.addEventListener("resize", handleResize);

    return () => {
      window.removeEventListener("resize", handleResize);
      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
      }
    };
  }, [data, height, movingAverages, referenceLines]);

  return <div ref={chartContainerRef} />;
}
