"use client";

import { useCallback, useEffect, useState } from "react";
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

export default function Home() {
  const [lang, setLang] = useState<Lang>("de");
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [reserve, setReserve] = useState("10");
  const [assetId, setAssetId] = useState("");
  const [snapshotId, setSnapshotId] = useState("");
  const [selected, setSelected] = useState(0);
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
    setA(localStorage.getItem("sw-a") ?? "");
    setB(localStorage.getItem("sw-b") ?? "");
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
  }, [a]);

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
          setError(e.message);
        }
      });
    return () => {
      active = false;
    };
  }, [a, b, ra?.status, rb?.status, ra?.snapshot_id, rb?.snapshot_id]);

  const one = ra?.result?.intervals[selected];
  const two = ra?.snapshot_id === rb?.snapshot_id ? rb?.result?.intervals[selected] : undefined;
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
      if (!a) {
        setA(response.id);
        localStorage.setItem("sw-a", response.id);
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

  return (
    <div className="app">
      <aside>
        <div className="brand">
          <span className="mark">S</span>
          <span>
            Speicher<span className="brand-light">Werk</span>
            <small>{t.brandSub}</small>
          </span>
        </div>
        <div className="side-label">{t.sideLabel}</div>
        <nav aria-label={t.sideLabel}>
          <a className="active" href="#vergleich">
            ◫ <span>{t.navCompare}</span>
          </a>
          <a href="#fahrplan">
            ▥ <span>{t.navSchedule}</span>
          </a>
          <a href="#historie">
            ◷ <span>{t.navHistory}</span>
          </a>
        </nav>
        <div className="side-foot">
          <span className="dot" /> {t.localEnv}
          <small>{t.localStage}</small>
        </div>
      </aside>
      <main id="vergleich">
        <header>
          <div className="crumb">
            {t.crumb[0]} <span>/</span> {t.crumb[1]} <span>/</span> {t.crumb[2]}
          </div>
          <div className="header-actions">
            <a href="/workspace">{t.workspaceLink} ↗</a>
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
            <span className="env">
              <i />{" "}
              {!authSession
                ? t.authCheckingBadge
                : authSession.authenticated
                  ? t.authSignedIn
                  : t.localBadge}
            </span>
          </div>
        </header>

        <section className="hero">
          <div>
            <div className="eyebrow">
              <span /> {t.heroEyebrow}
            </div>
            <h1>
              {t.heroTitlePre}
              <em>{t.heroTitleEm}</em>
            </h1>
            <p>{t.heroDesc}</p>
          </div>
          <div className="hero-id">
            01 <span>{t.heroStepLabel}</span>
          </div>
        </section>

        <div className="notice">
          <b>
            {!authSession
              ? t.authCheckingLead
              : authSession.authenticated
                ? t.authNoticeLead
                : t.noticeLead}
          </b>
          <span>
            {!authSession ? " " : authSession.authenticated ? t.authNoticeText : t.noticeText}
          </span>
          <a href="/workspace" style={{ color: "#194a38", fontWeight: 700 }}>
            {t.workspaceLink} ↗
          </a>
        </div>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}

        <section className="panel simulator" aria-label={t.simTitle}>
          <div className="section-top">
            <div>
              <div className="overline">{t.simOverline}</div>
              <h2>{t.simTitle}</h2>
            </div>
            <span className="badge soft">
              {activeStatus === "current"
                ? t.simCurrent
                : activeStatus === "stale"
                  ? t.simStale
                  : activeStatus === "historical"
                    ? "REPLAY"
                    : t.simOffline}
            </span>
          </div>
          <p>{t.simDesc}</p>
          {activeStatus === "offline" && (
            <div className="notice" role="status">
              {t.simDisconnectBanner}
            </div>
          )}
          <div className="interval-detail">
            <div>
              <small>{t.simSoc}</small>
              <strong>
                {activeSample ? formatNumber(activeSample.soc_percent, lang) + " %" : "—"}
              </strong>
            </div>
            <div>
              <small>{t.simPower}</small>
              <strong>
                {activeSample ? formatNumber(activeSample.power_kw, lang) + " kW" : "—"}
              </strong>
            </div>
            <div>
              <small>{t.simTimestamp}</small>
              <strong>{activeSample ? formatClock(activeSample.timestamp, lang) : "—"}</strong>
            </div>
            <div>
              <small>{activeSample?.voltage_v ? t.simVoltage : t.simQuality}</small>
              <strong>
                {activeSample?.voltage_v
                  ? `${formatNumber(activeSample.voltage_v, lang)} V · ${formatNumber(activeSample.current_a ?? 0, lang)} A`
                  : (activeSample?.quality ?? activeStatus)}
              </strong>
            </div>
          </div>
          <div className="sim-controls">
            <button type="button" onClick={() => setSimPaused((p) => !p)}>
              {simPaused ? t.simResume : t.simPause}
            </button>
            <button type="button" onClick={() => void pollTelemetry()}>
              {t.simStep}
            </button>
            <label className="sim-inline-label">
              <span>{t.simSpeed}</span>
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
            <label className="sim-inline-label">
              <span>{t.simSourceFilter}</span>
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
            </label>
          </div>
          {historySamples.length > 1 && (
            <div className="sim-history">
              <label style={{ margin: 0 }} htmlFor="sim-history-range">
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
                  className="small-button"
                  onClick={() => setSimHistoryIdx(null)}
                >
                  {t.simLiveBtn}
                </button>
              )}
            </div>
          )}
        </section>

        <div className="workspace">
          <section className="panel form-panel">
            <div className="section-top">
              <div>
                <div className="overline">{t.cfgOverline}</div>
                <h2>{t.cfgTitle}</h2>
              </div>
              <span className="badge">MILP</span>
            </div>
            <p>{t.cfgDesc}</p>
            <label>
              {t.cfgAsset} <span>{t.cfgExample}</span>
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
            <label>
              {t.cfgDay} <span>DE–LU</span>
              <select
                value={snapshotId || catalog?.snapshots[0]?.id || ""}
                onChange={(e) => setSnapshotId(e.target.value)}
              >
                {catalog?.snapshots.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.day} · {x.label}
                  </option>
                ))}
              </select>
            </label>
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
            {smardStatus && <div className="field-note">{smardStatus}</div>}
            <label htmlFor="reserve">
              {t.cfgReserve} <span>{t.cfgPercent}</span>
            </label>
            <div className="input-wrap">
              <input
                id="reserve"
                type="number"
                min="10"
                max="50"
                step="1"
                value={reserve}
                onChange={(e) => setReserve(e.target.value)}
              />
              <strong>%</strong>
            </div>
            <div className="field-note">{t.cfgHint}</div>
            <button onClick={run} disabled={busy || !catalog}>
              {busy ? t.cfgStarting : t.cfgSubmit} <span>↗</span>
            </button>
            <div className="mini-note">◌ &nbsp; {t.cfgBgNote}</div>
          </section>

          <section className="panel result-panel">
            <div className="section-top">
              <div>
                <div className="overline">{t.resOverline}</div>
                <h2>{t.resTitle}</h2>
              </div>
              <span className="badge soft">{t.resBadge}</span>
            </div>
            <p>{t.resDesc}</p>
            <div className="select-row">
              {(
                [
                  [a, setA, t.resA, "sw-a"],
                  [b, setB, t.resB, "sw-b"],
                ] as const
              ).map(([value, setter, label, key]) => (
                <label key={key}>
                  {label}
                  <select
                    value={value}
                    onChange={(e) => {
                      setter(e.target.value);
                      localStorage.setItem(key, e.target.value);
                    }}
                  >
                    <option value="">{t.resSelect}</option>
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {formatNumber(Number(r.reserve_soc) * 100, lang)} % · {r.status} ·{" "}
                        {r.id.slice(0, 6)}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
            {ra && rb && ra.snapshot_id !== rb.snapshot_id && (
              <div className="error" role="status">
                {t.resMismatch}
              </div>
            )}
            <div className="metrics">
              <div>
                <small>{t.resA.toUpperCase()}</small>
                <strong>{ra?.result ? formatMoney(ra.result.margin_eur, lang) : "—"}</strong>
                <span>
                  {ra
                    ? formatNumber(Number(ra.reserve_soc) * 100, lang) + t.resReserveSuffix
                    : t.resNoSelection}
                </span>
              </div>
              <div>
                <small>{t.resB.toUpperCase()}</small>
                <strong>{rb?.result ? formatMoney(rb.result.margin_eur, lang) : "—"}</strong>
                <span>
                  {rb
                    ? formatNumber(Number(rb.reserve_soc) * 100, lang) + t.resReserveSuffix
                    : t.resNoSelection}
                </span>
              </div>
              <div className="delta">
                <small>{t.resDelta}</small>
                <strong>{difference !== null ? formatMoney(difference, lang) : "—"}</strong>
                <span>{t.resSimMargin}</span>
              </div>
            </div>
            <div className="method">
              <b>{t.resMethodTitle}</b>
              <br />
              {t.resMethodBody}
            </div>
          </section>
        </div>

        <section className="panel chart-panel" id="fahrplan">
          <div className="section-top">
            <div>
              <div className="overline">{t.chartOverline}</div>
              <h2>{t.chartTitle}</h2>
              <p>{t.chartDesc}</p>
            </div>
            <span className="badge soft">{t.chartIntervalBadge}</span>
          </div>
          {ra?.result ? (
            <>
              <DispatchCharts
                timestamps={ra.result.intervals.map((v) => v.time)}
                selected={selected}
                onSelect={setSelected}
                lang={lang}
                panels={[
                  {
                    key: "price",
                    title: t.chartPrice,
                    unit: "€/MWh",
                    valuesA: ra.result.intervals.map((v) => Number(v.price_eur_mwh)),
                  },
                  {
                    key: "power",
                    title: t.chartPower,
                    unit: "kW",
                    step: true,
                    valuesA: ra.result.intervals.map(
                      (v) => Number(v.discharge_kw) - Number(v.charge_kw),
                    ),
                    valuesB:
                      ra.snapshot_id === rb?.snapshot_id
                        ? rb?.result?.intervals.map(
                            (v) => Number(v.discharge_kw) - Number(v.charge_kw),
                          )
                        : undefined,
                  },
                  {
                    key: "energy",
                    title: t.chartEnergy,
                    unit: "kWh",
                    valuesA: ra.result.intervals.map((v) => Number(v.end_kwh)),
                    valuesB:
                      ra.snapshot_id === rb?.snapshot_id
                        ? rb?.result?.intervals.map((v) => Number(v.end_kwh))
                        : undefined,
                  },
                ]}
              />
              <div className="timeline" aria-hidden="true">
                {ra.result.intervals.map((v, i) => (
                  <span
                    key={v.time}
                    className={"bar " + (i === selected ? "chosen" : "")}
                    style={{
                      height:
                        Math.max(
                          6,
                          Math.min(100, Math.abs(Number(v.discharge_kw) - Number(v.charge_kw))),
                        ) + "%",
                    }}
                  />
                ))}
              </div>
              <input
                className="interval-slider"
                type="range"
                aria-label={t.chartSliderLabel}
                aria-valuetext={one ? formatClock(one.time, lang) : ""}
                min="0"
                max={ra.result.intervals.length - 1}
                value={selected}
                onChange={(e) => setSelected(Number(e.target.value))}
              />
              <div className="axis">
                {[0, 0.25, 0.5, 0.75, 1].map((f) => (
                  <span key={f}>
                    {formatClock(
                      ra.result!.intervals[
                        Math.min(
                          ra.result!.intervals.length - 1,
                          Math.floor(f * ra.result!.intervals.length),
                        )
                      ].time,
                      lang,
                    )}
                  </span>
                ))}
              </div>
              <div className="interval-detail">
                <div>
                  <small>{t.chartIntervalSel}</small>
                  <strong>{one ? formatClock(one.time, lang) : "—"}</strong>
                </div>
                <div>
                  <small>STROMPREIS / PRICE</small>
                  <strong>{one ? formatNumber(one.price_eur_mwh, lang) + " €/MWh" : "—"}</strong>
                </div>
                <div>
                  <small>{t.chartEnergyA}</small>
                  <strong>{one ? formatNumber(one.end_kwh, lang) + " kWh" : "—"}</strong>
                </div>
                <div>
                  <small>{t.chartEnergyB}</small>
                  <strong>{two ? formatNumber(two.end_kwh, lang) + " kWh" : "—"}</strong>
                </div>
              </div>
              <details>
                <summary>{t.chartShowTable}</summary>
                <div className="table-wrap" tabIndex={0} role="region" aria-label={t.chartShowTable}>
                  <table>
                    <thead>
                      <tr>
                        <th>Zeit</th>
                        <th>Preis €/MWh</th>
                        <th>A Laden kW</th>
                        <th>A Entladen kW</th>
                        <th>A Anfang kWh</th>
                        <th>A Ende kWh</th>
                        <th>A Marge €</th>
                        <th>B Laden kW</th>
                        <th>B Entladen kW</th>
                        <th>B Anfang kWh</th>
                        <th>B Ende kWh</th>
                        <th>B Marge €</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ra.result.intervals.map((row, i) => (
                        <tr key={row.time}>
                          <td>{formatClock(row.time, lang)}</td>
                          <td>{formatNumber(row.price_eur_mwh, lang)}</td>
                          <td>{formatNumber(row.charge_kw, lang)}</td>
                          <td>{formatNumber(row.discharge_kw, lang)}</td>
                          <td>{formatNumber(row.start_kwh, lang)}</td>
                          <td>{formatNumber(row.end_kwh, lang)}</td>
                          <td>{formatMoney(row.margin_eur, lang)}</td>
                          <td>
                            {ra.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                              ? formatNumber(rb.result.intervals[i].charge_kw, lang)
                              : "—"}
                          </td>
                          <td>
                            {ra.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                              ? formatNumber(rb.result.intervals[i].discharge_kw, lang)
                              : "—"}
                          </td>
                          <td>
                            {ra.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                              ? formatNumber(rb.result.intervals[i].start_kwh, lang)
                              : "—"}
                          </td>
                          <td>
                            {ra.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                              ? formatNumber(rb.result.intervals[i].end_kwh, lang)
                              : "—"}
                          </td>
                          <td>
                            {ra.snapshot_id === rb?.snapshot_id && rb?.result?.intervals[i]
                              ? formatMoney(rb.result.intervals[i].margin_eur, lang)
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            </>
          ) : (
            <div className="empty">
              <span>▥</span>
              <b>{t.chartEmptyTitle}</b>
              <p>{t.chartEmptyDesc}</p>
            </div>
          )}
        </section>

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
                  {runs.map((r) => (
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
