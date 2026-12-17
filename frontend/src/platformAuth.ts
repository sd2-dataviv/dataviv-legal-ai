// Sign-in through the hosting platform (WorkflowHub). The person's PLATFORM TOKEN is the session: the platform's
// gate puts it in the page, the API checks it on every call, and there is no session of our own.
// Off (local runs): the console uses the dev identities as before.

import { currentToken, setIdentity, type Identity } from "./api";

export type SignedInUser = Omit<Identity, "access_token">;

declare global {
  interface Window {
    __wfhSso?: { token?: () => Promise<string | null> | string | null };
    __wfhSsoToken?: string | null;
  }
}

const KEY = "platform_token";
const SIGNED_OUT = "platform_signed_out"; // marks the platform login the person signed out of
let memory: string | null = null; // used if localStorage is blocked
let enabled = false;
let problem: string | null = null;

/** The end of a token is enough to recognise it; a whole token is never kept as a marker. */
const mark = (t: string | null) => (t ? t.slice(-24) : null);

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function write(key: string, value: string | null): void {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    /* storage blocked: `memory` carries the session until the page closes */
  }
}

const storedToken = () => read(KEY) ?? memory;
function keep(token: string | null): void {
  memory = token;
  write(KEY, token);
}

export const platformSignInOn = () => enabled;
/** Why the last sign-in did not work, for the form. */
export const signInProblem = () => problem;

/** Is this server's console signed in through the platform? Retries while the server is still starting. */
export async function loadPlatformConfig(): Promise<void> {
  for (let attempt = 0; attempt < 5; attempt++) {
    try {
      const r = await fetch("/api/auth/platform-config");
      if (r.ok) {
        enabled = ((await r.json()) as { sso_enabled?: boolean }).sso_enabled === true;
        return;
      }
      if (r.status === 404) return; // an API from before platform sign-in
    } catch {
      /* not reachable yet */
    }
    await new Promise((done) => setTimeout(done, 1000));
  }
}

/** The token of whoever is signed in to the platform right now, or null. */
async function platformToken(): Promise<string | null> {
  const gate = window.__wfhSso; // only there when the app is opened through the platform
  if (gate && typeof gate.token === "function") {
    try {
      const t = await gate.token();
      if (t) return t;
    } catch {
      /* fall through to the other places */
    }
  }
  if (window.__wfhSsoToken) return window.__wfhSsoToken;
  const m = window.location.hash.match(/[#&]sso_token=([^&]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

async function call(path: string, init: RequestInit): Promise<{ status: number; data: Record<string, unknown> }> {
  try {
    const r = await fetch(`/api/auth${path}`, init);
    const data = (await r.json().catch(() => ({}))) as Record<string, unknown>;
    return { status: r.status, data };
  } catch {
    return { status: 0, data: {} };
  }
}

const post = (path: string, body: unknown) =>
  call(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function explain(status: number, data: Record<string, unknown>): string {
  const detail = typeof data.detail === "string" ? data.detail : "";
  if (status === 0) return "The server did not answer. Check your connection and try again.";
  if (status === 503) return "Your sign-in could not be checked because the platform's sign-in service is not answering.";
  if (status === 401) return detail || "Your platform sign-in has expired.";
  return detail || "Sign-in failed.";
}

function accept(data: Record<string, unknown>): SignedInUser {
  const user = data.user as SignedInUser;
  const token = String(data.access_token);
  const last = read("dv.signed_in");
  if (last && last !== user.user_id) write("dv.matter", null); // the last person's open matter is not theirs
  keep(token);
  write(SIGNED_OUT, null);
  problem = null;
  setIdentity(token, `${user.name} (${user.role})`);
  return user;
}

async function me(token: string): Promise<SignedInUser | null> {
  const { status, data } = await call("/me", { headers: { Authorization: `Bearer ${token}` } });
  if (status !== 200) {
    problem = explain(status, data);
    return null;
  }
  return accept({ access_token: token, user: data });
}

/** Call once before the console renders. Returns the person, or null: show the sign-in form. */
export async function signIn({ force = false } = {}): Promise<SignedInUser | null> {
  if (force) {
    // our token was just refused
    if (window.__wfhSsoToken === storedToken()) window.__wfhSsoToken = null;
    keep(null);
  }
  const token = await platformToken();
  const held = storedToken();
  if (!token) return held ? me(held) : null; // opened outside the platform
  if (token === held) return me(token);
  if (!force && mark(token) === read(SIGNED_OUT)) return null; // signed out of THIS platform login
  const { status, data } = await post("/platform-session", { token });
  if (window.location.hash.includes("sso_token=")) {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  if (status !== 200) {
    problem = explain(status, data);
    return null;
  }
  return accept(data);
}

/** The fallback form: the person's platform e-mail and password. */
export async function passwordLogin(email: string, password: string): Promise<SignedInUser> {
  const { status, data } = await post("/login", { email, password });
  if (status !== 200) throw new Error(explain(status, data));
  return accept(data);
}

/** Sign out of THIS app. The same platform login does not sign in again by itself; a new one does. */
export async function signOut(): Promise<void> {
  write(SIGNED_OUT, mark(await platformToken()) ?? mark(storedToken()) ?? read(SIGNED_OUT));
  keep(null);
  write("dv.matter", null);
  window.location.reload();
}

let renewing: Promise<boolean> | null = null;

/** After a 401: sign in again once, shared by every request that failed together. True = try again. */
export function renewSession(refused: string | null): Promise<boolean> {
  if (!enabled) return Promise.resolve(false);
  if (refused !== currentToken() && currentToken()) return Promise.resolve(true); // already renewed
  const before = read("dv.signed_in");
  renewing ??= signIn({ force: true })
    .then((user) => {
      if (!user || (before && before !== user.user_id)) {
        window.location.reload(); // signed out, or someone else is signed in to the platform now
        return false;
      }
      return true;
    })
    .finally(() => {
      renewing = null;
    });
  return renewing;
}

/** Remember who this page shows, so a renewed session for someone else starts a fresh page. */
export function rememberSignedIn(userId: string | null): void {
  write("dv.signed_in", userId);
}
