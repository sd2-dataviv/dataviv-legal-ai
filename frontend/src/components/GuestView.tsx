/**
 * The page someone outside the firm opens from a guest link (gap C4): one version of a draft, read only,
 * and, when the firm allows it, comments. No sign-in; the token from the link goes in a header.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError, when } from "../api";
import { guestApi, type GuestComment, type GuestPage } from "../collab-api";
import { MarkupView } from "./draftMarkup";

const NAME_KEY = "dv.guestName";

function problem(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) return "This link has expired or been withdrawn. Ask the firm for a new one.";
    if (e.status === 429) return "Too many requests from your connection. Wait a few minutes, then try again.";
    if (e.status === 0) return "The server cannot be reached. Check your connection, then try again.";
    if (e.detail) return e.detail;
  }
  return "Something went wrong. Try again in a moment.";
}

function readName(): string {
  try {
    return localStorage.getItem(NAME_KEY) ?? "";
  } catch {
    return "";
  }
}

export function GuestView(props: { token: string }) {
  const [page, setPage] = useState<GuestPage | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  const [name, setName] = useState(readName);
  const [body, setBody] = useState("");
  const [quote, setQuote] = useState<string | null>(null);
  const [replyTo, setReplyTo] = useState<GuestComment | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  const load = useCallback(async () => {
    try {
      setPage(await guestApi.view(props.token));
      setErr(null);
    } catch (e) {
      setErr(problem(e));
      setGone(e instanceof ApiError && e.status === 404);
    }
  }, [props.token]);

  useEffect(() => {
    document.title = "Shared draft";
    void load();
  }, [load]);

  function grab() {
    const s = window.getSelection()?.toString().trim() ?? "";
    if (s) setQuote(s.slice(0, 2000));
  }

  async function send() {
    setBusy(true);
    setErr(null);
    try {
      try {
        localStorage.setItem(NAME_KEY, name.trim());
      } catch {
        /* storage blocked: ask again next time */
      }
      setPage(await guestApi.comment(props.token, { name: name.trim(), body: body.trim(), quote, parent_id: replyTo?.id ?? null }));
      setBody("");
      setQuote(null);
      setReplyTo(null);
      setSent(true);
      setTimeout(() => setSent(false), 4000);
    } catch (e) {
      setErr(problem(e));
      setGone(e instanceof ApiError && e.status === 404);
    } finally {
      setBusy(false);
    }
  }

  if (!page) {
    return (
      <div className="guest-page">
        <header className="guest-top">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">Shared draft</span>
        </header>
        <main className="guest-main">{err ? <p className={`note ${gone ? "note-warn" : "note-error"}`}>{err}</p> : <p className="muted">Loading…</p>}</main>
      </div>
    );
  }

  const top = page.comments.filter((c) => !c.parent_id);
  const replies = (id: string) => page.comments.filter((c) => c.parent_id === id);

  return (
    <div className="guest-page">
      <header className="guest-top">
        <span className="brand-mark" aria-hidden="true" />
        <span className="brand-name">{page.firm_name}</span>
      </header>
      <main className="guest-main">
        <h1 className="guest-title">{page.title}</h1>
        <p className="muted">
          Shared with {page.label} · version {page.version_no} · link works until{" "}
          {new Date(page.expires_at).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })}
        </p>
        <p className="note">
          This is a draft for discussion, shared by {page.firm_name}. You can read it here{page.can_comment ? " and leave comments for the firm" : ""}.
          It cannot be changed from this page.
        </p>
        {err && <p className={`note ${gone ? "note-warn" : "note-error"}`}>{err}</p>}
        <div className="guest-layout">
          <article className="page guest-doc" onMouseUp={page.can_comment ? grab : undefined}>
            <MarkupView text={page.content} />
          </article>
          <aside className="guest-side">
            <h2>Comments</h2>
            {top.length === 0 && <p className="muted">No comments yet.</p>}
            <ol className="guest-comments">
              {top.map((c) => (
                <li key={c.id} className={c.from_firm ? "is-firm" : undefined}>
                  {c.quote && <blockquote>{c.quote}</blockquote>}
                  <p>{c.body}</p>
                  <span className="muted small">
                    {c.author_name}, {when(c.created_at)}
                  </span>
                  {replies(c.id).map((r) => (
                    <div key={r.id} className={`guest-reply ${r.from_firm ? "is-firm" : ""}`}>
                      <p>{r.body}</p>
                      <span className="muted small">
                        {r.author_name}, {when(r.created_at)}
                      </span>
                    </div>
                  ))}
                  {page.can_comment && (
                    <button className="link" onClick={() => setReplyTo(c)}>
                      Reply
                    </button>
                  )}
                </li>
              ))}
            </ol>
            {page.can_comment && !gone && (
              <div className="comment-new guest-form">
                <h3>{replyTo ? "Reply" : "Add a comment"}</h3>
                {replyTo && (
                  <p className="muted small">
                    Replying to {replyTo.author_name}.{" "}
                    <button className="link" onClick={() => setReplyTo(null)}>
                      Cancel
                    </button>
                  </p>
                )}
                <label className="field">
                  <span>Your name</span>
                  <input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} autoComplete="name" />
                </label>
                {quote ? (
                  <blockquote>
                    {quote}{" "}
                    <button className="link" onClick={() => setQuote(null)}>
                      remove
                    </button>
                  </blockquote>
                ) : (
                  !replyTo && <p className="muted small">To comment on a passage, select it in the draft first.</p>
                )}
                <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={4} maxLength={4000} aria-label="Comment" />
                <button className="btn btn-primary" disabled={busy || !name.trim() || !body.trim()} onClick={send}>
                  {busy ? "Sending…" : replyTo ? "Send reply" : "Send comment"}
                </button>
                {sent && <p className="note note-ok">Thank you. The firm can see your comment.</p>}
              </div>
            )}
          </aside>
        </div>
      </main>
    </div>
  );
}
