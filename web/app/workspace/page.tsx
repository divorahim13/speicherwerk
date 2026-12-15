"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { performDemoLogin, performLogout, readCsrfCookie } from "../authClient";
import { COPY, formatMoney, type Lang } from "../i18n";

type Workspace = { id: string; name: string; role: string };
type Identity = {
  authenticated: boolean;
  login_available: boolean;
  demo_available?: boolean;
  demo_mode?: boolean;
  subject?: string;
  workspaces: Workspace[];
};
type Asset = { id: string; name: string; revision: number };
type Snapshot = { id: string; day: string; source: string; allow_export: boolean };
type Run = {
  id: string;
  status: string;
  reserve_soc: string;
  snapshot_id: string;
  margin_eur: string | null;
  message: string;
};
type Member = { issuer: string; subject: string; role: string; revoked_at: string | null };
type Backtest = {
  id: string;
  complete: boolean;
  failed_days?: number;
  total_margin_eur: string | null;
  days: { day: string; status: string; margin_eur: string | null; message?: string }[];
};
type Interval = {
  time: string;
  start_kwh: string;
  end_kwh: string;
  charge_kw: string;
  discharge_kw: string;
  price_eur_mwh: string;
  margin_eur: string;
};
type Compared = {
  a: { result: { intervals: Interval[] } };
  b: { result: { intervals: Interval[] } };
  difference_eur: string;
};

interface CsvPreviewSummary {
  rowCount: number;
  negativeCount: number;
  issues: string[];
}

function inspectCsvText(rawText: string): CsvPreviewSummary {
  const lines = rawText
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length === 0) {
    return { rowCount: 0, negativeCount: 0, issues: ["CSV is empty."] };
  }
  const issues: string[] = [];
  if (lines[0] !== "start_utc,end_utc,price_eur_mwh,market_zone") {
    issues.push("Line 1: expected header start_utc,end_utc,price_eur_mwh,market_zone");
  }
  let negativeCount = 0;
  for (let i = 1; i < lines.length; i += 1) {
    const lineNum = i + 1;
    const cols = lines[i].split(",");
    if (cols.length !== 4) {
      issues.push(`Line ${lineNum}: expected 4 columns.`);
      continue;
    }
    const [startUtc, endUtc, priceStr, zone] = cols;
    const startMs = Date.parse(startUtc);
    const endMs = Date.parse(endUtc);
    if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs - startMs !== 900_000) {
      issues.push(`Line ${lineNum}: timestamps must form a valid 15-min UTC interval.`);
    }
    const price = Number(priceStr);
    if (!Number.isFinite(price)) {
      issues.push(`Line ${lineNum}: invalid numeric price "${priceStr}".`);
    } else if (price < 0) {
      negativeCount += 1;
    }
    if (zone !== "DE-LU") {
      issues.push(`Line ${lineNum}: market_zone "${zone}" must be DE-LU.`);
    }
    if (issues.length >= 8) break;
  }
  const rowCount = Math.max(0, lines.length - 1);
  if (![92, 96, 100].includes(rowCount)) {
    issues.push(`Total intervals (${rowCount}) should match 92, 96, or 100 for Berlin market day.`);
  }
  return { rowCount, negativeCount, issues };
}

function pickConsecutiveSnapshotIds(snaps: Snapshot[]): string[] {
  if (snaps.length === 0) return [];
  const sorted = [...snaps].sort((a, b) => a.day.localeCompare(b.day));
  let best: string[] = [sorted[0].id];
  let current: string[] = [sorted[0].id];
  for (let i = 1; i < sorted.length; i += 1) {
    const prevMs = Date.parse(`${sorted[i - 1].day}T00:00:00Z`);
    const nextMs = Date.parse(`${sorted[i].day}T00:00:00Z`);
    if (nextMs - prevMs === 86_400_000) {
      current.push(sorted[i].id);
    } else if (nextMs !== prevMs) {
      current = [sorted[i].id];
    }
    if (current.length > best.length) best = [...current];
  }
  return best.slice(0, 31);
}

const defaults = {
  capacity_kwh: "100",
  charge_kw: "100",
  discharge_kw: "100",
  min_soc: "0.1",
  max_soc: "0.9",
  reserve_soc: "0.1",
  initial_soc: "0.5",
  charge_efficiency: "1",
  discharge_efficiency: "1",
  degradation_eur_mwh: "10",
};

async function call<T>(url: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.method && options.method !== "GET") {
    headers.set("x-csrf-token", decodeURIComponent(readCsrfCookie()));
  }
  const response = await fetch(url, {
    ...options,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(typeof data.detail === "string" ? data.detail : "Request failed");
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

export default function WorkspacePage() {
  const [lang, setLang] = useState<Lang>("de");
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [active, setActive] = useState("");
  const [assets, setAssets] = useState<Asset[]>([]);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [asset, setAsset] = useState("");
  const [snapshot, setSnapshot] = useState("");
  const [name, setName] = useState("");
  const [assetName, setAssetName] = useState("Standard-Speicher 100 kWh");
  const [showTeamSettings, setShowTeamSettings] = useState(false);
  const [quickRunning, setQuickRunning] = useState(false);
  const [demoBusy, setDemoBusy] = useState(false);
  const resultsRef = useRef<HTMLElement | null>(null);
  const autoCreateAttempted = useRef(false);
  const autoDemoAttempted = useRef(false);
  const [config, setConfig] = useState<Record<string, string>>(defaults);
  const [day, setDay] = useState("2026-12-13");
  const [file, setFile] = useState<File | null>(null);
  const [csvText, setCsvText] = useState("");
  const [allowExport, setAllowExport] = useState(false);
  const [reserve, setReserve] = useState("10");
  const [strategy, setStrategy] = useState("milp");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("viewer");
  const [inviteToken, setInviteToken] = useState("");
  const [acceptToken, setAcceptToken] = useState("");
  const [backtestIds, setBacktestIds] = useState<string[]>([]);
  const [backtests, setBacktests] = useState<Backtest[]>([]);
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");
  const [comparison, setComparison] = useState<Compared | null>(null);
  const [interval, setIntervalIndex] = useState(0);

  useEffect(() => {
    const saved = localStorage.getItem("sw-lang");
    if (saved === "de" || saved === "en") setLang(saved);
    if (new URLSearchParams(window.location.search).get("signed_out") === "1") {
      setMessage(COPY[saved === "en" ? "en" : "de"].wsSignedOutNotice);
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorage.setItem("sw-lang", lang);
  }, [lang]);

  const t = COPY[lang];
  const base = active ? "/v1/private/workspaces/" + encodeURIComponent(active) : "";
  const currentBase = useRef(base);
  currentBase.current = base;
  const role = identity?.workspaces.find((w) => w.id === active)?.role;

  const csvSummary = useMemo(() => (csvText ? inspectCsvText(csvText) : null), [csvText]);

  const loadIdentity = useCallback(async () => {
    const result = await call<Identity>("/auth/session");
    setIdentity(result);
    return result;
  }, []);

  const setIfChanged = <T,>(
    setter: React.Dispatch<React.SetStateAction<T>>,
    next: T,
  ) => {
    const serialized = JSON.stringify(next);
    setter((prev) => (JSON.stringify(prev) === serialized ? prev : next));
  };

  const refresh = useCallback(async () => {
    if (!base) return;
    const [a, s, r] = await Promise.all([
      call<Asset[]>(base + "/assets"),
      call<Snapshot[]>(base + "/snapshots"),
      call<Run[]>(base + "/runs"),
    ]);
    if (currentBase.current !== base) return;
    setIfChanged(setAssets, a);
    setIfChanged(setSnapshots, s);
    setIfChanged(setRuns, r);
    setAsset((prev) => (prev && a.some((x) => x.id === prev) ? prev : (a[0]?.id ?? "")));
    setSnapshot((prev) => (prev && s.some((x) => x.id === prev) ? prev : (s[0]?.id ?? "")));
    const autoBt = pickConsecutiveSnapshotIds(s);
    setBacktestIds((prev) =>
      prev.length > 0 && prev.every((id) => s.some((x) => x.id === id)) ? prev : autoBt,
    );
    if (role === "owner") {
      const m = await call<Member[]>(base + "/members");
      if (currentBase.current === base) setIfChanged(setMembers, m);
    } else setMembers([]);
    const summaries = await call<{ id: string }[]>(base + "/backtests");
    const details = await Promise.all(
      summaries.slice(0, 10).map((x) => call<Backtest>(base + "/backtests/" + x.id)),
    );
    if (currentBase.current === base) setIfChanged(setBacktests, details);
  }, [base, role]);

  const scrollToResults = useCallback(() => {
    const el = resultsRef.current;
    if (!el) return;
    const top = Math.max(0, el.getBoundingClientRect().top + window.scrollY - 16);
    window.scrollTo({ top, behavior: "auto" });
  }, []);

  const startDemoSession = useCallback(async () => {
    setDemoBusy(true);
    setError("");
    try {
      const created = await performDemoLogin();
      const reloaded = await loadIdentity();
      const savedLang = localStorage.getItem("sw-lang") === "en" ? "en" : "de";
      setActive(created.workspace_id || (reloaded.workspaces[0]?.id ?? ""));
      setMessage(COPY[savedLang].wsAutoCreated);
      if (window.location.search.includes("demo=1")) {
        window.history.replaceState(null, "", "/workspace");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Demo login failed");
    } finally {
      setDemoBusy(false);
    }
  }, [loadIdentity]);

  useEffect(() => {
    let activeMount = true;
    const params = new URLSearchParams(window.location.search);
    const wantsAutoDemo = params.get("demo") === "1" && params.get("signed_out") !== "1";
    void loadIdentity()
      .then(async (result) => {
        if (!activeMount) return;
        if (!result.authenticated) {
          if (wantsAutoDemo && result.demo_available !== false && !autoDemoAttempted.current) {
            autoDemoAttempted.current = true;
            await startDemoSession();
          }
          return;
        }
        if (result.workspaces.length === 0 && !autoCreateAttempted.current) {
          autoCreateAttempted.current = true;
          const made = await call<Workspace>("/auth/workspaces", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: "Demo Workspace (Pre-filled)", seed_demo: true }),
          });
          const refreshed = await loadIdentity();
          if (!activeMount) return;
          const savedLang = localStorage.getItem("sw-lang") === "en" ? "en" : "de";
          setActive(made.id || (refreshed.workspaces[0]?.id ?? ""));
          setMessage(COPY[savedLang].wsAutoCreated);
          return;
        }
        if (result.workspaces.length > 0) {
          setActive((prev) =>
            prev && result.workspaces.some((w) => w.id === prev) ? prev : result.workspaces[0].id,
          );
        }
      })
      .catch((e) => setError(e.message));
    return () => {
      activeMount = false;
    };
  }, [loadIdentity, startDemoSession]);

  const hasPendingJobs = useMemo(
    () =>
      runs.some((r) => r.status === "queued" || r.status === "running") ||
      backtests.some((b) => !b.complete),
    [runs, backtests],
  );

  useEffect(() => {
    setAssets([]);
    setSnapshots([]);
    setRuns([]);
    setBacktests([]);
    setBacktestIds([]);
    setCompareA("");
    setCompareB("");
    setComparison(null);
    setAsset("");
    setSnapshot("");
    if (!base) return;
    void refresh().catch((e) => setError(e.message));
  }, [base, refresh]);

  useEffect(() => {
    if (!base || !hasPendingJobs) return;
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refresh().catch((e) => setError(e.message));
    }, 2500);
    return () => clearInterval(timer);
  }, [base, hasPendingJobs, refresh]);

  const compareRunA = useMemo(() => runs.find((r) => r.id === compareA), [runs, compareA]);
  const compareRunB = useMemo(() => runs.find((r) => r.id === compareB), [runs, compareB]);
  const compareMismatch = Boolean(
    compareRunA && compareRunB && compareRunA.snapshot_id !== compareRunB.snapshot_id,
  );

  useEffect(() => {
    setIntervalIndex(0);
    if (!base || !compareA || !compareB || compareMismatch) {
      setComparison(null);
      return;
    }
    let live = true;
    void call<Compared>(
      base + "/compare?a=" + encodeURIComponent(compareA) + "&b=" + encodeURIComponent(compareB),
    )
      .then((x) => {
        if (live) setComparison(x);
      })
      .catch((e) => {
        if (live) {
          setComparison(null);
          setError(e.message);
        }
      });
    return () => {
      live = false;
    };
  }, [base, compareA, compareB, compareMismatch]);

  useEffect(() => {
    if (compareA || compareB) return;
    const ok = runs.filter((r) => r.status === "succeeded");
    for (let i = 0; i < ok.length; i += 1) {
      const match = ok.find((other, idx) => idx > i && other.snapshot_id === ok[i].snapshot_id);
      if (match) {
        setCompareA(ok[i].id);
        setCompareB(match.id);
        return;
      }
    }
  }, [runs, compareA, compareB]);

  const perform = async (fn: () => Promise<void>) => {
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    }
  };

  const createWorkspace = (seedDemo = false) =>
    perform(async () => {
      const targetName = seedDemo ? "Demo Workspace (Pre-filled)" : name;
      const made = await call<Workspace>("/auth/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: targetName, seed_demo: seedDemo }),
      });
      await loadIdentity();
      setActive(made.id);
      if (!seedDemo) setName("");
      setShowTeamSettings(false);
    });

  const createAsset = () =>
    perform(async () => {
      await call(base + "/assets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: assetName, config }),
      });
      setAssetName("");
      setMessage(t.wsAssetSaved);
      await refresh();
    });

  const handleFileChange = async (picked: File | null) => {
    setFile(picked);
    if (!picked) {
      setCsvText("");
      return;
    }
    const textVal = await picked.text();
    setCsvText(textVal);
  };

  const upload = () =>
    perform(async () => {
      const payload = csvText ? new TextEncoder().encode(csvText) : file ? await file.arrayBuffer() : null;
      if (!payload) throw new Error("Bitte wählen Sie eine CSV-Datei.");
      const result = await call<{ intervals: number; duplicate_import: boolean }>(
        base + "/imports?day=" + encodeURIComponent(day) + "&allow_export=" + String(allowExport),
        { method: "POST", headers: { "Content-Type": "text/csv" }, body: payload },
      );
      setMessage(
        result.duplicate_import
          ? "Diese Daten wurden bereits importiert."
          : result.intervals + " Intervalle importiert.",
      );
      await refresh();
    });

  const uploadSmard = () =>
    perform(async () => {
      const result = await call<{
        intervals: number;
        duplicate_import: boolean;
        source_label: string;
        delayed: boolean;
      }>(
        base + "/imports/smard?day=" + encodeURIComponent(day) + "&allow_export=" + String(allowExport),
        { method: "POST" },
      );
      setMessage(
        `${result.source_label}: ${result.intervals} ${lang === "en" ? "intervals" : "Intervalle"}${result.delayed ? " (" + t.smardDelayed + ")" : ""}`,
      );
      await refresh();
    });

  const start = () =>
    perform(async () => {
      if (!asset || !snapshot) throw new Error(t.wsErrNeedAssetData);
      await call(base + "/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          asset_id: asset,
          snapshot_id: snapshot,
          reserve_soc: String(Number(reserve) / 100),
          strategy,
        }),
      });
      setMessage(t.wsRunStartedMsg);
      await refresh();
    });

  const runQuickDemo = () =>
    perform(async () => {
      if (!base) return;
      const initialScrollY = window.scrollY;
      setQuickRunning(true);
      try {
        let targetAssetId = asset || (assets[0]?.id ?? "");
        if (!targetAssetId) {
          const created = await call<{ id: string }>(base + "/assets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name: assetName.trim() || "Standard-Speicher 100 kWh",
              config,
            }),
          });
          targetAssetId = created.id;
        }
        let targetSnapId = snapshot || (snapshots.find((s) => s.allow_export)?.id ?? snapshots[0]?.id ?? "");
        if (!targetSnapId) {
          const imported = await call<{ id: string }>(
            base + "/imports/smard?day=" + encodeURIComponent(day) + "&allow_export=true",
            { method: "POST" },
          );
          targetSnapId = imported.id;
        }
        const existingForSnap = runs.filter(
          (r) => r.snapshot_id === targetSnapId && r.status === "succeeded",
        );
        const reservesToRun = existingForSnap.length < 2 ? ["0.1", "0.3"] : [String(Number(reserve) / 100)];
        for (const resVal of reservesToRun) {
          await call(base + "/runs", {
            method: "POST",
            headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
            body: JSON.stringify({
              asset_id: targetAssetId,
              snapshot_id: targetSnapId,
              reserve_soc: resVal,
              strategy,
            }),
          });
        }
        await refresh();
        setMessage(t.wsQuickDone);
        if (Math.abs(window.scrollY - initialScrollY) < 40) {
          requestAnimationFrame(() => scrollToResults());
        }
      } finally {
        setQuickRunning(false);
      }
    });

  const logout = () =>
    perform(async () => {
      const oidcLogoutUrl = await performLogout();
      setActive("");
      if (oidcLogoutUrl) {
        window.location.assign(oidcLogoutUrl);
        return;
      }
      await loadIdentity();
      setMessage(t.wsSignedOutNotice);
    });

  const invite = () =>
    perform(async () => {
      const result = await call<{ invitation_token: string }>(base + "/invitations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: inviteEmail, role: inviteRole }),
      });
      setInviteToken(result.invitation_token);
      setMessage("Einladung erstellt. Teilen Sie den Code sicher mit dem Empfänger.");
    });

  const accept = () =>
    perform(async () => {
      const result = await call<{ workspace_id: string }>("/auth/invitations/accept", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ invitation_token: acceptToken }),
      });
      await loadIdentity();
      setActive(result.workspace_id);
      setAcceptToken("");
      setMessage("Einladung angenommen.");
    });

  const startBacktest = () =>
    perform(async () => {
      if (!asset || backtestIds.length === 0) {
        throw new Error(t.wsErrNeedBacktestDays);
      }
      await call(base + "/backtests", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          asset_id: asset,
          snapshot_ids: backtestIds,
          reserve_soc: String(Number(reserve) / 100),
          strategy,
        }),
      });
      setMessage(t.wsBtStartedMsg);
      await refresh();
    });

  const retryBacktest = (backtestId: string) =>
    perform(async () => {
      const res = await call<{ retried_days: number }>(base + `/backtests/${backtestId}/retry`, {
        method: "POST",
      });
      setMessage(`${res.retried_days} Tag(e) neu eingereiht.`);
      await refresh();
    });

  return (
    <div className="dk-shell dk-workspace-shell">
      <aside className="dk-sidebar">
        <a className="dk-brand" href="/">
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
          <a href="/#vergleich">
            <span>{t.navCompare}</span>
          </a>
          <a href="/#fahrplan">
            <span>{t.navSchedule}</span>
          </a>
          <a href="/#historie">
            <span>{t.navHistory}</span>
          </a>
          <a className="active" href="/workspace">
            <span>{t.workspaceLink}</span>
            <i className="dk-live-badge">RLS</i>
          </a>
        </nav>

        <div className="dk-sidebar-bottom">
          <div className="dk-engine-box">
            <small>{t.dkEngineStatus}</small>
            <div className="dk-engine-val">
              <strong>POSTGRES RLS</strong>
              <span>NON-SU</span>
            </div>
            <div className="dk-engine-bar" aria-hidden="true">
              <span />
            </div>
          </div>

          <a className="dk-account-card" href="/">
            <span className="dk-avatar">SW</span>
            <div>
              <strong>{identity?.authenticated ? t.workspaceLink : t.entDemoAccount}</strong>
              <small>
                {identity?.authenticated
                  ? identity.demo_mode
                    ? t.wsDemoBadge
                    : "OIDC · Auth0"
                  : t.entDemoMode}
              </small>
            </div>
          </a>
        </div>
      </aside>

      <div className="dk-content">
        <header className="dk-topbar">
          <div className="dk-title-cluster">
            <h1>{t.wsTitle}</h1>
            <p className="dk-subtitle">{t.wsHeaderTag}</p>
          </div>
          <div className="dk-top-actions">
            <span className="dk-status-chip">
              <i className={identity?.authenticated ? "led-green" : "led-amber"} />
              {!identity
                ? t.authCheckingBadge
                : identity.authenticated
                  ? identity.demo_mode
                    ? t.wsDemoBadge
                    : "OIDC"
                  : t.entDemoMode}
            </span>
            <a className="dk-btn-ghost" href="/">
              {t.wsBack}
            </a>
            <div className="dk-lang" role="group" aria-label="Language">
              <button type="button" aria-pressed={lang === "de"} onClick={() => setLang("de")}>
                DE
              </button>
              <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>
                EN
              </button>
            </div>
            {identity?.authenticated && (
              <button className="dk-btn-cyan" onClick={logout}>
                {t.wsLogout}
              </button>
            )}
          </div>
        </header>

        <main className="dk-main dk-ws-main">
          {error && (
            <div role="alert" className="dk-error">
              {error}
            </div>
          )}
          {message && (
            <div role="status" className="notice">
              {message}
            </div>
          )}
        {!identity ? (
          <p>{t.wsAuthLoading}</p>
        ) : !identity.authenticated ? (
          <section className="panel">
            <h2>{t.wsAuthTitle}</h2>
            <p>{identity.demo_available !== false ? t.wsDemoSub : t.wsAuthDesc}</p>
            <div className="quick-actions">
              {identity.demo_available !== false && (
                <button
                  type="button"
                  className="small-button"
                  disabled={demoBusy}
                  onClick={() => void startDemoSession()}
                >
                  {demoBusy ? t.wsDemoLoginBusy : t.wsDemoLoginBtn}
                </button>
              )}
              {identity.login_available ? (
                <a
                  className={identity.demo_available !== false ? "secondary-button" : "link-button"}
                  href="/auth/login"
                >
                  {t.wsAuthBtn}
                </a>
              ) : (
                identity.demo_available === false && <p>{t.wsAuthMissing}</p>
              )}
            </div>
          </section>
        ) : (
          <>
            <section className="panel workspace-bar">
              <div className="section-top workspace-bar-row">
                <div className="workspace-bar-select">
                  <div className="overline">{t.wsOrgOverline}</div>
                  <label className="workspace-inline-field">
                    {t.wsOrgLabel}
                    <select
                      value={active}
                      onChange={(e) => {
                        setActive(e.target.value);
                        setInviteToken("");
                      }}
                    >
                      <option value="">{t.wsSelectPrompt}</option>
                      {identity.workspaces.map((w) => (
                        <option key={w.id} value={w.id}>
                          {w.name} · {w.role}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <div className="workspace-bar-actions">
                  <span className="badge soft">{role ?? t.wsNoneSelected}</span>
                  <button
                    type="button"
                    className="secondary-button"
                    aria-expanded={showTeamSettings}
                    onClick={() => setShowTeamSettings((prev) => !prev)}
                  >
                    {showTeamSettings ? t.wsTeamHide : t.wsTeamShow}
                  </button>
                </div>
              </div>
              <p className="field-note" style={{ marginBottom: 0 }}>
                {t.wsModeHint}
              </p>
              {showTeamSettings && (
                <div className="team-drawer">
                  <div className="private-grid" style={{ marginTop: 0 }}>
                    <div className="inline">
                      <label>
                        {t.wsNewOrg}
                        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
                      </label>
                      <button className="small-button" onClick={() => void createWorkspace(false)}>
                        {t.wsCreate}
                      </button>
                    </div>
                    <div className="inline">
                      <label>
                        {t.wsInviteCode}
                        <input
                          value={acceptToken}
                          onChange={(e) => setAcceptToken(e.target.value)}
                          autoComplete="off"
                        />
                      </label>
                      <button className="small-button" onClick={accept}>
                        {t.wsAccept}
                      </button>
                    </div>
                  </div>
                  <div style={{ marginTop: 12 }}>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => void createWorkspace(true)}
                    >
                      {t.wsCreateDemoBtn}
                    </button>
                  </div>
                  {active && role === "owner" && (
                    <div className="team-drawer-members">
                      <div className="overline">{t.wsMembersOverline}</div>
                      <h2>{t.wsMembersTitle}</h2>
                      <p>{t.wsMembersDesc}</p>
                      <div className="private-grid">
                        <label>
                          {t.wsInviteEmail}
                          <input
                            type="email"
                            value={inviteEmail}
                            onChange={(e) => setInviteEmail(e.target.value)}
                          />
                        </label>
                        <label>
                          {t.wsInviteRole}
                          <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                            <option value="viewer">Viewer</option>
                            <option value="analyst">Analyst</option>
                          </select>
                        </label>
                      </div>
                      <button className="small-button" onClick={invite}>
                        {t.wsInviteCreate}
                      </button>
                      {inviteToken && (
                        <label>
                          {t.wsInviteCreatedCode}
                          <input readOnly value={inviteToken} />
                        </label>
                      )}
                      <div className="table-wrap" tabIndex={0} role="region" aria-label={t.wsMembersTitle}>
                        <table>
                          <thead>
                            <tr>
                              <th>{t.wsColMember}</th>
                              <th>{t.wsColRole}</th>
                              <th>{t.wsColStatus}</th>
                              <th>{t.wsColAction}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {members.map((m) => (
                              <tr key={m.issuer + m.subject}>
                                <td>{m.subject}</td>
                                <td>{m.role}</td>
                                <td>{m.revoked_at ? t.wsStatusRevoked : t.wsStatusActive}</td>
                                <td>
                                  {!m.revoked_at && (
                                    <button
                                      className="text-button"
                                      onClick={() =>
                                        void perform(async () => {
                                          await call(base + "/members/revoke", {
                                            method: "POST",
                                            headers: { "Content-Type": "application/json" },
                                            body: JSON.stringify({
                                              issuer: m.issuer,
                                              subject: m.subject,
                                            }),
                                          });
                                          await refresh();
                                        })
                                      }
                                    >
                                      {t.wsRevoke}
                                    </button>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            {active && (
              <>
                <section className="panel quick-demo-panel">
                  <div className="overline">{t.wsQuickOverline}</div>
                  <h2>{t.wsQuickTitle}</h2>
                  <p>{t.wsQuickDesc}</p>
                  <div className="quick-kpis">
                    <div className="quick-kpi">
                      <small>{t.wsStatAssets}</small>
                      <strong>{assets.length}</strong>
                    </div>
                    <div className="quick-kpi">
                      <small>{t.wsStatDays}</small>
                      <strong>{snapshots.length}</strong>
                    </div>
                    <div className="quick-kpi">
                      <small>{t.wsStatRuns}</small>
                      <strong>{runs.length}</strong>
                    </div>
                    <div className="quick-kpi">
                      <small>{t.wsStatBacktests}</small>
                      <strong>{backtests.length}</strong>
                    </div>
                  </div>
                  <div className="quick-actions">
                    <button
                      type="button"
                      className="small-button"
                      disabled={role === "viewer" || quickRunning}
                      onClick={() => void runQuickDemo()}
                    >
                      {quickRunning ? t.wsQuickRunning : t.wsQuickBtn}
                    </button>
                    {runs.some((r) => r.status === "succeeded") && (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={scrollToResults}
                      >
                        {t.wsQuickScrollBtn}
                      </button>
                    )}
                  </div>
                </section>

                <section className="panel" id="ws-results" ref={resultsRef}>
                  <div className="overline">{t.wsCmpOverline}</div>
                  <h2>{t.wsCmpTitle}</h2>
                  <p>{t.wsCmpDesc}</p>
                  <div className="private-grid">
                    <label>
                      {t.resA}
                      <select value={compareA} onChange={(e) => setCompareA(e.target.value)}>
                        <option value="">{t.wsSelectPrompt}</option>
                        {runs
                          .filter((r) => r.status === "succeeded")
                          .map((r) => {
                            const snapDay =
                              snapshots.find((s) => s.id === r.snapshot_id)?.day ?? "";
                            return (
                              <option key={r.id} value={r.id}>
                                {r.id.slice(0, 8)} · {snapDay} ·{" "}
                                {Math.round(Number(r.reserve_soc) * 100)} % ·{" "}
                                {formatMoney(r.margin_eur ?? "0", lang)}
                              </option>
                            );
                          })}
                      </select>
                    </label>
                    <label>
                      {t.resB}
                      <select value={compareB} onChange={(e) => setCompareB(e.target.value)}>
                        <option value="">{t.wsSelectPrompt}</option>
                        {runs
                          .filter((r) => r.status === "succeeded")
                          .map((r) => {
                            const snapDay =
                              snapshots.find((s) => s.id === r.snapshot_id)?.day ?? "";
                            return (
                              <option key={r.id} value={r.id}>
                                {r.id.slice(0, 8)} · {snapDay} ·{" "}
                                {Math.round(Number(r.reserve_soc) * 100)} % ·{" "}
                                {formatMoney(r.margin_eur ?? "0", lang)}
                              </option>
                            );
                          })}
                      </select>
                    </label>
                  </div>
                  {compareMismatch && (
                    <div className="dk-error" role="status">
                      {t.resMismatch}
                    </div>
                  )}
                  {comparison && (
                    <>
                      <div className="method">
                        <b>
                          {t.wsCmpDiff} · {formatMoney(comparison.difference_eur, lang)}
                        </b>
                        <br />
                        {t.wsCmpDeltaNote}
                      </div>
                      <label>
                        {t.chartSliderLabel}
                        <input
                          className="interval-slider"
                          type="range"
                          min="0"
                          max={comparison.a.result.intervals.length - 1}
                          value={interval}
                          onChange={(e) => setIntervalIndex(Number(e.target.value))}
                        />
                      </label>
                      <div className="interval-detail">
                        <div>
                          <small>UTC</small>
                          <strong>{comparison.a.result.intervals[interval].time}</strong>
                        </div>
                        <div>
                          <small>€/MWh</small>
                          <strong>{comparison.a.result.intervals[interval].price_eur_mwh}</strong>
                        </div>
                        <div>
                          <small>{t.chartEnergyA}</small>
                          <strong>{comparison.a.result.intervals[interval].end_kwh}</strong>
                        </div>
                        <div>
                          <small>{t.chartEnergyB}</small>
                          <strong>{comparison.b.result.intervals[interval].end_kwh}</strong>
                        </div>
                      </div>
                      <details>
                        <summary>{t.wsCmpShowTable}</summary>
                        <div className="table-wrap" tabIndex={0} role="region" aria-label={t.wsCmpShowTable}>
                          <table>
                            <thead>
                              <tr>
                                <th>ZEIT UTC</th>
                                <th>PREIS</th>
                                <th>A ENERGIE</th>
                                <th>B ENERGIE</th>
                                <th>A LEISTUNG</th>
                                <th>B LEISTUNG</th>
                              </tr>
                            </thead>
                            <tbody>
                              {comparison.a.result.intervals.map((row, i) => (
                                <tr key={row.time}>
                                  <td>{row.time}</td>
                                  <td>{row.price_eur_mwh}</td>
                                  <td>{row.end_kwh}</td>
                                  <td>{comparison.b.result.intervals[i]?.end_kwh}</td>
                                  <td>{Number(row.discharge_kw) - Number(row.charge_kw)}</td>
                                  <td>
                                    {Number(comparison.b.result.intervals[i]?.discharge_kw) -
                                      Number(comparison.b.result.intervals[i]?.charge_kw)}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </details>
                    </>
                  )}
                </section>

                <section className="panel">
                  <div className="overline">{t.wsRunOverline}</div>
                  <h2>{t.wsRunTitle}</h2>
                  <div className="private-grid">
                    <label>
                      {t.wsRunAssetLabel}
                      <select value={asset} onChange={(e) => setAsset(e.target.value)}>
                        <option value="">{t.wsSelectPrompt}</option>
                        {assets.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.name} · Version {a.revision}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      {t.wsRunDataLabel}
                      <select value={snapshot} onChange={(e) => setSnapshot(e.target.value)}>
                        <option value="">{t.wsSelectPrompt}</option>
                        {snapshots.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.day} · {s.source}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      {t.wsRunReserveLabel}
                      <input
                        type="number"
                        min="0"
                        max="100"
                        value={reserve}
                        onChange={(e) => setReserve(e.target.value)}
                      />
                    </label>
                    <label>
                      {t.wsRunStrategyLabel}
                      <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                        <option value="milp">{t.wsStratMilp}</option>
                        <option value="rule_based">{t.wsStratRule}</option>
                        <option value="idle">{t.wsStratIdle}</option>
                      </select>
                    </label>
                  </div>
                  <button className="small-button" disabled={role === "viewer"} onClick={start}>
                    {t.wsRunStartBtn}
                  </button>
                  <h3>{t.wsRunsTitle}</h3>
                  <div className="table-wrap" tabIndex={0} role="region" aria-label={t.wsRunsTitle}>
                    <table>
                      <thead>
                        <tr>
                          <th>{t.wsColId}</th>
                          <th>{t.wsColStatus}</th>
                          <th>{t.wsColMargin}</th>
                          <th>{t.wsColAction}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {runs.map((r) => (
                          <tr key={r.id}>
                            <td>{r.id.slice(0, 8)}</td>
                            <td>{r.status}</td>
                            <td>{r.margin_eur !== null ? formatMoney(r.margin_eur, lang) : "—"}</td>
                            <td>
                              {r.status === "succeeded" &&
                                snapshots.find((s) => s.id === r.snapshot_id)?.allow_export && (
                                  <>
                                    <a href={base + "/runs/" + r.id + "/export/csv"}>CSV</a>
                                    {" · "}
                                    <a href={base + "/runs/" + r.id + "/export/pdf"}>PDF</a>
                                  </>
                                )}
                              {["running", "queued"].includes(r.status) && role !== "viewer" && (
                                <button
                                  className="text-button"
                                  onClick={() =>
                                    void perform(async () => {
                                      await call(base + "/runs/" + r.id + "/cancel", {
                                        method: "POST",
                                      });
                                      await refresh();
                                    })
                                  }
                                >
                                  Abbrechen
                                </button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>

                <div className="private-grid">
                  <section className="panel">
                    <div className="overline">{t.wsAssetOverline}</div>
                    <h2>{t.wsAssetTitle}</h2>
                    <p>{t.wsAssetDesc}</p>
                    <label>
                      {t.wsAssetLabel}
                      <input value={assetName} onChange={(e) => setAssetName(e.target.value)} />
                    </label>
                    <details style={{ marginBottom: 16 }}>
                      <summary>{t.wsAdvancedParams}</summary>
                      <div className="param-grid">
                        {Object.entries(config).map(([key, value]) => (
                          <label key={key}>
                            {key.replaceAll("_", " ")}
                            <input
                              value={value}
                              inputMode="decimal"
                              onChange={(e) => setConfig({ ...config, [key]: e.target.value })}
                            />
                          </label>
                        ))}
                      </div>
                    </details>
                    <button
                      className="small-button"
                      disabled={role === "viewer"}
                      onClick={createAsset}
                    >
                      {t.wsSaveAsset}
                    </button>
                  </section>

                  <section className="panel">
                    <div className="overline">{t.wsDataOverline}</div>
                    <h2>{t.wsDataTitle}</h2>
                    <p>{t.wsDataDesc}</p>
                    <label>
                      {t.wsDayLabel}
                      <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
                    </label>
                    <label>
                      {t.wsFileLabel}
                      <input
                        type="file"
                        accept=".csv,text/csv"
                        onChange={(e) => void handleFileChange(e.target.files?.[0] ?? null)}
                      />
                    </label>
                    {csvSummary && (
                      <div className="csv-preview" role="region" aria-label={t.wsPreviewTitle}>
                        <strong>{t.wsPreviewTitle}</strong>
                        <p style={{ margin: "6px 0 0" }}>
                          {csvSummary.rowCount} {t.wsPreviewRows} · {t.wsPreviewNeg}:{" "}
                          {csvSummary.negativeCount} · {t.wsPreviewIssues}:{" "}
                          {csvSummary.issues.length}
                        </p>
                        {csvSummary.issues.length === 0 ? (
                          <p className="dk-csv-ok" style={{ margin: "6px 0 0" }}>
                            {t.wsPreviewOk}
                          </p>
                        ) : (
                          <>
                            <ul className="csv-issues">
                              {csvSummary.issues.map((issue) => (
                                <li key={issue}>{issue}</li>
                              ))}
                            </ul>
                            <label>
                              {t.wsPreviewEditLabel}
                              <textarea
                                rows={5}
                                value={csvText}
                                onChange={(e) => setCsvText(e.target.value)}
                              />
                            </label>
                          </>
                        )}
                      </div>
                    )}
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={allowExport}
                        onChange={(e) => setAllowExport(e.target.checked)}
                      />{" "}
                      {t.wsAllowExport}
                    </label>
                    <div className="inline" style={{ flexWrap: "wrap" }}>
                      <button
                        className="small-button"
                        disabled={role === "viewer"}
                        onClick={upload}
                      >
                        {t.wsUploadBtn}
                      </button>
                      <button
                        type="button"
                        className="small-button"
                        disabled={role === "viewer"}
                        onClick={() => void uploadSmard()}
                      >
                        {t.wsSmardImportBtn}
                      </button>
                    </div>
                    <div className="method">{t.wsCsvColumnsNote}</div>
                    <h3>{t.wsImportedTitle}</h3>
                    <ul>
                      {snapshots.map((s) => (
                        <li key={s.id}>
                          {s.day} · {s.source} ·{" "}
                          {s.allow_export ? t.wsExportAllowed : t.wsExportBlocked}
                        </li>
                      ))}
                    </ul>
                  </section>
                </div>

                <section className="panel">
                  <div className="overline">{t.wsBacktestOverline}</div>
                  <h2>{t.wsBacktestTitle}</h2>
                  <p>{t.wsBacktestDesc}</p>
                  <label>
                    {t.wsBacktestDaysLabel}
                    <select
                      className="multi-select"
                      multiple
                      value={backtestIds}
                      onChange={(e) =>
                        setBacktestIds(
                          Array.from(e.currentTarget.selectedOptions, (o) => o.value),
                        )
                      }
                    >
                      {snapshots.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.day}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    className="small-button"
                    disabled={role === "viewer"}
                    onClick={startBacktest}
                  >
                    {t.wsBacktestStartBtn}
                  </button>
                  {backtests.map((bt) => {
                    const hasFailed =
                      (bt.failed_days ?? 0) > 0 ||
                      bt.days.some((d) => ["failed", "timed_out"].includes(d.status));
                    return (
                      <div className="method" key={bt.id}>
                        <b>Backtest {bt.id.slice(0, 8)}</b> ·{" "}
                        {bt.complete && bt.total_margin_eur !== null
                          ? formatMoney(bt.total_margin_eur, lang)
                          : t.wsIncompleteBt}
                        <ul>
                          {bt.days.map((d) => (
                            <li key={d.day}>
                              {d.day} · {d.status} ·{" "}
                              {d.margin_eur === null ? "—" : formatMoney(d.margin_eur, lang)}
                              {d.message ? ` (${d.message})` : ""}
                            </li>
                          ))}
                        </ul>
                        {hasFailed && role !== "viewer" && (
                          <button
                            type="button"
                            className="small-button retry-btn"
                            onClick={() => void retryBacktest(bt.id)}
                          >
                            {t.wsRetryFailed}
                          </button>
                        )}
                      </div>
                    );
                  })}
                </section>
              </>
            )}
          </>
        )}
        </main>
      </div>
    </div>
  );
}
