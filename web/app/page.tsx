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

function buildAreaSparkline(values: number[]): { line: string; area: string } {
  if (values.length === 0) {
    return { line: "0,24 120,24", area: "0,28 0,24 120,24 120,28" };
  }
  const min = Math.min(0, ...values);
  const max = Math.max(0.01, ...values);
  const span = Math.max(0.01, max - min);
  const step = Math.max(1, Math.floor(values.length / 24));
  const sampled = values.filter((_, idx) => idx % step === 0 || idx === values.length - 1);
  const pts = sampled.map((val, idx) => {
    const x = (idx / Math.max(1, sampled.length - 1)) * 120;
    const y = 26 - ((val - min) / span) * 22;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  return {
    line: pts.join(" "),
    area: `0,28 ${pts.join(" ")} 120,28`,
  };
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

function formatDayNumeric(dayIso: string, lang: Lang): string {
  const parsed = new Date(`${dayIso}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return dayIso;
  return new Intl.DateTimeFormat(lang === "de" ? "de-DE" : "en-GB", {
    day: "2-digit",
    month: "2-digit",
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
  const [priceSource, setPriceSource] = useState<"synthetic" | "smard">("synthetic");
  const [reserve, setReserve] = useState("10");
  const [assetId, setAssetId] = useState("");
  const [snapshotId, setSnapshotId] = useState("");
  const [selected, setSelected] = useState(0);
  const [chartSlot, setChartSlot] = useState<"a" | "b" | "both">("a");
  const [showTableExpanded, setShowTableExpanded] = useState(false);
  const [showMethodInfo, setShowMethodInfo] = useState(false);
  const [showTelemetryMore, setShowTelemetryMore] = useState(false);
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

  const hasPendingRuns = useMemo(
    () =>
      runs.some(
        (r) =>
          r.status === "queued" || r.status === "running" || r.status === "cancel_requested",
      ),
    [runs],
  );

  useEffect(() => {
    let alive = true;
    void refresh().catch((e) => {
      if (alive) setError(e instanceof Error ? e.message : "Verbindung fehlgeschlagen");
    });
    return () => {
      alive = false;
    };
  }, [refresh]);

  useEffect(() => {
    if (!hasPendingRuns) return;
    let alive = true;
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refresh().catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : "Verbindung fehlgeschlagen");
      });
    }, 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [hasPendingRuns, refresh]);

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
    const intervalMs = Math.max(15000, Math.round(30000 / simSpeed));
    let ticks = 0;
    const maxIdleTicks = 10;
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      ticks += 1;
      if (ticks > maxIdleTicks) {
        clearInterval(timer);
        return;
      }
      void pollTelemetry();
    }, intervalMs);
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

  const sparkA = useMemo(() => {
    if (!ra?.result) return buildAreaSparkline([]);
    let s = 0;
    return buildAreaSparkline(ra.result.intervals.map((r) => (s += Number(r.margin_eur))));
  }, [ra]);

  const sparkB = useMemo(() => {
    if (!rb?.result) return buildAreaSparkline([]);
    let s = 0;
    return buildAreaSparkline(rb.result.intervals.map((r) => (s += Number(r.margin_eur))));
  }, [rb]);

  const sparkPrice = useMemo(() => {
    if (!activeChartRun?.result) return buildAreaSparkline([]);
    return buildAreaSparkline(activeChartRun.result.intervals.map((r) => Number(r.price_eur_mwh)));
  }, [activeChartRun]);

  const spreadInfo = useMemo(() => {
    if (!activeChartRun?.result) return null;
    const vals = activeChartRun.result.intervals.map((r) => Number(r.price_eur_mwh));
    return {
      min: Math.min(...vals),
      max: Math.max(...vals),
      count: vals.length,
    };
  }, [activeChartRun]);

  const mixBreakdown = useMemo(() => {
    const target = ra?.result ?? rb?.result;
    if (!target) return null;
    const sales = Math.max(0, Number(target.sales_eur));
    const purchase = Math.max(0, Number(target.purchase_eur));
    const degrad = Math.max(0, Number(target.degradation_eur));
    const total = Math.max(0.01, sales + purchase + degrad);
    const salesPct = Math.round((sales / total) * 100);
    const purchasePct = Math.round((purchase / total) * 100);
    const degradPct = Math.max(0, 100 - salesPct - purchasePct);
    return { sales, purchase, degrad, margin: Number(target.margin_eur), salesPct, purchasePct, degradPct };
  }, [ra?.result, rb?.result]);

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
  const reserveGaugeNum = Math.min(100, Math.max(0, Number(reserve) || 10));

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

  const handlePriceSourceChange = (next: "synthetic" | "smard") => {
    setPriceSource(next);
    if (!catalog) return;
    if (next === "smard") {
      const found = catalog.snapshots.find((s) => s.label.includes("SMARD"));
      if (found) setSnapshotId(found.id);
    } else {
      const found = catalog.snapshots.find((s) => !s.label.includes("SMARD"));
      if (found) setSnapshotId(found.id);
    }
  };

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

  const lookupDay = (snapId: string): string => {
    const snap = catalog?.snapshots.find((s) => s.id === snapId);
    return snap ? formatDayNumeric(snap.day, lang) : formatDayNumeric(smardDay, lang);
  };

  return (
    <div className="dk-shell">
      <aside className="dk-sidebar">
        <a className="dk-brand" href="#vergleich">
          <img
            className="dk-brand-logo"
            src="/brand/speicherwerk-mark.png"
            width={34}
            height={34}
            alt="SpeicherWerk Logo"
          />
          <span className="dk-brand-text">
            <strong>SpeicherWerk</strong>
            <small>BESS DISPATCH</small>
          </span>
        </a>

        <nav className="dk-nav" aria-label={t.entNavAnalysis}>
          <a className="active" href="#vergleich">
            <span>{t.navCompare}</span>
            <i className="dk-live-badge">LIVE</i>
          </a>
          <a href="#fahrplan">
            <span>{t.navSchedule}</span>
          </a>
          <a href="#historie">
            <span>{t.navHistory}</span>
          </a>
          <a href="/workspace">
            <span>{t.workspaceLink} ↗</span>
          </a>
        </nav>

        <div className="dk-sidebar-bottom">
          <div className="dk-engine-box">
            <small>{t.dkEngineStatus}</small>
            <div className="dk-engine-val">
              <strong>DE-LU · 15m</strong>
              <span>DST 92/96/100</span>
            </div>
            <div className="dk-engine-bar" aria-hidden="true">
              <span />
            </div>
          </div>

          <a className="dk-account-card" href="/workspace">
            <span className="dk-avatar">SW</span>
            <div>
              <strong>{authSession?.authenticated ? t.workspaceLink : t.entDemoAccount}</strong>
              <small>{authSession?.authenticated ? "OIDC · Auth0" : t.entDemoMode}</small>
            </div>
          </a>
        </div>
      </aside>

      <div className="dk-content">
        <header className="dk-topbar">
          <div className="dk-title-cluster">
            <h1>{t.refTitle}</h1>
            <p className="dk-subtitle">
              {selectedSnapshot
                ? `${selectedSnapshot.day} · ${selectedSnapshot.label}`
                : "Europe/Berlin · DE-LU"}
            </p>
          </div>
          <div className="dk-top-actions">
            <span className="dk-status-chip">
              <i className={authSession?.authenticated ? "led-green" : "led-amber"} />
              {!authSession
                ? t.authCheckingBadge
                : authSession.authenticated
                  ? t.authSignedIn
                  : t.entDemoMode}
            </span>
            {authSession?.authenticated ? (
              <>
                <span className="dk-sandbox-chip">{t.authNoticeLead}</span>
                <button type="button" className="dk-btn-ghost" onClick={() => void handleLogout()}>
                  {t.authSignOut}
                </button>
              </>
            ) : (
              <>
                {authSession?.demo_available !== false && (
                  <a className="dk-btn-ghost" href="/workspace?demo=1">
                    {t.hrdDemoNavBtn} ↗
                  </a>
                )}
                {authSession?.login_available && (
                  <a className="dk-btn-ghost" href="/auth/login">
                    {t.authSignIn} ↗
                  </a>
                )}
              </>
            )}
            <span className="dk-date-chip">
              {selectedSnapshot ? formatDayPill(selectedSnapshot.day, lang) : formatDayPill(smardDay, lang)}
            </span>
            <div className="dk-lang" role="group" aria-label="Language">
              <button type="button" aria-pressed={lang === "de"} onClick={() => setLang("de")}>
                DE
              </button>
              <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>
                EN
              </button>
            </div>
            {ra?.status === "succeeded" ? (
              <a className="dk-btn-cyan" href={`/v1/runs/${ra.id}/export/pdf`}>
                {t.refExportBtn} PDF
              </a>
            ) : (
              <a className="dk-btn-cyan" href="#historie">
                {t.refExportBtn}
              </a>
            )}
          </div>
        </header>

        <main className="dk-main" id="vergleich">
          {error && (
            <div className="dk-error" role="alert">
              {error}
            </div>
          )}

          {/* Signature Top Row: Asset Info + Power Flow Node SVG + Dual SoC/Reserve Pill Gauges + Telemetry Controls */}
          <section className="dk-hw-row" aria-label={t.refVirtTitle}>
            <div className="dk-card dk-hw-info">
              <div className="dk-hw-kicker">
                <i className={"dk-dot " + activeStatus} />
                {activeStatus === "current" ? t.simCurrent : t.simOffline}
              </div>
              <h2>{activeAsset ? activeAsset.name : "Beispielspeicher"}</h2>
              <p>100 kWh / 100 kW · SciPy HiGHS MILP</p>
              <div className="dk-hw-meta">
                <span>
                  {t.refTimeTitle}: <b>{activeSample ? formatClock(activeSample.timestamp, lang) : "—"}</b>
                </span>
                {activeSample?.voltage_v && (
                  <span className="dk-esp-tag">
                    {formatNumber(activeSample.voltage_v, lang)} V ·{" "}
                    {formatNumber(activeSample.current_a ?? 0, lang)} A
                  </span>
                )}
              </div>
            </div>

            <div className="dk-card dk-node-flow">
              <div className="dk-node-head">
                <span>{t.simPower}</span>
                <strong>{activeSample ? `${formatNumber(activeSample.power_kw, lang)} kW` : "—"}</strong>
              </div>
              <svg className="dk-node-svg" viewBox="0 0 360 76" aria-hidden="true">
                <line x1="82" y1="38" x2="124" y2="38" stroke="#facc15" strokeWidth="2.4" strokeDasharray="4 3" />
                <line x1="236" y1="38" x2="278" y2="38" stroke="#38bdf8" strokeWidth="2.4" strokeDasharray="4 3" />
                <rect x="6" y="16" width="76" height="44" rx="8" fill="#0d131a" stroke="#facc15" strokeWidth="1.4" />
                <text x="44" y="34" textAnchor="middle" fill="#fde047" fontSize="9" fontWeight="700">
                  {t.dkNodeGrid}
                </text>
                <text x="44" y="49" textAnchor="middle" fill="#f8fafc" fontSize="9">
                  15 min
                </text>
                <rect x="124" y="16" width="112" height="44" rx="22" fill="#0d131a" stroke="#38bdf8" strokeWidth="1.6" />
                <text x="180" y="35" textAnchor="middle" fill="#bae6fd" fontSize="8.5" fontWeight="700">
                  {t.dkNodeBus}
                </text>
                <text x="180" y="49" textAnchor="middle" fill="#f8fafc" fontSize="9.5" fontWeight="700">
                  {activeSample ? `${formatNumber(activeSample.power_kw, lang)} kW` : "0 kW"}
                </text>
                <rect x="278" y="16" width="76" height="44" rx="8" fill="#0d131a" stroke="#2dd4bf" strokeWidth="1.4" />
                <text x="316" y="34" textAnchor="middle" fill="#5eead4" fontSize="9" fontWeight="700">
                  {t.dkNodeBess}
                </text>
                <text x="316" y="49" textAnchor="middle" fill="#f8fafc" fontSize="9">
                  100 kWh
                </text>
              </svg>
              <div className="dk-node-controls">
                <select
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
                  aria-label={simPaused ? t.simResume : t.simPause}
                  title={simPaused ? t.simResume : t.simPause}
                  onClick={() => setSimPaused((p) => !p)}
                >
                  {simPaused ? "▶" : "⏸"}
                </button>
                <button
                  type="button"
                  aria-label={t.refTelemetryMore}
                  aria-expanded={showTelemetryMore}
                  title={t.refTelemetryMore}
                  onClick={() => setShowTelemetryMore((prev) => !prev)}
                >
                  •••
                </button>
              </div>
            </div>

            <div className="dk-card dk-dual-gauges">
              <div className="dk-pill-gauge">
                <div className="dk-pill-header">
                  <span>SoC</span>
                  <strong>{activeSample ? `${formatNumber(activeSample.soc_percent, lang)} %` : "—"}</strong>
                </div>
                <div className="dk-pill-track" aria-hidden="true">
                  <div className="dk-pill-fill fill-yellow" style={{ height: `${socNum}%` }} />
                </div>
              </div>
              <div className="dk-pill-gauge">
                <div className="dk-pill-header">
                  <span>Reserve</span>
                  <strong>{reserveGaugeNum} %</strong>
                </div>
                <div className="dk-pill-track" aria-hidden="true">
                  <div className="dk-pill-fill fill-blue" style={{ height: `${reserveGaugeNum}%` }} />
                </div>
              </div>
            </div>
          </section>

          {showTelemetryMore && (
            <div className="dk-tel-drawer">
              <span>{t.simDesc}</span>
              <button type="button" className="dk-btn-ghost" onClick={() => void pollTelemetry()}>
                {t.simStep}
              </button>
              <label>
                {t.simSpeed}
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
                <div className="dk-scrubber">
                  <label htmlFor="sim-history-range">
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
                    <button type="button" className="dk-btn-ghost" onClick={() => setSimHistoryIdx(null)}>
                      {t.simLiveBtn}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Row 2: 4 Glowing Area-Sparkline KPI Cards */}
          <section className="dk-kpi-row">
            <div className="dk-card dk-kpi dk-kpi-active">
              <div className="dk-kpi-top">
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
                      {t.resA} · {formatNumber(Number(r.reserve_soc) * 100, lang)} % · {r.id.slice(0, 6)}
                    </option>
                  ))}
                </select>
                <span className="dk-tag tag-yellow">MILP</span>
              </div>
              <div className="dk-kpi-mid">
                <strong>{ra?.result ? formatMoney(ra.result.margin_eur, lang) : "—"}</strong>
                <svg width="84" height="28" viewBox="0 0 120 28" aria-hidden="true">
                  <defs>
                    <linearGradient id="gA" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#facc15" stopOpacity="0.4" />
                      <stop offset="100%" stopColor="#facc15" stopOpacity="0" />
                    </linearGradient>
                  </defs>
                  <polygon points={sparkA.area} fill="url(#gA)" />
                  <polyline points={sparkA.line} fill="none" stroke="#facc15" strokeWidth="2" />
                </svg>
              </div>
              <small>
                {ra ? formatNumber(Number(ra.reserve_soc) * 100, lang) + t.resReserveSuffix : t.resNoSelection}
              </small>
            </div>

            <div className="dk-card dk-kpi">
              <div className="dk-kpi-top">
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
                      {t.resB} · {formatNumber(Number(r.reserve_soc) * 100, lang)} % · {r.id.slice(0, 6)}
                    </option>
                  ))}
                </select>
                <span className="dk-tag tag-cyan">BESS</span>
              </div>
              <div className="dk-kpi-mid">
                <strong>{rb?.result ? formatMoney(rb.result.margin_eur, lang) : "—"}</strong>
                <svg width="84" height="28" viewBox="0 0 120 28" aria-hidden="true">
                  <defs>
                    <linearGradient id="gB" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.4" />
                      <stop offset="100%" stopColor="#38bdf8" stopOpacity="0" />
                    </linearGradient>
                  </defs>
                  <polygon points={sparkB.area} fill="url(#gB)" />
                  <polyline points={sparkB.line} fill="none" stroke="#38bdf8" strokeWidth="2" />
                </svg>
              </div>
              <small>
                {rb ? formatNumber(Number(rb.reserve_soc) * 100, lang) + t.resReserveSuffix : t.resNoSelection}
              </small>
            </div>

            <div className="dk-card dk-kpi">
              <div className="dk-kpi-top">
                <span className="dk-kpi-label">{t.entDiffLabel}</span>
                <button
                  type="button"
                  className="dk-info-btn"
                  aria-label={t.resMethodTitle}
                  aria-expanded={showMethodInfo}
                  onClick={() => setShowMethodInfo((prev) => !prev)}
                >
                  i
                </button>
              </div>
              <div className="dk-kpi-mid">
                <strong>{difference !== null ? formatMoney(difference, lang) : "—"}</strong>
                {diffPercent !== null && (
                  <span className={"dk-pct " + (diffPercent < 0 ? "neg" : "pos")}>
                    {formatNumber(diffPercent, lang)} %
                  </span>
                )}
              </div>
              <small>{showMethodInfo ? t.resMethodBody : t.refDiffSub}</small>
            </div>

            <div className="dk-card dk-kpi">
              <div className="dk-kpi-top">
                <span className="dk-kpi-label">{t.dkSpreadCard}</span>
                <span className="dk-tag tag-teal">DE-LU</span>
              </div>
              <div className="dk-kpi-mid">
                <strong>
                  {spreadInfo
                    ? `${formatNumber(spreadInfo.min, lang)}–${formatNumber(spreadInfo.max, lang)} €`
                    : "—"}
                </strong>
                <svg width="80" height="28" viewBox="0 0 120 28" aria-hidden="true">
                  <defs>
                    <linearGradient id="gP" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#2dd4bf" stopOpacity="0.4" />
                      <stop offset="100%" stopColor="#2dd4bf" stopOpacity="0" />
                    </linearGradient>
                  </defs>
                  <polygon points={sparkPrice.area} fill="url(#gP)" />
                  <polyline points={sparkPrice.line} fill="none" stroke="#2dd4bf" strokeWidth="2" />
                </svg>
              </div>
              <small>
                {spreadInfo ? `${spreadInfo.count} × 15 min` : "92 / 96 / 100 Intervalle"}
              </small>
            </div>
          </section>

          {ra && rb && ra.snapshot_id !== rb.snapshot_id && (
            <div className="dk-error" role="status">
              {t.resMismatch}
            </div>
          )}

          {/* Row 3: Wide Dual-Axis ECharts Dispatch Chart + Right Configuration Panel */}
          <div className="dk-workbench">
            <section className="dk-card dk-chart-card" id="fahrplan">
              <div className="dk-card-head">
                <div>
                  <h2>{t.refScheduleTitle}</h2>
                  <div className="dk-legend">
                    <span>
                      <i className="ld-charge" /> {t.refChargeLegend}
                    </span>
                    <span>
                      <i className="ld-discharge" /> {t.refDischargeLegend}
                    </span>
                    <span>
                      <i className="ld-price" /> {t.refPriceLegend}
                    </span>
                  </div>
                </div>
                <div className="dk-chart-tools">
                  <select
                    aria-label={t.refScheduleTitle}
                    value={chartSlot}
                    onChange={(e) => setChartSlot(e.target.value as "a" | "b" | "both")}
                  >
                    <option value="a">{t.resA}</option>
                    {rb?.result && <option value="b">{t.resB}</option>}
                    {ra?.result && rb?.result && ra.snapshot_id === rb.snapshot_id && (
                      <option value="both">{t.refViewBoth}</option>
                    )}
                  </select>
                  <button
                    type="button"
                    className="dk-btn-ghost"
                    aria-label={t.chartShowTable}
                    aria-pressed={showTableExpanded}
                    onClick={() => setShowTableExpanded((prev) => !prev)}
                  >
                    {showTableExpanded ? "✕" : "⤢"}
                  </button>
                </div>
              </div>

              {activeChartRun?.result ? (
                <>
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
                  <div className="dk-interval-bar">
                    <input
                      type="range"
                      aria-label={t.chartSliderLabel}
                      aria-valuetext={one ? formatClock(one.time, lang) : ""}
                      min="0"
                      max={activeChartRun.result.intervals.length - 1}
                      value={selected}
                      onChange={(e) => setSelected(Number(e.target.value))}
                    />
                    <div className="dk-interval-stats">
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
                  </div>

                  {showTableExpanded && (
                    <div className="table-wrap dk-table-wrap" tabIndex={0} role="region" aria-label={t.chartShowTable}>
                      <table className="dk-table">
                        <thead>
                          <tr>
                            <th>Zeit</th>
                            <th>Preis €/MWh</th>
                            <th>A Laden kW</th>
                            <th>A Entladen kW</th>
                            <th>A Ende kWh</th>
                            <th>A Marge €</th>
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
                  )}
                </>
              ) : (
                <div className="dk-empty">
                  <b>{t.chartEmptyTitle}</b>
                  <p>{t.chartEmptyDesc}</p>
                </div>
              )}
            </section>

            <section className="dk-card dk-config-card">
              <div className="dk-card-head">
                <h2>{t.refConfigTitle}</h2>
                <button
                  type="button"
                  className="dk-icon-btn"
                  aria-label={t.refResetBtn}
                  title={t.refResetBtn}
                  onClick={resetConfig}
                >
                  ↻
                </button>
              </div>

              <label className="dk-field">
                {t.cfgAsset}
                <select
                  value={assetId || catalog?.assets[0]?.id || ""}
                  onChange={(e) => setAssetId(e.target.value)}
                >
                  {catalog?.assets.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name} · 100 kWh
                    </option>
                  ))}
                </select>
              </label>

              <label className="dk-field">
                {t.refZoneLabel}
                <select
                  value={snapshotId || catalog?.snapshots[0]?.id || ""}
                  onChange={(e) => setSnapshotId(e.target.value)}
                >
                  {catalog?.snapshots.map((x) => (
                    <option key={x.id} value={x.id}>
                      DE-LU · {x.day} ({x.label.includes("SMARD") ? "SMARD" : t.entSynthetic})
                    </option>
                  ))}
                </select>
              </label>

              <label className="dk-field">
                {t.entPriceSource}
                <select
                  value={priceSource}
                  onChange={(e) => handlePriceSourceChange(e.target.value as "synthetic" | "smard")}
                >
                  <option value="synthetic">{t.entSynthetic}</option>
                  <option value="smard">{t.entSmardFeed}</option>
                </select>
              </label>

              {priceSource === "smard" && (
                <div className="dk-smard-box">
                  <input
                    type="date"
                    aria-label={t.smardOverline}
                    value={smardDay}
                    onChange={(e) => setSmardDay(e.target.value)}
                  />
                  <button
                    type="button"
                    className="dk-btn-ghost"
                    disabled={smardBusy}
                    onClick={() => void loadSmard()}
                  >
                    {smardBusy ? t.smardLoading : t.smardBtn}
                  </button>
                  {smardStatus && <span className="dk-smard-note">{smardStatus}</span>}
                </div>
              )}

              <div className="dk-reserve-head">
                <label htmlFor="reserve">{t.cfgReserve}</label>
                <div className="dk-reserve-box">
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
                className="dk-cyan-range"
                type="range"
                aria-label={t.cfgReserve + " Slider"}
                min="10"
                max="50"
                step="1"
                value={Math.min(50, Math.max(10, Number(reserve) || 10))}
                onChange={(e) => setReserve(e.target.value)}
              />
              <div className="dk-range-bounds">
                <span>10 %</span>
                <span>50 %</span>
              </div>

              <label className="dk-field">
                {t.refTargetLabel}
                <select
                  value={targetSlot}
                  onChange={(e) => setTargetSlot(e.target.value as "a" | "b")}
                >
                  <option value="a">{t.resA}</option>
                  <option value="b">{t.resB}</option>
                </select>
              </label>

              <button className="dk-primary-btn" onClick={run} disabled={busy || !catalog}>
                {busy ? t.cfgStarting : t.cfgSubmit}
              </button>
            </section>
          </div>

          {/* Row 4: Bottom Split — Runs History Table + Margin Breakdown Donut */}
          <div className="dk-bottom-grid">
            <section className="dk-card dk-history-card" id="historie">
              <div className="dk-card-head">
                <h2>{t.histTitle}</h2>
                {runs.length > 4 && (
                  <button
                    type="button"
                    className="dk-btn-ghost"
                    onClick={() => setShowAllRuns((prev) => !prev)}
                  >
                    {showAllRuns
                      ? lang === "en"
                        ? "Latest 4"
                        : "Letzte 4"
                      : lang === "en"
                        ? `All ${runs.length}`
                        : `Alle ${runs.length}`}
                  </button>
                )}
              </div>

              {runs.length ? (
                <div className="table-wrap" tabIndex={0} role="region" aria-label={t.histTitle}>
                  <table className="dk-table">
                    <thead>
                      <tr>
                        <th>{lang === "en" ? "ID" : "Kennung"}</th>
                        <th>{t.cfgDay}</th>
                        <th>Reserve</th>
                        <th>Status</th>
                        <th>{lang === "en" ? "Margin" : "Marge"}</th>
                        <th>{t.entExportCol}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(showAllRuns ? runs : runs.slice(0, 4)).map((r) => (
                        <tr key={r.id}>
                          <td className="mono">{r.id.slice(0, 8)}</td>
                          <td>{lookupDay(r.snapshot_id)}</td>
                          <td>{formatNumber(Number(r.reserve_soc) * 100, lang)} %</td>
                          <td>
                            <span className={"dk-badge " + r.status}>{r.status}</span>
                          </td>
                          <td className="dk-num-strong">{r.result ? formatMoney(r.result.margin_eur, lang) : "—"}</td>
                          <td className="dk-export-cell">
                            {r.status === "succeeded" && (
                              <>
                                <a href={"/v1/runs/" + r.id + "/export/csv"}>CSV</a>
                                <a href={"/v1/runs/" + r.id + "/export/pdf"}>PDF</a>
                                <button
                                  type="button"
                                  className="dk-icon-mini"
                                  onClick={() => void rerun(r.id)}
                                  title={t.rerunBtn}
                                >
                                  ↻
                                </button>
                              </>
                            )}
                            {["queued", "running"].includes(r.status) && (
                              <button
                                type="button"
                                className="dk-btn-ghost"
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
                </div>
              ) : (
                <p className="dk-muted-note">{t.histEmpty}</p>
              )}
            </section>

            <section className="dk-card dk-mix-card">
              <div className="dk-card-head">
                <div>
                  <h2>{t.dkMixTitle}</h2>
                  <p className="dk-mix-sub">{t.dkMixSub}</p>
                </div>
                <span className="dk-tag tag-teal">EUR</span>
              </div>

              {mixBreakdown ? (
                <div className="dk-mix-body">
                  <svg className="dk-donut" width="118" height="118" viewBox="0 0 120 120" aria-hidden="true">
                    <circle cx="60" cy="60" r="44" fill="none" stroke="#1d2736" strokeWidth="14" />
                    <circle
                      cx="60"
                      cy="60"
                      r="44"
                      fill="none"
                      stroke="#2dd4bf"
                      strokeWidth="14"
                      strokeDasharray={`${(mixBreakdown.salesPct / 100) * 276.46} 276.46`}
                      transform="rotate(-90 60 60)"
                    />
                    <circle
                      cx="60"
                      cy="60"
                      r="44"
                      fill="none"
                      stroke="#60a5fa"
                      strokeWidth="14"
                      strokeDasharray={`${(mixBreakdown.purchasePct / 100) * 276.46} 276.46`}
                      strokeDashoffset={`${-((mixBreakdown.salesPct / 100) * 276.46)}`}
                      transform="rotate(-90 60 60)"
                    />
                    <circle
                      cx="60"
                      cy="60"
                      r="44"
                      fill="none"
                      stroke="#facc15"
                      strokeWidth="14"
                      strokeDasharray={`${(mixBreakdown.degradPct / 100) * 276.46} 276.46`}
                      strokeDashoffset={`${-(((mixBreakdown.salesPct + mixBreakdown.purchasePct) / 100) * 276.46)}`}
                      transform="rotate(-90 60 60)"
                    />
                    <text x="60" y="57" textAnchor="middle" fill="#f8fafc" fontSize="14" fontWeight="800">
                      {formatMoney(mixBreakdown.margin, lang)}
                    </text>
                    <text x="60" y="73" textAnchor="middle" fill="#a8b8cc" fontSize="9" fontWeight="600">
                      {t.dkNetMargin}
                    </text>
                  </svg>

                  <div className="dk-mix-list">
                    <div>
                      <span>
                        <i className="mx-dot mx-sales" /> {t.dkSales}
                      </span>
                      <b>{formatMoney(mixBreakdown.sales, lang)}</b>
                    </div>
                    <div>
                      <span>
                        <i className="mx-dot mx-buy" /> {t.dkPurchase}
                      </span>
                      <b>{formatMoney(mixBreakdown.purchase, lang)}</b>
                    </div>
                    <div>
                      <span>
                        <i className="mx-dot mx-deg" /> {t.dkDegrad}
                      </span>
                      <b>{formatMoney(mixBreakdown.degrad, lang)}</b>
                    </div>
                  </div>
                </div>
              ) : (
                <p className="dk-muted-note">{t.chartEmptyDesc}</p>
              )}
            </section>
          </div>

          <footer className="dk-footer">
            <span>{t.footerLeft}</span>
            <span>{t.footerRight}</span>
          </footer>
        </main>
      </div>
    </div>
  );
}
