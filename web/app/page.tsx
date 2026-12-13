"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchAuthSession, performLogout, type AuthSession } from "./authClient";
import DispatchCharts from "./components/DispatchCharts";
import { COPY, formatClock, formatMoney, formatNumber, type Lang } from "./i18n";

type Interval = {
  time: string;
  price_eur_mwh: string;
  start_kwh: string;
  end_kwh: string;
  charge_kw: string;
  discharge_kw: string;
  margin_eur: string;
};
type Run = {
  id: string;
  status: string;
  reserve_soc: string;
  snapshot_id: string;
  message: string;
  result: null | {
    margin_eur: string;
    sales_eur: string;
    purchase_eur: string;
    degradation_eur: string;
    intervals: Interval[];
  };
};
type Catalog = {
  assets: { id: string; name: string; revision: number }[];
  snapshots: { id: string; day: string; label: string }[];
};
type TelemetrySample = {
  event_id?: string;
  source?: string;
  asset_id?: string;
  timestamp: string;
  soc_percent: string;
  power_kw: string;
  voltage_v?: string | null;
  current_a?: string | null;
  quality?: string;
};
type Telemetry = {
  source: string;
  status: string;
  sample: null | TelemetrySample;
};
type TelemetryHistory = {
  status: string;
  latest: TelemetrySample | null;
  samples: TelemetrySample[];
};

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const detail = await response.json().catch(() => ({ detail: "Verbindung fehlgeschlagen" }));
    throw new Error(typeof detail.detail === "string" ? detail.detail : "Ungültige Eingabe");
  }
  return response.json();
}

function buildSparklinePoints(intervals?: Interval[]): string {
  if (!intervals || intervals.length === 0) return "0,18 64,18";
  const cumulative: number[] = [];
  let sum = 0;
  for (const row of intervals) {
    sum += Number(row.margin_eur);
    cumulative.push(sum);
  }
  const min = Math.min(0, ...cumulative);
  const max = Math.max(0.01, ...cumulative);
  const span = Math.max(0.01, max - min);
  const step = Math.max(1, Math.floor(cumulative.length / 16));
  const sampled = cumulative.filter((_, idx) => idx % step === 0 || idx === cumulative.length - 1);
  return sampled
    .map((val, idx) => {
      const x = (idx / Math.max(1, sampled.length - 1)) * 64;
      const y = 24 - ((val - min) / span) * 20;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function formatDayPill(dayIso: string, lang: Lang): string {
  const parsed = new Date(`${dayIso}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return dayIso;
  return new Intl.DateTimeFormat(lang === "de" ? "de-DE" : "en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  }).format(parsed);
}

export default function Home() {
  const [lang, setLang] = useState<Lang>("de");
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [targetSlot, setTargetSlot] = useState<"a" | "b">("a");
  const [reserve, setReserve] = useState("10");
  const [assetId, setAssetId] = useState("");
  const [snapshotId, setSnapshotId] = useState("");
  const [selected, setSelected] = useState(0);
  const [chartSlot, setChartSlot] = useState<"a" | "b" | "both">("a");
  const [viewMode, setViewMode] = useState<"chart" | "table">("chart");
  const [showMethodInfo, setShowMethodInfo] = useState(false);
  const [showTelemetryMore, setShowTelemetryMore] = useState(false);
  const [showSmardPicker, setShowSmardPicker] = useState(false);
  const [showAllRuns, setShowAllRuns] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [difference, setDifference] = useState<string | null>(null);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [telemetryHistory, setTelemetryHistory] = useState<TelemetryHistory | null>(null);
  const [telemetrySourceFilter, setTelemetrySourceFilter] = useState<string>("");
  const [simHistoryIdx, setSimHistoryIdx] = useState<number | null>(null);
  const [simPaused, setSimPaused] = useState(false);
  const [simSpeed, setSimSpeed] = useState<1 | 2 | 5>(1);
  const [smardDay, setSmardDay] = useState("2026-12-13");
  const [smardBusy, setSmardBusy] = useState(false);
  const [smardStatus, setSmardStatus] = useState("");
  const [authSession, setAuthSession] = useState<AuthSession | null>(null);

  useEffect(() => {
    if (window.sessionStorage.getItem("sw_just_logged_out") === "1") {
      window.sessionStorage.removeItem("sw_just_logged_out");
      window.location.replace("/workspace?signed_out=1");
      return;
    }
    void fetchAuthSession().then(setAuthSession).catch(() => {});
  }, []);

  const handleLogout = async () => {
    try {
      const oidcLogoutUrl = await performLogout();
      if (oidcLogoutUrl) {
        window.location.assign(oidcLogoutUrl);
        return;
      }
      window.location.assign("/workspace?signed_out=1");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Logout failed");
    }
  };

  useEffect(() => {
    const saved = localStorage.getItem("sw-lang");
    if (saved === "de" || saved === "en") setLang(saved);
    const savedA = localStorage.getItem("sw-a") ?? "";
    const savedB = localStorage.getItem("sw-b") ?? "";
    setA(savedA);
    setB(savedB);
    if (savedA && !savedB) setTargetSlot("b");
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorage.setItem("sw-lang", lang);
  }, [lang]);

  const t = COPY[lang];

  const refresh = useCallback(async () => {
    const [c, r] = await Promise.all([api<Catalog>("/v1/catalog"), api<Run[]>("/v1/runs")]);
    setCatalog(c);
    setRuns(r);
    return r;
  }, []);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        await refresh();
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "Verbindung fehlgeschlagen");
      }
    };
    void load();
    const timer = setInterval(() => void load(), 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [refresh]);

  const pollTelemetry = useCallback(async () => {
    try {
      const histQuery = telemetrySourceFilter
        ? `/v1/telemetry/history?limit=60&source=${encodeURIComponent(telemetrySourceFilter)}`
        : "/v1/telemetry/history?limit=60";
      const [simRes, histRes] = await Promise.all([
        api<Telemetry>("/v1/simulator").catch(() => ({
          source: "simulated",
          status: "offline",
          sample: null,
        })),
        api<TelemetryHistory>(histQuery).catch(() => ({
          status: "offline",
          latest: null,
          samples: [],
        })),
      ]);
      setTelemetry(simRes);
      setTelemetryHistory(histRes);
    } catch {
      setTelemetry({ source: "simulated", status: "offline", sample: null });
    }
  }, [telemetrySourceFilter]);

  useEffect(() => {
    void pollTelemetry();
    if (simPaused) return;
    const intervalMs = Math.max(1000, Math.round(5000 / simSpeed));
    const timer = setInterval(() => void pollTelemetry(), intervalMs);
    return () => clearInterval(timer);
  }, [pollTelemetry, simPaused, simSpeed]);

  const loadSmard = async () => {
    if (!smardDay) return;
    setSmardBusy(true);
    setError("");
    setSmardStatus("");
    try {
      const res = await api<{ id: string; intervals: number; delayed: boolean }>(
        `/v1/market/smard?day=${encodeURIComponent(smardDay)}`,
        { method: "POST" },
      );
      await refresh();
      setSnapshotId(res.id);
      setSmardStatus(res.delayed ? `${t.smardDone} ${t.smardDelayed}` : t.smardDone);
    } catch (e) {
      setError(e instanceof Error ? e.message : "SMARD fetch failed");
    } finally {
      setSmardBusy(false);
    }
  };

  const ra = runs.find((x) => x.id === a);
  const rb = runs.find((x) => x.id === b);

  useEffect(() => {
    setSelected(0);
  }, [a, chartSlot]);

  useEffect(() => {
    if (
      !a ||
      !b ||
      ra?.status !== "succeeded" ||
      rb?.status !== "succeeded" ||
      ra.snapshot_id !== rb.snapshot_id
    ) {
      setDifference(null);
      return;
    }
    let active = true;
    api<{ difference_eur: string }>(
      `/v1/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`,
    )
      .then((x) => {
        if (active) setDifference(x.difference_eur);
      })
      .catch((e) => {
        if (active) {
          setDifference(null);
          setError(e instanceof Error ? e.message : "Vergleich fehlgeschlagen");
        }
      });
    return () => {
      active = false;
    };
  }, [a, b, ra?.status, rb?.status, ra?.snapshot_id, rb?.snapshot_id]);

  const activeChartRun = chartSlot === "b" && rb?.result ? rb : ra?.result ? ra : rb;
  const one = ra?.result?.intervals[selected];
  const two = ra?.snapshot_id === rb?.snapshot_id ? rb?.result?.intervals[selected] : undefined;

  const fahrplanPoints = useMemo(() => {
    if (!activeChartRun?.result) return [];
    const compareRun = chartSlot === "both" && ra?.snapshot_id === rb?.snapshot_id ? rb : undefined;
    return activeChartRun.result.intervals.map((row, idx) => ({
      time: row.time,
      priceEurMwh: Number(row.price_eur_mwh),
      chargeKw: Number(row.charge_kw),
      dischargeKw: Number(row.discharge_kw),
      energyKwh: Number(row.end_kwh),
      comparePowerKw: compareRun?.result?.intervals[idx]
        ? Number(compareRun.result.intervals[idx].discharge_kw) -
          Number(compareRun.result.intervals[idx].charge_kw)
        : undefined,
    }));
  }, [activeChartRun, chartSlot, ra?.snapshot_id, rb]);

  const historySamples = telemetryHistory?.samples ?? [];
  const activeSample: TelemetrySample | null =
    simHistoryIdx !== null && historySamples[simHistoryIdx]
      ? historySamples[simHistoryIdx]
      : telemetrySourceFilter
        ? (telemetryHistory?.latest ?? null)
        : (telemetry?.sample ?? telemetryHistory?.latest ?? null);
  const activeStatus =
    simHistoryIdx !== null
      ? "historical"
      : telemetrySourceFilter
        ? (telemetryHistory?.status ?? "offline")
        : (telemetry?.status ?? telemetryHistory?.status ?? "offline");

  const socNum = activeSample ? Math.max(0, Math.min(100, Number(activeSample.soc_percent))) : 0;
  const filledBars = Math.round(socNum / 10);

  const selectedSnapshot =
    catalog?.snapshots.find((x) => x.id === (snapshotId || catalog?.snapshots[0]?.id)) ??
    catalog?.snapshots[0];
  const activeAsset =
    catalog?.assets.find((x) => x.id === (assetId || catalog?.assets[0]?.id)) ?? catalog?.assets[0];

  const diffPercent = useMemo(() => {
    if (difference === null || !ra?.result) return null;
    const baseMargin = Number(ra.result.margin_eur);
    if (!Number.isFinite(baseMargin) || Math.abs(baseMargin) < 0.001) return null;
    return (Number(difference) / Math.abs(baseMargin)) * 100;
  }, [difference, ra?.result]);

  const run = async () => {
    if (!catalog?.assets[0] || !catalog.snapshots[0]) return;
    setBusy(true);
    setError("");
    try {
      const response = await api<Run>("/v1/runs", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({
          asset_revision_id: assetId || catalog.assets[0].id,
          snapshot_id: snapshotId || catalog.snapshots[0].id,
          reserve_soc: String(Number(reserve) / 100),
          strategy: "milp",
        }),
      });
      if (targetSlot === "a" || !a) {
        setA(response.id);
        localStorage.setItem("sw-a", response.id);
        setTargetSlot("b");
      } else {
        setB(response.id);
        localStorage.setItem("sw-b", response.id);
      }
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Fehler");
    } finally {
      setBusy(false);
    }
  };

  const rerun = async (id: string) => {
    try {
      const result = await api<Run>("/v1/runs/" + id + "/rerun", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      setB(result.id);
      localStorage.setItem("sw-b", result.id);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Fehler");
    }
  };

  const resetConfig = () => {
    setReserve("10");
    setTargetSlot("a");
    setA("");
    setB("");
    localStorage.removeItem("sw-a");
    localStorage.removeItem("sw-b");
    setError("");
  };

  return (
    <div className="sw-shell">
      <header className="sw-topbar">
        <div className="sw-topbar-inner">
          <div className="sw-topbar-left">
            <a className="sw-logo" href="#vergleich">
              <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 2L3 7l9 5 9-5-9-5z" fill="#34d399" />
                <path d="M3 12l9 5 9-5" fill="none" stroke="#10b981" strokeWidth="2.2" />
                <path d="M3 17l9 5 9-5" fill="none" stroke="#059669" strokeWidth="2.2" />
              </svg>
              <span>SpeicherWerk</span>
            </a>
            <nav className="sw-topnav" aria-label={t.sideLabel}>
              <a className="active" href="#vergleich">
                {t.navCompare}
              </a>
              <a href="#fahrplan">{t.navSchedule}</a>
              <a href="#historie">{t.navHistory}</a>
              <a href="/workspace">{t.workspaceLink} ↗</a>
            </nav>
          </div>
          <div className="sw-topbar-right">
            <span className="env">
              <i />{" "}
              {!authSession
                ? t.authCheckingBadge
                : authSession.authenticated
                  ? t.authSignedIn
                  : t.refDemoPill}
            </span>
            {authSession?.authenticated ? (
              <button type="button" className="header-logout" onClick={() => void handleLogout()}>
                {t.authSignOut}
              </button>
            ) : (
              authSession?.login_available && (
                <a className="header-signin" href="/auth/login">
                  {t.authSignIn} ↗
                </a>
              )
            )}
            <div className="lang-switch" role="group" aria-label="Language">
              <button type="button" aria-pressed={lang === "de"} onClick={() => setLang("de")}>
                DE
              </button>
              <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>
                EN
              </button>
            </div>
            <a className="sw-avatar" href="/workspace" aria-label={`SW ${t.workspaceLink}`} title={t.workspaceLink}>
              SW
            </a>
          </div>
        </div>
      </header>

      <main className="sw-main" id="vergleich">
        <section className="sw-hero-row">
          <div>
            <h1>{t.refTitle}</h1>
            <p className="sw-hero-sub">
              <b>
                {!authSession
                  ? t.authCheckingLead
                  : authSession.authenticated
                    ? t.authNoticeLead
                    : t.noticeLead}
              </b>{" "}
              <span>
                {!authSession ? " " : authSession.authenticated ? t.authNoticeText : t.noticeText}
              </span>
              <a href="/workspace">{t.workspaceLink} ↗</a>
            </p>
          </div>
          <div className="sw-hero-actions">
            <span className="sw-date-pill">
              📅 {selectedSnapshot ? formatDayPill(selectedSnapshot.day, lang) : formatDayPill(smardDay, lang)}
            </span>
            {ra?.status === "succeeded" ? (
              <a className="sw-export-btn" href={`/v1/runs/${ra.id}/export/pdf`}>
                ⬇ {t.refExportBtn}
              </a>
            ) : (
              <a className="sw-export-btn" href="#historie">
                ⬇ {t.refExportBtn}
              </a>
            )}
          </div>
        </section>

        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}

        <section className="bess-banner" aria-label={t.refVirtTitle}>
          <div className="bess-banner-main">
            <div className="bess-visual">
              <img
                src="/bess-container.jpg"
                alt={t.refVirtTitle}
                className="bess-hero-img"
              />
            </div>
            <div className="bess-identity">
              <span className="bess-status-line">
                <i className={"bess-led " + activeStatus} />
                {activeStatus === "current"
                  ? t.simCurrent
                  : activeStatus === "stale"
                    ? t.simStale
                    : activeStatus === "historical"
                      ? "REPLAY"
                      : activeStatus === "offline"
                        ? t.simOffline
                        : t.refSimBadge}
              </span>
              <h2>{t.refVirtTitle}</h2>
              <p>{activeAsset ? `${activeAsset.name} · 100 kWh · 100 kW` : "BESS-01 · 100 kWh · 100 kW"}</p>
            </div>

            <div className="bess-metrics">
              <div className="bess-metric-item">
                <small>{t.refSocTitle}</small>
                <strong>{activeSample ? `${formatNumber(activeSample.soc_percent, lang)} %` : "—"}</strong>
                <div className="soc-bars" aria-hidden="true">
                  {Array.from({ length: 10 }, (_, idx) => (
                    <span key={idx} className={idx < filledBars ? "lit" : ""} />
                  ))}
                </div>
              </div>
              <div className="bess-metric-item">
                <small>{t.refPowerTitle}</small>
                <strong>{activeSample ? `${formatNumber(activeSample.power_kw, lang)} kW` : "—"}</strong>
              </div>
              <div className="bess-metric-item">
                <small>{t.refTimeTitle}</small>
                <strong>{activeSample ? formatClock(activeSample.timestamp, lang) : "—"}</strong>
                {activeSample?.voltage_v && (
                  <span className="bess-hw-sub">
                    {formatNumber(activeSample.voltage_v, lang)} V ·{" "}
                    {formatNumber(activeSample.current_a ?? 0, lang)} A
                  </span>
                )}
              </div>
            </div>

            <div className="bess-actions">
              <select
                className="bess-source-compact"
                aria-label={t.simSourceFilter}
                value={telemetrySourceFilter}
                onChange={(e) => {
                  setTelemetrySourceFilter(e.target.value);
                  setSimHistoryIdx(null);
                }}
              >
                <option value="">{t.simSourceAll}</option>
                <option value="simulated">{t.simSourceSim}</option>
                <option value="esp32_ina226">{t.simSourceEsp32}</option>
              </select>
              <button
                type="button"
                className="bess-icon-btn"
                aria-label={simPaused ? t.simResume : t.simPause}
                title={simPaused ? t.simResume : t.simPause}
                onClick={() => setSimPaused((p) => !p)}
              >
                {simPaused ? "▶" : "⏸"}
              </button>
              <button
                type="button"
                className="bess-icon-btn"
                aria-label={t.refTelemetryMore}
                aria-expanded={showTelemetryMore}
                title={t.refTelemetryMore}
                onClick={() => setShowTelemetryMore((prev) => !prev)}
              >
                •••
              </button>
            </div>
          </div>

          {showTelemetryMore && (
            <div className="bess-drawer">
              <span className="bess-note">{t.simDesc}</span>
              <button type="button" className="bess-ghost-btn" onClick={() => void pollTelemetry()}>
                {t.simStep}
              </button>
              <label className="sim-inline-label">
                <span style={{ color: "#d9f2e4" }}>{t.simSpeed}</span>
                <select
                  aria-label={t.simSpeed}
                  value={simSpeed}
                  onChange={(e) => setSimSpeed(Number(e.target.value) as 1 | 2 | 5)}
                >
                  <option value={1}>1x</option>
                  <option value={2}>2x</option>
                  <option value={5}>5x</option>
                </select>
              </label>
              {historySamples.length > 1 && (
                <div className="sim-history" style={{ flex: "1 1 240px", marginTop: 0 }}>
                  <label style={{ margin: 0, color: "#e6f4e5" }} htmlFor="sim-history-range">
                    {t.simHistoryLabel} ({simHistoryIdx === null ? historySamples.length : simHistoryIdx + 1}/
                    {historySamples.length})
                  </label>
                  <input
                    id="sim-history-range"
                    type="range"
                    min={0}
                    max={historySamples.length - 1}
                    value={simHistoryIdx ?? historySamples.length - 1}
                    onChange={(e) => setSimHistoryIdx(Number(e.target.value))}
                  />
                  {simHistoryIdx !== null && (
                    <button
                      type="button"
                      className="bess-ghost-btn"
                      onClick={() => setSimHistoryIdx(null)}
                    >
                      {t.simLiveBtn}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </section>

        <div className="ref-grid">
          <section className="panel ref-config">
            <div className="section-top">
              <h2>
                <span aria-hidden="true">⚙</span> {t.refConfigTitle}
              </h2>
              <button
                type="button"
                className="icon-reset-btn"
                aria-label={t.refResetBtn}
                title={t.refResetBtn}
                onClick={resetConfig}
              >
                ↻
              </button>
            </div>

            <label>
              {t.refAssetLabel}
              <select
                value={assetId || catalog?.assets[0]?.id || ""}
                onChange={(e) => setAssetId(e.target.value)}
              >
                {catalog?.assets.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name} · Version {x.revision}
                  </option>
                ))}
              </select>
            </label>

            <div className="zone-label-row">
              <label htmlFor="ref-snapshot-select" style={{ margin: 0 }}>
                {t.refZoneLabel}
              </label>
              <button
                type="button"
                className="smard-mini-toggle"
                aria-expanded={showSmardPicker}
                onClick={() => setShowSmardPicker((prev) => !prev)}
              >
                DE-LU · SMARD ▾
              </button>
            </div>
            <select
              id="ref-snapshot-select"
              value={snapshotId || catalog?.snapshots[0]?.id || ""}
              onChange={(e) => setSnapshotId(e.target.value)}
            >
              {catalog?.snapshots.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.day} · {x.label}
                </option>
              ))}
            </select>

            {showSmardPicker && (
              <div className="smard-row">
                <input
                  type="date"
                  aria-label={t.smardOverline}
                  value={smardDay}
                  onChange={(e) => setSmardDay(e.target.value)}
                />
                <button type="button" disabled={smardBusy} onClick={() => void loadSmard()}>
                  {smardBusy ? t.smardLoading : t.smardBtn}
                </button>
              </div>
            )}
            {smardStatus && <div className="field-note">{smardStatus}</div>}

            <div className="reserve-header">
              <label htmlFor="reserve" style={{ margin: 0 }}>
                {t.cfgReserve}
              </label>
              <div className="reserve-pill-input">
                <input
                  id="reserve"
                  type="number"
                  min="10"
                  max="50"
                  step="1"
                  value={reserve}
                  onChange={(e) => setReserve(e.target.value)}
                />
                <span>%</span>
              </div>
            </div>
            <input
              className="reserve-range"
              type="range"
              aria-label={t.cfgReserve + " Slider"}
              min="10"
              max="50"
              step="1"
              value={Math.min(50, Math.max(10, Number(reserve) || 10))}
              onChange={(e) => setReserve(e.target.value)}
            />
            <div className="range-bounds">
              <span>10 %</span>
              <span>50 %</span>
            </div>

            <div className="target-group">
              <span className="target-label">{t.refTargetLabel}</span>
              <div className="segmented-toggle" role="group" aria-label={t.refTargetLabel}>
                <button
                  type="button"
                  aria-pressed={targetSlot === "a"}
                  onClick={() => setTargetSlot("a")}
                >
                  {t.resA}
                </button>
                <button
                  type="button"
                  aria-pressed={targetSlot === "b"}
                  onClick={() => setTargetSlot("b")}
                >
                  {t.resB}
                </button>
              </div>
            </div>

            <button className="ref-run-btn" onClick={run} disabled={busy || !catalog}>
              <span aria-hidden="true">⚡</span> {busy ? t.cfgStarting : t.cfgSubmit}
            </button>

            <div className="ref-specs">
              <div>
                <span>{t.refStartSocLabel}</span>
                <strong>50 %</strong>
              </div>
              <div>
                <span>{t.refIntervalLabel}</span>
                <strong>15 min</strong>
              </div>
            </div>
          </section>

          <div className="ref-right-col">
            {ra && rb && ra.snapshot_id !== rb.snapshot_id && (
              <div className="error" role="status" style={{ marginBottom: 14 }}>
                {t.resMismatch}
              </div>
            )}

            <div className="ref-kpi-row">
              <section className="panel kpi-card">
                <div className="kpi-head">
                  <span className="slot-badge slot-a">A</span>
                  <select
                    aria-label={t.resA}
                    value={a}
                    onChange={(e) => {
                      setA(e.target.value);
                      localStorage.setItem("sw-a", e.target.value);
                    }}
                  >
                    <option value="">{t.resA}</option>
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {formatNumber(Number(r.reserve_soc) * 100, lang)} % · {r.id.slice(0, 6)}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="kpi-body">
                  <div>
                    <strong className="kpi-val">{ra?.result ? formatMoney(ra.result.margin_eur, lang) : "—"}</strong>
                    <span className="kpi-sub">
                      {ra ? formatNumber(Number(ra.reserve_soc) * 100, lang) + t.resReserveSuffix : t.resNoSelection}
                    </span>
                  </div>
                  <svg width="64" height="28" viewBox="0 0 64 28" aria-hidden="true">
                    <polyline
                      fill="none"
                      stroke="#2e9e5b"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      points={buildSparklinePoints(ra?.result?.intervals)}
                    />
                  </svg>
                </div>
              </section>

              <section className="panel kpi-card">
                <div className="kpi-head">
                  <span className="slot-badge slot-b">B</span>
                  <select
                    aria-label={t.resB}
                    value={b}
                    onChange={(e) => {
                      setB(e.target.value);
                      localStorage.setItem("sw-b", e.target.value);
                    }}
                  >
                    <option value="">{t.resB}</option>
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {formatNumber(Number(r.reserve_soc) * 100, lang)} % · {r.id.slice(0, 6)}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="kpi-body">
                  <div>
                    <strong className="kpi-val">{rb?.result ? formatMoney(rb.result.margin_eur, lang) : "—"}</strong>
                    <span className="kpi-sub">
                      {rb ? formatNumber(Number(rb.reserve_soc) * 100, lang) + t.resReserveSuffix : t.resNoSelection}
                    </span>
                  </div>
                  <svg width="64" height="28" viewBox="0 0 64 28" aria-hidden="true">
                    <polyline
                      fill="none"
                      stroke="#2563eb"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      points={buildSparklinePoints(rb?.result?.intervals)}
                    />
                  </svg>
                </div>
              </section>

              <section className="panel kpi-card kpi-diff">
                <div className="kpi-head">
                  <span className="kpi-diff-label">{t.refDiffTitle}</span>
                  <button
                    type="button"
                    className="info-circle-btn"
                    aria-label={t.resMethodTitle}
                    aria-expanded={showMethodInfo}
                    onClick={() => setShowMethodInfo((prev) => !prev)}
                  >
                    i
                  </button>
                </div>
                <div className="kpi-diff-val-row">
                  <strong className="kpi-val">{difference !== null ? formatMoney(difference, lang) : "—"}</strong>
                  {diffPercent !== null && (
                    <span className={"pct-pill " + (diffPercent < 0 ? "neg" : "pos")}>
                      {formatNumber(diffPercent, lang)} %
                    </span>
                  )}
                </div>
                <span className="kpi-sub">{t.refDiffSub}</span>
                {showMethodInfo && <div className="kpi-method-tip">{t.resMethodBody}</div>}
              </section>
            </div>

            <section className="panel ref-chart-card" id="fahrplan">
              <div className="chart-header-row">
                <div className="chart-title-inline">
                  <h2>{t.refScheduleTitle}</h2>
                  <div className="chart-legend">
                    <span>
                      <i className="leg-dot leg-charge" /> {t.refChargeLegend}
                    </span>
                    <span>
                      <i className="leg-dot leg-discharge" /> {t.refDischargeLegend}
                    </span>
                    <span>
                      <i className="leg-line" /> {t.refPriceLegend}
                    </span>
                  </div>
                </div>
                <div className="chart-controls">
                  <select
                    aria-label={t.refTargetLabel}
                    value={chartSlot}
                    onChange={(e) => setChartSlot(e.target.value as "a" | "b" | "both")}
                  >
                    <option value="a">{t.resA}</option>
                    {rb?.result && <option value="b">{t.resB}</option>}
                    {ra?.result && rb?.result && ra.snapshot_id === rb.snapshot_id && (
                      <option value="both">{t.refViewBoth}</option>
                    )}
                  </select>
                  <div className="view-switch" role="group" aria-label={t.refScheduleTitle}>
                    <button
                      type="button"
                      aria-pressed={viewMode === "chart"}
                      onClick={() => setViewMode("chart")}
                    >
                      {t.refViewChart}
                    </button>
                    <button
                      type="button"
                      aria-pressed={viewMode === "table"}
                      onClick={() => setViewMode("table")}
                    >
                      {t.refViewTable}
                    </button>
                  </div>
                </div>
              </div>

              {activeChartRun?.result ? (
                <>
                  {viewMode === "chart" && (
                    <DispatchCharts
                      points={fahrplanPoints}
                      selected={selected}
                      onSelect={setSelected}
                      lang={lang}
                      chargeLabel={t.refChargeLegend}
                      dischargeLabel={t.refDischargeLegend}
                      priceLabel={t.refPriceLegend}
                      compareLabel={chartSlot === "both" ? t.refCompareLegend : undefined}
                    />
                  )}

                  <input
                    className="interval-slider"
                    type="range"
                    aria-label={t.chartSliderLabel}
                    aria-valuetext={one ? formatClock(one.time, lang) : ""}
                    min="0"
                    max={activeChartRun.result.intervals.length - 1}
                    value={selected}
                    onChange={(e) => setSelected(Number(e.target.value))}
                  />

                  <div className="compact-interval-bar">
                    <span>
                      <b>{one ? formatClock(one.time, lang) : "—"}</b> ·{" "}
                      {one ? `${formatNumber(one.price_eur_mwh, lang)} €/MWh` : "—"}
                    </span>
                    <span>
                      A: <b>{one ? `${formatNumber(one.end_kwh, lang)} kWh` : "—"}</b>
                      {two ? (
                        <>
                          {" "}
                          · B: <b>{formatNumber(two.end_kwh, lang)} kWh</b>
                        </>
                      ) : null}
                    </span>
                  </div>

                  {(viewMode === "table" || ra?.result) && (
                    <details open={viewMode === "table"}>
                      <summary>{t.chartShowTable}</summary>
                      <div className="table-wrap" tabIndex={0} role="region" aria-label={t.chartShowTable}>
                        <table>
                          <thead>
                            <tr>
                              <th>Zeit</th>
                              <th>Preis €/MWh</th>
                              <th>A Laden kW</th>
                              <th>A Entladen kW</th>
                              <th>A Ende kWh</th>
                              <th>A Marge €</th>
                              <th>B Laden kW</th>
                              <th>B Entladen kW</th>
                              <th>B Ende kWh</th>
                              <th>B Marge €</th>
                            </tr>
                          </thead>
                          <tbody>
                            {activeChartRun.result.intervals.map((row, i) => (
                              <tr key={row.time}>
                                <td>{formatClock(row.time, lang)}</td>
                                <td>{formatNumber(row.price_eur_mwh, lang)}</td>
                                <td>{formatNumber(row.charge_kw, lang)}</td>
                                <td>{formatNumber(row.discharge_kw, lang)}</td>
                                <td>{formatNumber(row.end_kwh, lang)}</td>
                                <td>{formatMoney(row.margin_eur, lang)}</td>
                                <td>
                                  {ra?.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                                    ? formatNumber(rb.result.intervals[i].charge_kw, lang)
                                    : "—"}
                                </td>
                                <td>
                                  {ra?.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                                    ? formatNumber(rb.result.intervals[i].discharge_kw, lang)
                                    : "—"}
                                </td>
                                <td>
                                  {ra?.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                                    ? formatNumber(rb.result.intervals[i].end_kwh, lang)
                                    : "—"}
                                </td>
                                <td>
                                  {ra?.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                                    ? formatMoney(rb.result.intervals[i].margin_eur, lang)
                                    : "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </details>
                  )}
                </>
              ) : (
                <div className="empty">
                  <span>▥</span>
                  <b>{t.chartEmptyTitle}</b>
                  <p>{t.chartEmptyDesc}</p>
                </div>
              )}
            </section>
          </div>
        </div>

        <section className="panel history" id="historie">
          <div className="section-top">
            <div>
              <div className="overline">{t.histOverline}</div>
              <h2>{t.histTitle}</h2>
            </div>
            <span className="badge soft">
              {runs.length} {t.histEntries}
            </span>
          </div>
          {runs.length ? (
            <div className="table-wrap" tabIndex={0} role="region" aria-label={t.histTitle}>
              <table>
                <thead>
                  <tr>
                    <th>{t.wsColId}</th>
                    <th>{t.histColReserve}</th>
                    <th>{t.wsColStatus}</th>
                    <th>{t.wsColMargin}</th>
                    <th>{t.wsColAction}</th>
                  </tr>
                </thead>
                <tbody>
                  {(showAllRuns ? runs : runs.slice(0, 6)).map((r) => (
                    <tr key={r.id}>
                      <td className="mono">{r.id.slice(0, 8)}</td>
                      <td>{formatNumber(Number(r.reserve_soc) * 100, lang)} %</td>
                      <td>
                        <span className={"status " + r.status}>{r.status}</span>
                      </td>
                      <td>{r.result ? formatMoney(r.result.margin_eur, lang) : "—"}</td>
                      <td>
                        {r.status === "succeeded" && (
                          <>
                            <button className="text-button" onClick={() => void rerun(r.id)}>
                              {t.rerunBtn}
                            </button>{" "}
                            <a className="export-link" href={"/v1/runs/" + r.id + "/export/csv"}>
                              CSV
                            </a>{" "}
                            <a className="export-link" href={"/v1/runs/" + r.id + "/export/pdf"}>
                              PDF
                            </a>
                          </>
                        )}
                        {["queued", "running"].includes(r.status) && (
                          <button
                            className="text-button"
                            onClick={() =>
                              void api("/v1/runs/" + r.id + "/cancel", { method: "POST" })
                                .then(refresh)
                                .catch((e) => setError(String(e)))
                            }
                          >
                            {t.cancelBtn}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {runs.length > 6 && (
                <div style={{ marginTop: 12 }}>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => setShowAllRuns((prev) => !prev)}
                  >
                    {showAllRuns
                      ? lang === "en"
                        ? "Show latest 6 runs"
                        : "Nur letzte 6 anzeigen"
                      : lang === "en"
                        ? `Show all ${runs.length} runs`
                        : `Alle ${runs.length} Berechnungen anzeigen`}
                  </button>
                </div>
              )}
            </div>
          ) : (
            <p>{t.histEmpty}</p>
          )}
        </section>

        <footer>
          <span>{t.footerLeft}</span>
          <span>{t.footerRight}</span>
        </footer>
      </main>
    </div>
  );
}
