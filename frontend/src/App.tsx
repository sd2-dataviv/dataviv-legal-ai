import { useEffect, useState } from "react";
import { api, currentToken, setIdentity, type Identity } from "./api";
import { useInterval, useLoad } from "./hooks";
import { MatterRail } from "./components/MatterRail";
import { Workspace, type OpenRequest } from "./components/Workspace";
import { NotificationBell } from "./components/NotificationBell";
import { Inspector, type Selection } from "./components/Inspector";
import { DraftingStudio } from "./components/DraftingStudio";
import { ContractsBoard } from "./components/ContractsBoard";
import { Overview } from "./components/Insights";
import { AdminPanel } from "./components/AdminPanel";
import { contractsApi } from "./contracts-api";
import { SignIn } from "./components/SignIn";
import { UserMenu, roleName } from "./components/UserMenu";
import { rememberSignedIn, signOut, type SignedInUser } from "./platformAuth";

type View = "matters" | "dates" | "studio" | "firm" | "admin";

function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function store(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* storage unavailable: state just won't survive a reload */
  }
}

/** platform: people sign in through the hosting platform, so there is no identity switcher. */
export function App({ platform, signedIn }: { platform: boolean; signedIn: SignedInUser | null }) {
  const [user, setUser] = useState(signedIn);
  const identities = useLoad(platform ? null : () => api.identities(), []);
  const [userId, setUserId] = useState<string | null>(stored("dv.user"));
  const [pasted, setPasted] = useState("");
  const [matterId, setMatterId] = useState<string | null>(stored("dv.matter"));
  const [selection, setSelection] = useState<Selection>(null);
  const [docsRev, setDocsRev] = useState(0);
  const [mattersRev, setMattersRev] = useState(0);
  const [view, setView] = useState<View>(() => {
    const v = stored("dv.view");
    return v === "studio" || v === "dates" || v === "firm" || v === "admin" ? v : "matters";
  });
  const [datesRev, setDatesRev] = useState(0);
  const [openReq, setOpenReq] = useState<OpenRequest | null>(null);
  const [openContract, setOpenContract] = useState<{ id: string; n: number } | null>(null);

  // Links from notifications and e-mails: #/matters/<id>/drafts|workflows|agents/<id> opens that place.
  useEffect(() => {
    const route = () => {
      const c = /^#\/contracts\/([0-9a-f-]{36})$/i.exec(window.location.hash);
      if (c) {
        setView("dates");
        setSelection(null);
        setOpenContract({ id: c[1], n: Date.now() });
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
        return;
      }
      const m = /^#\/matters\/([0-9a-f-]{36})\/(drafts|workflows|agents)\/([0-9a-f-]{36})$/i.exec(window.location.hash);
      if (!m) return;
      const tab = m[2] as OpenRequest["tab"];
      setView("matters");
      setSelection(null);
      setMatterId(m[1]);
      setOpenReq({ tab, draftId: tab === "drafts" ? m[3] : null, n: Date.now() });
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    };
    route();
    window.addEventListener("hashchange", route);
    return () => window.removeEventListener("hashchange", route);
  }, []);

  const list = identities.data ?? [];
  const current: Identity | null = platform
    ? user && { ...user, access_token: currentToken() ?? "" }
    : list.find((i) => i.user_id === userId) ??
    list[0] ??
    (pasted
      ? { firm_id: "", firm_name: "Pasted token", user_id: "pasted", name: "Pasted token", email: "", role: "?", access_token: pasted }
      : null);
  // Set before children render so their first request already carries the right token.
  if (!platform) setIdentity(current?.access_token ?? null);

  useEffect(() => (platform ? rememberSignedIn : (id: string | null) => store("dv.user", id))(current?.user_id ?? null), [platform, current?.user_id]);
  useEffect(() => store("dv.matter", matterId), [matterId]);
  useEffect(() => store("dv.view", view), [view]);

  // Only a lost connection is worth a word: say so until the server answers again.
  const [online, setOnline] = useState(true);
  const ping = () =>
    api
      .health()
      .then((h) => setOnline(h.status === "ok"))
      .catch(() => setOnline(false));
  useEffect(() => {
    void ping();
  }, []);
  useInterval(ping, 15000, true);

  // Deadlines that need someone now, shown wherever you are
  const due = useLoad(current ? () => contractsApi.summary(null) : null, [current?.user_id, view, datesRev]);
  useInterval(due.reload, 60000, !!current);
  const urgent = (due.data?.overdue ?? 0) + (due.data?.next_7 ?? 0);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">Dataviv AI OS</span>
        </div>
        {current && (
          <nav className="view-switch" aria-label="Area">
            <button className={view === "matters" ? "is-on" : ""} aria-current={view === "matters" ? "page" : undefined} onClick={() => setView("matters")}>
              Matters
            </button>
            <button
              className={view === "dates" ? "is-on" : ""}
              aria-current={view === "dates" ? "page" : undefined}
              onClick={() => {
                setView("dates");
                setSelection(null);
              }}
            >
              Contracts &amp; deadlines
              {urgent > 0 && (
                <span className="view-badge" title={`${urgent} overdue or due in the next 7 days`}>
                  {urgent}
                </span>
              )}
            </button>
            <button className={view === "studio" ? "is-on" : ""} aria-current={view === "studio" ? "page" : undefined} onClick={() => setView("studio")}>
              Drafting studio
            </button>
            {current.role === "admin" && (
              <button className={view === "firm" ? "is-on" : ""} aria-current={view === "firm" ? "page" : undefined} onClick={() => setView("firm")}>
                Firm overview
              </button>
            )}
            {current.role === "admin" && (
              <button className={view === "admin" ? "is-on" : ""} aria-current={view === "admin" ? "page" : undefined} onClick={() => setView("admin")}>
                Admin
              </button>
            )}
          </nav>
        )}
        <div className="who">
          {current && <NotificationBell key={current.user_id} who={current.user_id} />}
          {current && (
            <UserMenu
              current={current}
              onSignOut={platform ? () => void signOut() : null}
              switcher={
                platform ? null : (
                  <label className="menu-switch">
                    <span>Switch user (development server)</span>
                    <select
                      value={current.user_id}
                      onChange={(e) => {
                        setUserId(e.target.value);
                        setSelection(null);
                        setMatterId(null); // another person may not be able to open the matter that was open

                      }}
                    >
                      {[...new Set(list.map((i) => i.firm_name))].map((f) => (
                        <optgroup key={f} label={f}>
                          {list
                            .filter((i) => i.firm_name === f)
                            .map((i) => (
                              <option key={i.user_id} value={i.user_id}>
                                {i.name} · {roleName(i.role)}
                              </option>
                            ))}
                        </optgroup>
                      ))}
                    </select>
                  </label>
                )
              }
            />
          )}
        </div>
      </header>
      {!online && (
        <div className="offline" role="alert">
          Cannot reach Dataviv AI OS. Changes you make now may not be saved. Trying again every 15 seconds…
        </div>
      )}

      {!current && platform ? (
        <SignIn onSignedIn={setUser} />
      ) : !current ? (
        <div className="boot">
          <h1>Sign in</h1>
          {identities.loading ? (
            <p className="muted">Loading…</p>
          ) : (
            <>
              <p>
                This is a development server without single sign-on, and its test users could not be loaded
                {identities.error ? ` (${identities.error})` : ""}. Paste a development access token to continue.
              </p>
              <input
                className="boot-token"
                value={pasted}
                onChange={(e) => setPasted(e.target.value.trim())}
                placeholder="Access token"
                aria-label="Access token"
                spellCheck={false}
              />
            </>
          )}
        </div>
      ) : view === "admin" && current.role === "admin" ? (
        <div className="dates-shell" key={current.user_id}>
          <main className="work">
            <div className="work-head ct-page-head">
              <h1 className="work-title">Admin</h1>
              <p className="work-meta">People, matters and walls, the audit log, and how this server is set up</p>
            </div>
            <div className="work-body">
              <AdminPanel who={current} />
            </div>
          </main>
        </div>
      ) : view === "firm" && current.role === "admin" ? (
        <div className="dates-shell" key={current.user_id}>
          <main className="work">
            <div className="work-head ct-page-head">
              <h1 className="work-title">Firm overview</h1>
              <p className="work-meta">Contract work across the whole firm, for administrators</p>
            </div>
            <div className="work-body">
              <Overview matterId={null} firm />
            </div>
          </main>
        </div>
      ) : view === "studio" ? (
        <DraftingStudio who={current} key={current.user_id} />
      ) : view === "dates" ? (
        <div className="dates-shell" key={current.user_id}>
          <main className="work">
            <div className="work-head ct-page-head">
              <h1 className="work-title">Contracts &amp; deadlines</h1>
              <p className="work-meta">
                {current.role === "admin"
                  ? "Every matter in the firm, read only, except where an ethical wall keeps you out"
                  : `Every matter ${current.name} can open, and contracts shared with ${current.name}`}
              </p>
            </div>
            <div className="work-body">
              <ContractsBoard
                key={openContract?.n ?? 0}
                matterId={null}
                who={current}
                openId={openContract?.id ?? null}
                onInspect={setSelection}
                onChanged={() => setDatesRev((r) => r + 1)}
              />
            </div>
          </main>
          {selection && (
            <Inspector selection={selection} onInspect={setSelection} onDeleted={() => setSelection(null)} docsRev={docsRev} />
          )}
        </div>
      ) : (
        <div className={`shell ${selection ? "" : "shell-wide"}`} key={current.user_id}>
          <MatterRail
            selected={matterId}
            onSelect={(id) => {
              setMatterId(id);
              setSelection(null);
            }}
            rev={mattersRev}
            onCreated={(id) => {
              setMattersRev((r) => r + 1);
              setMatterId(id);
            }}
          />
          <Workspace
            matterId={matterId}
            who={current}
            docsRev={docsRev}
            onDocsChanged={() => setDocsRev((r) => r + 1)}
            onDatesChanged={() => setDatesRev((r) => r + 1)}
            onInspect={setSelection}
            onClearMatter={() => setMatterId(null)}
            onMatterChanged={() => setMattersRev((r) => r + 1)}
            selection={selection}
            open={openReq}
          />
          {/* The inspector only takes room when something is selected. */}
          {selection && (
            <Inspector
              selection={selection}
              onInspect={setSelection}
              onDeleted={() => {
                setSelection(null);
                setDocsRev((r) => r + 1);
              }}
              docsRev={docsRev}
            />
          )}
        </div>
      )}
    </div>
  );
}
