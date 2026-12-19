/**
 * The bell in the top bar (gap C5): unread notifications (approval requests, comments, replies, mentions,
 * decisions) and everything waiting for my approval, each one a click away.
 */
import { useEffect, useRef, useState } from "react";
import { errorText, when } from "../api";
import { collab, openLink, type Notification, type WaitingApproval } from "../collab-api";
import { useInterval } from "../hooks";

const SUBJECT: Record<WaitingApproval["subject"], string> = {
  draft: "Draft",
  workflow: "Workflow step",
  agent: "Agent action",
};

export function NotificationBell(props: { who: string }) {
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"news" | "approve">("news");
  const [items, setItems] = useState<Notification[] | null>(null);
  const [waiting, setWaiting] = useState<WaitingApproval[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  const count = () =>
    collab
      .unreadCount()
      .then((r) => setUnread(r.unread))
      .catch(() => {
        /* the request log shows it; try again at the next poll */
      });
  const approvals = () =>
    collab
      .waiting()
      .then(setWaiting)
      .catch(() => {
        /* as above */
      });

  async function loadAll() {
    try {
      const [list, todo] = await Promise.all([collab.notifications(50), collab.waiting()]);
      setItems(list.items);
      setUnread(list.unread);
      setWaiting(todo);
      setErr(null);
    } catch (e) {
      setErr(errorText(e));
    }
  }

  useEffect(() => {
    setItems(null);
    void count();
    void approvals();
    const focus = () => {
      void count();
      void approvals();
    };
    window.addEventListener("focus", focus);
    return () => window.removeEventListener("focus", focus);
  }, [props.who]);
  useInterval(() => void count(), 30000, true);
  useInterval(() => void approvals(), 120000, true);
  useInterval(() => void loadAll(), 30000, open);

  useEffect(() => {
    if (!open) return;
    void loadAll();
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  async function openItem(n: Notification) {
    setOpen(false);
    if (!n.read_at) {
      setUnread((u) => Math.max(0, u - 1));
      setItems((xs) => xs?.map((x) => (x.id === n.id ? { ...x, read_at: new Date().toISOString() } : x)) ?? null);
      await collab.markRead(n.id).catch(() => undefined);
    }
    if (n.link) openLink(n.link);
  }

  async function readAll() {
    try {
      await collab.markAllRead();
      setUnread(0);
      setItems((xs) => xs?.map((x) => (x.read_at ? x : { ...x, read_at: new Date().toISOString() })) ?? null);
    } catch (e) {
      setErr(errorText(e));
    }
  }

  const todo = waiting?.length ?? 0;
  const badge = unread;
  return (
    <div className="bell" ref={box}>
      <button
        className="bell-button"
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={unread ? `${unread} unread` : "Notifications"}
        aria-label={`Notifications${unread ? `, ${unread} unread` : ""}${todo ? `, ${todo} to approve` : ""}`}
      >
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
          <path
            d="M12 3a6 6 0 0 0-6 6v3.6l-1.7 2.9A1 1 0 0 0 5.2 17h13.6a1 1 0 0 0 .9-1.5L18 12.6V9a6 6 0 0 0-6-6zm0 18a2.5 2.5 0 0 0 2.4-2h-4.8a2.5 2.5 0 0 0 2.4 2z"
            fill="currentColor"
          />
        </svg>
        {badge > 0 && <span className="bell-count">{badge > 99 ? "99+" : badge}</span>}
        {badge === 0 && todo > 0 && <span className="bell-dot" aria-hidden="true" />}
      </button>
      {open && (
        <div className="bell-panel" role="dialog" aria-label="Notifications">
          <nav className="bell-tabs" role="tablist">
            <button role="tab" aria-selected={tab === "news"} className={`tab ${tab === "news" ? "is-on" : ""}`} onClick={() => setTab("news")}>
              Notifications{unread ? ` (${unread})` : ""}
            </button>
            <button role="tab" aria-selected={tab === "approve"} className={`tab ${tab === "approve" ? "is-on" : ""}`} onClick={() => setTab("approve")}>
              To approve{todo ? ` (${todo})` : ""}
            </button>
          </nav>
          {err && <p className="note note-error">{err}</p>}
          {tab === "news" && (
            <>
              {items === null && !err && <p className="muted bell-empty">Loading…</p>}
              {items && items.length === 0 && <p className="muted bell-empty">Nothing yet. You will see approval requests, comments and mentions here.</p>}
              {items && items.length > 0 && (
                <>
                  <ul className="bell-list">
                    {items.map((n) => (
                      <li key={n.id}>
                        <button className={`bell-item ${n.read_at ? "" : "is-unread"}`} onClick={() => openItem(n)}>
                          <span className="bell-title">{n.title}</span>
                          {n.body && <span className="bell-body">{n.body}</span>}
                          <span className="muted small">{when(n.created_at)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                  {unread > 0 && (
                    <button className="link bell-readall" onClick={readAll}>
                      Mark all as read
                    </button>
                  )}
                </>
              )}
            </>
          )}
          {tab === "approve" && (
            <>
              {waiting === null && <p className="muted bell-empty">Loading…</p>}
              {waiting && waiting.length === 0 && <p className="muted bell-empty">Nothing is waiting for your approval.</p>}
              {waiting && waiting.length > 0 && (
                <ul className="bell-list">
                  {waiting.map((w) => (
                    <li key={`${w.subject}-${w.id}`} className="bell-approval">
                      <div>
                        <span className="tag">{SUBJECT[w.subject]}</span> <strong>{w.title}</strong>
                        {w.version_no ? <span className="muted"> · v{w.version_no}</span> : null}
                      </div>
                      <div className="muted small">
                        {w.matter_title} · asked by {w.requested_by.name}, {when(w.requested_at)}
                      </div>
                      {w.message && <div className="bell-body">“{w.message}”</div>}
                      <button
                        className="btn btn-small btn-primary"
                        onClick={() => {
                          setOpen(false);
                          openLink(w.link);
                        }}
                      >
                        Open
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
