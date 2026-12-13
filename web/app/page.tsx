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
    <div className="ent-shell">
      <aside className="ent-sidebar">
        <a className="ent-brand" href="#vergleich">
          <svg width="24" height="18" viewBox="0 0 24 18" aria-hidden="true">
            <path d="M2 16L8 2h3L5 16H2zm7 0L15 2h3l-6 14H9zm7 0l6-14h2l-6 14h-2z" fill="#1a56db" />
          </svg>
          <span>SpeicherWerk</span>
        </a>

        <div className="ent-nav-group">
          <div className="ent-nav-heading">{t.entNavAnalysis}</div>
          <nav className="ent-nav" aria-label={t.entNavAnalysis}>
            <a className="active" href="#vergleich">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                <path d="M4 20V10m6 10V4m6 16v-7m4 7v-4" />
              </svg>
              <span>{t.navCompare}</span>
            </a>
            <a href="#fahrplan">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <rect x="3" y="4" width="18" height="17" rx="2" />
                <path d="M8 2v4M16 2v4M3 10h18" />
              </svg>
              <span>{t.navSchedule}</span>
            </a>
            <a href="#historie">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <rect x="4" y="3" width="16" height="18" rx="2" />
                <path d="M8 7h8M8 12h2M14 12h2M8 16h2M14 16h2" />
              </svg>
              <span>{t.navHistory}</span>
            </a>
          </nav>
        </div>

        <div className="ent-nav-group ent-nav-divider">
          <div className="ent-nav-heading">{t.entNavAssets}</div>
          <nav className="ent-nav" aria-label={t.entNavAssets}>
            <a href="/workspace">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <rect x="3" y="7" width="18" height="12" rx="2" />
                <path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
              </svg>
              <span>{t.entAssetMenu}</span>
            </a>
          </nav>
        </div>

        <div className="ent-sidebar-foot">
          <button
            type="button"
            className="ent-foot-link"
            onClick={() => setShowMethodInfo((prev) => !prev)}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M9.5 9.5a2.5 2.5 0 1 1 3.7 2.2c-.8.4-1.2.9-1.2 1.8M12 17h.01" />
            </svg>
            <span>{t.entHelp}</span>
          </button>
          <a className="ent-foot-link" href="/workspace">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
            </svg>
            <span>{t.entSettings}</span>
          </a>
          <div className="ent-account-row">
            <a className="ent-account-link" href="/workspace">
              <strong>SW</strong>
              <span>{authSession?.authenticated ? t.workspaceLink : t.entDemoAccount}</span>
            </a>
          </div>
        </div>
      </aside>

      <div className="ent-content">
        <header className="ent-topbar">
          <div className="ent-topbar-left">
            <span className="ent-menu-glyph" aria-hidden="true">
              ≡
            </span>
            <div className="ent-crumb">
              <span>{t.entNavAnalysis}</span>
              <i>/</i>
              <b>{t.navCompare}</b>
            </div>
          </div>
          <div className="ent-topbar-right">
            <span className="ent-mode-pill">
              <i className={authSession?.authenticated ? "dot-on" : "dot-demo"} />
              {!authSession
                ? t.authCheckingBadge
                : authSession.authenticated
                  ? t.authSignedIn
                  : t.entDemoMode}
            </span>
            {authSession?.authenticated && (
              <>
                <span className="ent-sandbox-tag">{t.authNoticeLead}</span>
                <button type="button" className="ent-btn-outline-sm" onClick={() => void handleLogout()}>
                  {t.authSignOut}
                </button>
              </>
            )}
            {!authSession?.authenticated && authSession?.login_available && (
              <a className="ent-link-inline" href="/auth/login">
                {t.authSignIn}
              </a>
            )}
            <span className="ent-vsep" aria-hidden="true" />
            <div className="ent-lang-group" role="group" aria-label="Language">
              <button type="button" aria-pressed={lang === "de"} onClick={() => setLang("de")}>
                DE
              </button>
              <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>
                EN
              </button>
            </div>
          </div>
        </header>

        <main className="ent-main" id="vergleich">
          <section className="ent-title-row">
            <h1>{t.refTitle}</h1>
            <div className="ent-title-actions">
              <span className="ent-outline-pill">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <rect x="3" y="4" width="18" height="17" rx="2" />
                  <path d="M8 2v4M16 2v4M3 10h18" />
                </svg>
                {selectedSnapshot ? formatDayPill(selectedSnapshot.day, lang) : formatDayPill(smardDay, lang)}
              </span>
              {ra?.status === "succeeded" ? (
                <a className="ent-outline-btn" href={`/v1/runs/${ra.id}/export/pdf`}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                    <path d="M12 3v12m0 0l-4-4m4 4l4-4M4 20h16" />
                  </svg>
                  {t.refExportBtn}
                </a>
              ) : (
                <a className="ent-outline-btn" href="#historie">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                    <path d="M12 3v12m0 0l-4-4m4 4l4-4M4 20h16" />
                  </svg>
                  {t.refExportBtn}
                </a>
              )}
            </div>
          </section>

          {error && (
            <div className="error" role="alert" style={{ marginBottom: 14 }}>
              {error}
            </div>
          )}

          <section className="ent-telemetry-bar" aria-label={t.refVirtTitle}>
            <div className="ent-tel-cell ent-tel-asset">
              <svg width="20" height="24" viewBox="0 0 20 24" fill="none" stroke="#334155" strokeWidth="1.7" aria-hidden="true">
                <rect x="3" y="5" width="14" height="17" rx="2" />
                <path d="M7 2h6v3H7z" />
              </svg>
              <div>
                <strong>{activeAsset ? activeAsset.name : "BESS-01"}</strong>
                <span>100 kWh · 100 kW</span>
              </div>
            </div>

            <div className="ent-tel-cell ent-tel-soc">
              <small>{t.refSocTitle}</small>
              <div className="ent-soc-row">
                <strong>{activeSample ? `${formatNumber(activeSample.soc_percent, lang)} %` : "—"}</strong>
                <div className="ent-progress-track" aria-hidden="true">
                  <div className="ent-progress-fill" style={{ width: `${socNum}%` }} />
                </div>
              </div>
            </div>

            <div className="ent-tel-cell">
              <small>{t.refPowerTitle}</small>
              <strong>{activeSample ? `${formatNumber(activeSample.power_kw, lang)} kW` : "—"}</strong>
            </div>

            <div className="ent-tel-cell">
              <small>{t.refTimeTitle}</small>
              <strong>{activeSample ? formatClock(activeSample.timestamp, lang) : "—"}</strong>
              {activeSample?.voltage_v && (
                <span className="ent-hw-sub">
                  {formatNumber(activeSample.voltage_v, lang)} V ·{" "}
                  {formatNumber(activeSample.current_a ?? 0, lang)} A
                </span>
              )}
            </div>

            <div className="ent-tel-cell ent-tel-status">
              <span className="ent-status-text">
                <i className={"ent-sdot " + activeStatus} />
                {activeStatus === "current" ? t.entOnline : t.entOffline}
              </span>
              <select
                className="ent-source-select"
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
                className="ent-sq-btn"
                aria-label={simPaused ? t.simResume : t.simPause}
                title={simPaused ? t.simResume : t.simPause}
                onClick={() => setSimPaused((p) => !p)}
              >
                {simPaused ? "▶" : "⏸"}
              </button>
              <button
                type="button"
                className="ent-sq-btn"
                aria-label={t.refTelemetryMore}
                aria-expanded={showTelemetryMore}
                title={t.refTelemetryMore}
                onClick={() => setShowTelemetryMore((prev) => !prev)}
              >
                •••
              </button>
            </div>
          </section>

          {showTelemetryMore && (
            <div className="ent-tel-drawer">
              <span>{t.simDesc}</span>
              <button type="button" className="ent-btn-outline-sm" onClick={() => void pollTelemetry()}>
                {t.simStep}
              </button>
              <label className="ent-inline-lbl">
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
                <div className="ent-scrubber">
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
                    <button
                      type="button"
                      className="ent-btn-outline-sm"
                      onClick={() => setSimHistoryIdx(null)}
                    >
                      {t.simLiveBtn}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="ent-workbench">
            <div className="ent-left-pane">
              <section className="ent-margin-block">
                <div className="ent-section-head">
                  <h2>{t.entSimMarginTitle}</h2>
                  <button
                    type="button"
                    className="ent-info-btn"
                    aria-label={t.resMethodTitle}
                    aria-expanded={showMethodInfo}
                    onClick={() => setShowMethodInfo((prev) => !prev)}
                  >
                    i
                  </button>
                </div>
                {showMethodInfo && <p className="ent-method-note">{t.resMethodBody}</p>}
                {ra && rb && ra.snapshot_id !== rb.snapshot_id && (
                  <div className="error" role="status" style={{ marginBottom: 10 }}>
                    {t.resMismatch}
                  </div>
                )}

                <div className="ent-kpi-strip">
                  <div className="ent-kpi-col">
                    <div className="ent-kpi-label-row">
                      <select
                        className="ent-kpi-select"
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
                            {t.resA} · {formatNumber(Number(r.reserve_soc) * 100, lang)} % Reserve
                          </option>
                        ))}
                      </select>
                    </div>
                    <strong className="ent-kpi-num">
                      {ra?.result ? formatMoney(ra.result.margin_eur, lang) : "—"}
                    </strong>
                  </div>

                  <div className="ent-kpi-col ent-kpi-bordered">
                    <div className="ent-kpi-label-row">
                      <select
                        className="ent-kpi-select"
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
                            {t.resB} · {formatNumber(Number(r.reserve_soc) * 100, lang)} % Reserve
                          </option>
                        ))}
                      </select>
                    </div>
                    <strong className="ent-kpi-num">
                      {rb?.result ? formatMoney(rb.result.margin_eur, lang) : "—"}
                    </strong>
                  </div>

                  <div className="ent-kpi-col ent-kpi-bordered">
                    <div className="ent-kpi-label-static">{t.entDiffLabel}</div>
                    <div className="ent-diff-line">
                      <strong className="ent-kpi-num">
                        {difference !== null ? formatMoney(difference, lang) : "—"}
                      </strong>
                      {diffPercent !== null && (
                        <span className="ent-diff-pct">{formatNumber(diffPercent, lang)} %</span>
                      )}
                    </div>
                  </div>
                </div>
              </section>

              <section className="ent-chart-block" id="fahrplan">
                <div className="ent-chart-head">
                  <div>
                    <h2>{t.refScheduleTitle}</h2>
                    <div className="ent-legend">
                      <span>
                        <i className="el-charge" /> {t.refChargeLegend}
                      </span>
                      <span>
                        <i className="el-discharge" /> {t.refDischargeLegend}
                      </span>
                      <span>
                        <i className="el-price" /> {t.refPriceLegend}
                      </span>
                    </div>
                  </div>
                  <div className="ent-chart-actions">
                    <select
                      className="ent-mini-select"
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
                      className="ent-sq-btn"
                      aria-label={t.chartShowTable}
                      aria-pressed={showTableExpanded}
                      title={t.chartShowTable}
                      onClick={() => setShowTableExpanded((prev) => !prev)}
                    >
                      ⤢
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
                    <div className="ent-interval-foot">
                      <input
                        className="ent-range-sm"
                        type="range"
                        aria-label={t.chartSliderLabel}
                        aria-valuetext={one ? formatClock(one.time, lang) : ""}
                        min="0"
                        max={activeChartRun.result.intervals.length - 1}
                        value={selected}
                        onChange={(e) => setSelected(Number(e.target.value))}
                      />
                      <div className="ent-interval-readout">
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
                      <div className="table-wrap ent-interval-table" tabIndex={0} role="region" aria-label={t.chartShowTable}>
                        <table>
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
                  <div className="empty">
                    <b>{t.chartEmptyTitle}</b>
                    <p>{t.chartEmptyDesc}</p>
                  </div>
                )}
              </section>
            </div>

            <div className="ent-config-pane">
              <div className="ent-config-head">
                <h2>{t.refConfigTitle}</h2>
                <button
                  type="button"
                  className="ent-icon-plain"
                  aria-label={t.refResetBtn}
                  title={t.refResetBtn}
                  onClick={resetConfig}
                >
                  ↻
                </button>
              </div>

              <label className="ent-field">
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

              <label className="ent-field">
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

              <label className="ent-field">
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
                <div className="ent-smard-box">
                  <input
                    type="date"
                    aria-label={t.smardOverline}
                    value={smardDay}
                    onChange={(e) => setSmardDay(e.target.value)}
                  />
                  <button
                    type="button"
                    className="ent-btn-outline-sm"
                    disabled={smardBusy}
                    onClick={() => void loadSmard()}
                  >
                    {smardBusy ? t.smardLoading : t.smardBtn}
                  </button>
                  {smardStatus && <div className="ent-smard-note">{smardStatus}</div>}
                </div>
              )}

              <div className="ent-reserve-row">
                <label htmlFor="reserve">{t.cfgReserve}</label>
                <div className="ent-reserve-box">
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
                className="ent-blue-range"
                type="range"
                aria-label={t.cfgReserve + " Slider"}
                min="10"
                max="50"
                step="1"
                value={Math.min(50, Math.max(10, Number(reserve) || 10))}
                onChange={(e) => setReserve(e.target.value)}
              />
              <div className="ent-range-labels">
                <span>10 %</span>
                <span>50 %</span>
              </div>

              <label className="ent-field">
                {t.refTargetLabel}
                <select
                  value={targetSlot}
                  onChange={(e) => setTargetSlot(e.target.value as "a" | "b")}
                >
                  <option value="a">{t.resA}</option>
                  <option value="b">{t.resB}</option>
                </select>
              </label>

              <button className="ent-primary-btn" onClick={run} disabled={busy || !catalog}>
                {busy ? t.cfgStarting : t.cfgSubmit}
              </button>
            </div>
          </div>

          <section className="ent-history" id="historie">
            <div className="ent-history-head">
              <h2>{t.histTitle}</h2>
              {runs.length > 3 && (
                <button
                  type="button"
                  className="ent-btn-outline-sm"
                  onClick={() => setShowAllRuns((prev) => !prev)}
                >
                  {showAllRuns
                    ? lang === "en"
                      ? "Show latest 3"
                      : "Nur letzte 3"
                    : lang === "en"
                      ? `All ${runs.length} runs`
                      : `Alle ${runs.length} anzeigen`}
                </button>
              )}
            </div>
            {runs.length ? (
              <div className="table-wrap" tabIndex={0} role="region" aria-label={t.histTitle}>
                <table className="ent-table">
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
                    {(showAllRuns ? runs : runs.slice(0, 3)).map((r) => (
                      <tr key={r.id}>
                        <td className="mono">{r.id.slice(0, 8)}</td>
                        <td>{lookupDay(r.snapshot_id)}</td>
                        <td>{formatNumber(Number(r.reserve_soc) * 100, lang)} %</td>
                        <td>
                          {r.status === "succeeded" ? (
                            <span className="ent-status-ok">
                              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                                <circle cx="12" cy="12" r="9" />
                                <path d="M8.5 12.5l2.2 2.2 4.8-5.2" />
                              </svg>
                              {t.entCompleted}
                            </span>
                          ) : (
                            <span className={"status " + r.status}>{r.status}</span>
                          )}
                        </td>
                        <td>{r.result ? formatMoney(r.result.margin_eur, lang) : "—"}</td>
                        <td className="ent-export-cell">
                          {r.status === "succeeded" && (
                            <>
                              <a href={"/v1/runs/" + r.id + "/export/csv"}>CSV</a>
                              <a href={"/v1/runs/" + r.id + "/export/pdf"}>PDF</a>
                              <button
                                type="button"
                                className="ent-rerun-link"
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
              </div>
            ) : (
              <p>{t.histEmpty}</p>
            )}
          </section>

          <footer className="ent-footer">
            <span>{t.footerLeft}</span>
            <span>{t.footerRight}</span>
          </footer>
        </main>
      </div>
    </div>
  );
}
