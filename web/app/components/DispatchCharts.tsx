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
        barMaxWidth: 6,
        itemStyle: { color: "#1a56db", borderRadius: [1, 1, 0, 0] },
      },
      {
        name: dischargeLabel,
        type: "bar",
        stack: "power",
        yAxisIndex: 0,
        data: dischargeBars,
        barMaxWidth: 6,
        itemStyle: { color: "#8b9bb4", borderRadius: [0, 0, 1, 1] },
      },
      {
        name: priceLabel,
        type: "line",
        yAxisIndex: 1,
        data: prices,
        showSymbol: false,
        smooth: 0.2,
        lineStyle: { width: 1.8, color: "#111827" },
        itemStyle: { color: "#111827" },
        markLine: {
          silent: true,
          symbol: "none",
          animation: false,
          lineStyle: { color: "#1a56db", type: "dashed", width: 1.2 },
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
        lineStyle: { width: 1.6, type: "dashed", color: "#475569" },
        itemStyle: { color: "#475569" },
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
        grid: { left: 46, right: 48, top: 28, bottom: 26 },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "shadow" },
          valueFormatter: (value: unknown) => formatNumber(Number(value), lang),
        },
        xAxis: {
          type: "category",
          data: labels,
          axisLine: { lineStyle: { color: "#cbd5e1" } },
          axisTick: { alignWithLabel: true, lineStyle: { color: "#cbd5e1" } },
          axisLabel: {
            color: "#475569",
            fontSize: 11,
            hideOverlap: true,
            interval: Math.max(0, Math.floor(labels.length / 8) - 1),
          },
        },
        yAxis: [
          {
            type: "value",
            name: "kW",
            nameGap: 10,
            nameTextStyle: { color: "#475569", fontSize: 11, align: "right" },
            min: -maxPowerAbs,
            max: maxPowerAbs,
            splitLine: { lineStyle: { color: "#eef2f6" } },
            axisLabel: {
              color: "#475569",
              fontSize: 11,
              formatter: (v: number) => (v > 0 ? `+${formatNumber(v, lang)}` : `${formatNumber(v, lang)}`),
            },
          },
          {
            type: "value",
            name: "€/MWh",
            nameGap: 10,
            nameTextStyle: { color: "#475569", fontSize: 11, align: "left" },
            min: Math.floor(minPrice),
            max: Math.ceil(maxPrice * 1.1),
            splitLine: { show: false },
            axisLabel: {
              color: "#475569",
              fontSize: 11,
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
