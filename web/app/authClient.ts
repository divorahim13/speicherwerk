export type AuthSession = {
  authenticated: boolean;
  login_available: boolean;
  demo_available?: boolean;
  demo_mode?: boolean;
  subject?: string;
  workspaces: { id: string; name: string; role: string }[];
};

export function readCsrfCookie(): string {
  if (typeof document === "undefined") return "";
  return document.cookie.split("; ").find((c) => c.startsWith("sw_csrf="))?.slice(8) ?? "";
}

export async function fetchAuthSession(): Promise<AuthSession> {
  const response = await fetch("/auth/session", { credentials: "same-origin", cache: "no-store" });
  if (!response.ok) {
    return { authenticated: false, login_available: false, demo_available: false, workspaces: [] };
  }
  return response.json();
}

export async function performDemoLogin(): Promise<{ workspace_id: string }> {
  const response = await fetch("/auth/demo-session", {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({ detail: "Demo login failed" }));
    throw new Error(typeof data.detail === "string" ? data.detail : "Demo login failed");
  }
  return response.json();
}

export async function performLogout(): Promise<string | null> {
  const response = await fetch("/auth/logout", {
    method: "POST",
    headers: { "x-csrf-token": decodeURIComponent(readCsrfCookie()) },
    credentials: "same-origin",
    cache: "no-store",
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({ detail: "Logout failed" }));
    throw new Error(typeof data.detail === "string" ? data.detail : "Logout failed");
  }
  const oidcUrl = response.headers.get("x-oidc-logout-url");
  if (oidcUrl && typeof window !== "undefined") {
    window.sessionStorage.setItem("sw_just_logged_out", "1");
  }
  return oidcUrl;
}
