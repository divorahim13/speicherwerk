"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import { formatClock, formatNumber, type Lang } from "../i18n";

export type FahrplanPoint = {
  time: string;
  priceEurMwh: number;
  chargeKw: number;
  dischargeKw: number;
  energyKwh: number;
  comparePowerKw?: number;
};

type Props = {
  points: FahrplanPoint[];
  selected: number;
  onSelect: (index: number) => void;
  lang: Lang;
  chargeLabel: string;
  dischargeLabel: string;
  priceLabel: string;
  compareLabel?: string;
};

export default function DispatchCharts({
  points,
  selected,
  onSelect,
  lang,
  chargeLabel,
  dischargeLabel,
  priceLabel,
  compareLabel,
}: Props) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, { renderer: "svg" });
    chart.on("click", (params) => {
      if (typeof params.dataIndex === "number") {
        onSelectRef.current(params.dataIndex);
      }
    });
    chartRef.current = chart;
    const observer = new ResizeObserver(() => {
      chart.resize();
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const labels = points.map((p) => formatClock(p.time, lang).replace(/\s*(MEZ|MESZ|CET|CEST)$/, ""));
    const chargeBars = points.map((p) => (p.chargeKw > 0.005 ? p.chargeKw : 0));
    const dischargeBars = points.map((p) => (p.dischargeKw > 0.005 ? -p.dischargeKw : 0));
    const prices = points.map((p) => p.priceEurMwh);
    const hasCompare = points.some((p) => typeof p.comparePowerKw === "number");

    const series: echarts.SeriesOption[] = [
      {
        name: chargeLabel,
        type: "bar",
        stack: "power",
        yAxisIndex: 0,
        data: chargeBars,
        barMaxWidth: 7,
        itemStyle: { color: "#2dd4bf", borderRadius: [2, 2, 0, 0] },
      },
      {
        name: dischargeLabel,
        type: "bar",
        stack: "power",
        yAxisIndex: 0,
        data: dischargeBars,
        barMaxWidth: 7,
        itemStyle: { color: "#60a5fa", borderRadius: [0, 0, 2, 2] },
      },
      {
        name: priceLabel,
        type: "line",
        yAxisIndex: 1,
        data: prices,
        showSymbol: false,
        smooth: 0.25,
        lineStyle: { width: 2.2, color: "#facc15" },
        itemStyle: { color: "#facc15" },
        markLine: {
          silent: true,
          symbol: "none",
          animation: false,
          lineStyle: { color: "#38bdf8", type: "dashed", width: 1.3 },
          label: { show: false },
          data: [{ xAxis: selected }],
        },
      },
    ];

    if (hasCompare && compareLabel) {
      series.push({
        name: compareLabel,
        type: "line",
        yAxisIndex: 0,
        step: "end",
        showSymbol: false,
        data: points.map((p) => p.comparePowerKw ?? 0),
        lineStyle: { width: 1.8, type: "dashed", color: "#c084fc" },
        itemStyle: { color: "#c084fc" },
      });
    }

    const maxPowerAbs = Math.max(
      100,
      ...points.map((p) => Math.max(p.chargeKw, p.dischargeKw, Math.abs(p.comparePowerKw ?? 0))),
    );
    const minPrice = Math.min(0, ...prices);
    const maxPrice = Math.max(150, ...prices);

    chart.setOption(
      {
        animation: false,
        backgroundColor: "transparent",
        textStyle: { fontFamily: "var(--font-sans), system-ui, sans-serif" },
        grid: { left: 48, right: 50, top: 30, bottom: 26 },
        tooltip: {
          trigger: "axis",
          backgroundColor: "#0f172a",
          borderColor: "#334155",
          textStyle: { color: "#f8fafc", fontSize: 12, fontFamily: "var(--font-sans), system-ui, sans-serif" },
          axisPointer: { type: "shadow" },
          valueFormatter: (value: unknown) => formatNumber(Number(value), lang),
        },
        xAxis: {
          type: "category",
          data: labels,
          axisLine: { lineStyle: { color: "#283548" } },
          axisTick: { alignWithLabel: true, lineStyle: { color: "#283548" } },
          axisLabel: {
            color: "#a8b8cc",
            fontSize: 11,
            fontFamily: "var(--font-mono), monospace",
            hideOverlap: true,
            interval: Math.max(0, Math.floor(labels.length / 8) - 1),
          },
        },
        yAxis: [
          {
            type: "value",
            name: "kW",
            nameGap: 10,
            nameTextStyle: { color: "#a8b8cc", fontSize: 11, align: "right" },
            min: -maxPowerAbs,
            max: maxPowerAbs,
            splitLine: { lineStyle: { color: "#1d2736" } },
            axisLabel: {
              color: "#a8b8cc",
              fontSize: 11,
              fontFamily: "var(--font-mono), monospace",
              formatter: (v: number) => (v > 0 ? `+${formatNumber(v, lang)}` : `${formatNumber(v, lang)}`),
            },
          },
          {
            type: "value",
            name: "€/MWh",
            nameGap: 10,
            nameTextStyle: { color: "#facc15", fontSize: 11, align: "left" },
            min: Math.floor(minPrice),
            max: Math.ceil(maxPrice * 1.1),
            splitLine: { show: false },
            axisLabel: {
              color: "#facc15",
              fontSize: 11,
              fontFamily: "var(--font-mono), monospace",
              formatter: (v: number) => `${formatNumber(v, lang)}`,
            },
          },
        ],
        series,
      },
      { notMerge: true },
    );
  }, [points, selected, lang, chargeLabel, dischargeLabel, priceLabel, compareLabel]);

  return (
    <div
      ref={hostRef}
      className="echarts-box fahrplan-echarts"
      role="img"
      aria-label={`${priceLabel} / ${chargeLabel} / ${dischargeLabel}`}
    />
  );
}
