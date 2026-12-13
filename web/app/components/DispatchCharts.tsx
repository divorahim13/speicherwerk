"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import { formatClock, formatNumber, type Lang } from "../i18n";

type PanelSpec = {
  key: string;
  title: string;
  unit: string;
  valuesA: number[];
  valuesB?: number[];
  step?: boolean;
};

type Props = {
  timestamps: string[];
  panels: PanelSpec[];
  selected: number;
  onSelect: (index: number) => void;
  lang: Lang;
};

function EChartPanel({
  timestamps,
  spec,
  selected,
  onSelect,
  lang,
}: {
  timestamps: string[];
  spec: PanelSpec;
  selected: number;
  onSelect: (index: number) => void;
  lang: Lang;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, { renderer: "svg" });
    chart.group = "speicherwerk-dispatch";
    echarts.connect("speicherwerk-dispatch");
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
    const labels = timestamps.map((ts) => formatClock(ts, lang));
    const hasB = Boolean(spec.valuesB && spec.valuesB.length === spec.valuesA.length);
    const series: echarts.SeriesOption[] = [
      {
        name: "Szenario A",
        type: "line",
        data: spec.valuesA,
        step: spec.step ? "end" : false,
        showSymbol: false,
        smooth: !spec.step,
        lineStyle: { width: 2.2, color: "#155e43" },
        itemStyle: { color: "#155e43" },
        markLine: {
          silent: true,
          symbol: "none",
          animation: false,
          lineStyle: { color: "#8c5a18", type: "dashed", width: 1.5 },
          label: { show: false },
          data: [{ xAxis: selected }],
        },
      },
    ];
    if (hasB && spec.valuesB) {
      series.push({
        name: "Szenario B",
        type: "line",
        data: spec.valuesB,
        step: spec.step ? "end" : false,
        showSymbol: false,
        smooth: !spec.step,
        lineStyle: { width: 2, type: "dashed", color: "#2b6cb0" },
        itemStyle: { color: "#2b6cb0" },
      });
    }

    chart.setOption(
      {
        animation: false,
        grid: { left: 52, right: 16, top: 14, bottom: 26 },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "line" },
          valueFormatter: (value: unknown) => `${formatNumber(Number(value), lang)} ${spec.unit}`,
        },
        xAxis: {
          type: "category",
          data: labels,
          boundaryGap: false,
          axisLine: { lineStyle: { color: "#9ba8a1" } },
          axisLabel: { color: "#3d4a44", fontSize: 11 },
        },
        yAxis: {
          type: "value",
          splitLine: { lineStyle: { color: "#e5ebe7" } },
          axisLabel: {
            color: "#3d4a44",
            fontSize: 11,
            formatter: (v: number) => `${formatNumber(v, lang)}`,
          },
        },
        series,
      },
      { notMerge: true },
    );
  }, [timestamps, spec, selected, lang]);

  const allVals = [...spec.valuesA, ...(spec.valuesB ?? [])];
  const min = allVals.length ? Math.min(...allVals, 0) : 0;
  const max = allVals.length ? Math.max(...allVals, 1) : 1;

  return (
    <div className="chart-row">
      <div className="chart-title">
        <b>{spec.title}</b>
        <span>
          {formatNumber(min, lang)}–{formatNumber(max, lang)} {spec.unit} · A ━{" "}
          {spec.valuesB ? " · B ┅" : ""}
        </span>
      </div>
      <div
        ref={hostRef}
        className="echarts-box"
        role="img"
        aria-label={spec.title + (lang === "de" ? " – Werte in der Tabelle" : " – values in table")}
      />
    </div>
  );
}

export default function DispatchCharts({ timestamps, panels, selected, onSelect, lang }: Props) {
  return (
    <div className="echarts-stack">
      {panels.map((spec) => (
        <EChartPanel
          key={spec.key}
          timestamps={timestamps}
          spec={spec}
          selected={selected}
          onSelect={onSelect}
          lang={lang}
        />
      ))}
    </div>
  );
}
