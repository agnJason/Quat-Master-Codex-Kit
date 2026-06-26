"use client";

import { useEffect, useRef } from "react";
import { createChart, ColorType, LineSeries, LineStyle, type UTCTimestamp } from "lightweight-charts";
import { IntradayPoint } from "@/lib/api";

interface ReferenceLineOption {
  price?: number;
  color: string;
  title: string;
}

interface Props {
  points: IntradayPoint[];
  height?: number;
  referenceLines?: ReferenceLineOption[];
}

function toTimestamp(value: string): UTCTimestamp | null {
  const timestamp = Date.parse(value.replace(" ", "T"));
  if (!Number.isFinite(timestamp)) return null;
  return Math.floor(timestamp / 1000) as UTCTimestamp;
}

export function IntradayLineChart({ points, height = 260, referenceLines = [] }: Props) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null);

  useEffect(() => {
    if (!chartContainerRef.current || points.length === 0) return;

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
      height,
      crosshair: {
        mode: 0,
      },
      timeScale: {
        borderColor: "#374151",
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: {
        borderColor: "#374151",
      },
    });
    chartRef.current = chart;

    const sorted = [...points].sort((a, b) => a.datetime.localeCompare(b.datetime));
    const priceData = sorted
      .map((item) => {
        const time = toTimestamp(item.datetime);
        return time ? { time, value: item.price } : null;
      })
      .filter((item): item is { time: UTCTimestamp; value: number } => item !== null);

    const avgData = sorted
      .map((item) => {
        const time = toTimestamp(item.datetime);
        return time ? { time, value: item.avg_price } : null;
      })
      .filter((item): item is { time: UTCTimestamp; value: number } => item !== null);

    const priceSeries = chart.addSeries(LineSeries, {
      color: "#f59e0b",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    priceSeries.setData(priceData);

    const avgSeries = chart.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    avgSeries.setData(avgData);

    referenceLines.forEach((line) => {
      if (typeof line.price !== "number" || !Number.isFinite(line.price) || line.price <= 0) return;
      priceSeries.createPriceLine({
        price: line.price,
        color: line.color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: line.title,
      });
    });

    chart.timeScale().fitContent();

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
  }, [height, points, referenceLines]);

  return <div ref={chartContainerRef} />;
}
