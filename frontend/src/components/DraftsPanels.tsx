/**
 * Panels of the Drafts tab for contracts and collaboration (gaps A1, C2–C6): starting a draft from a template,
 * the drafting studio or a Word file; Word export with tracked changes; comment threads with @mentions and
 * comments from outside the firm; several approvers and the firm's approval rules; guest links.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, errorText, when, type Identity, type MemberDetail } from "../api";
import { collab, rupees, type ApprovalMode, type Comment, type Draft, type DraftKind, type GuestLinkCreated, type Rule, type RuleInput } from "../collab-api";
import { studio } from "../studio-api";
import { useLoad } from "../hooks";
import { ErrorNote } from "./ui";

export const KINDS: { id: DraftKind; name: string }[] = [
  { id: "contract", name: "Contract" },
  { id: "notice", name: "Legal notice" },
  { id: "reply", name: "Reply to notice" },
  { id: "email", name: "Client email" },
  { id: "memo", name: "Internal memo" },
  { id: "other", name: "Other" },
];

export const APPROVER_STATUS: Record<string, string> = {
  pending: "waiting",
  approved: "approved",
  changes_requested: "asked for changes",
  not_needed: "not needed",
  withdrawn: "withdrawn",
};

const NEVER_APPROVE = ["paralegal", "client"];

type Run = (a: () => Promise<unknown>, after?: () => void) => Promise<void>;

export function Modal(props: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && props.onClose();
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [props]);
  return (
    <div className="dv-modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && props.onClose()}>
      <div className={`dv-modal ${props.wide ? "dv-modal-wide" : ""}`} role="dialog" aria-modal="true" aria-label={props.title}>
        <div className="dv-modal-head">
          <h2>{props.title}</h2>
          <button className="btn btn-small btn-quiet" onClick={props.onClose} aria-label="Close">
            Close
          </button>
        </div>
        <div className="dv-modal-body">{props.children}</div>
      </div>
    </div>
  );
}

function localDate(daysAhead: number): string {
  const t = new Date(Date.now() + daysAhead * 86400000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`;
}

function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

// --------------------------------------------------------------------------- new draft (A1, C2)

type Start = "menu" | "template" | "studio" | "word";

export function NewDraft(props: { matterId: string; onClose: () => void; onCreated: (id: string) => void }) {
  const [start, setStart] = useState<Start>("menu");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function make(action: () => Promise<{ id: string }>) {
    setBusy(true);
    setErr(null);
    try {
      props.onCreated((await action()).id);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="New draft" onClose={props.onClose} wide={start !== "menu"}>
      {err && <ErrorNote>{err}</ErrorNote>}
      {start === "menu" && (
        <div className="start-grid">
          <button
            className="start-card"
            disabled={busy}
            onClick={() => make(() => collab.createDraft(props.matterId, { title: "Untitled draft", kind: "other", content: "" }))}
          >
            <strong>Blank draft</strong>
            <span>Start from an empty page.</span>
          </button>
          <button className="start-card" onClick={() => setStart("template")}>
            <strong>From a contract template</strong>
            <span>An NDA, services agreement, lease and more, with numbered clauses to fill in.</span>
          </button>
          <button className="start-card" onClick={() => setStart("studio")}>
            <strong>From the drafting studio</strong>
            <span>Bring a studio document into this matter to edit it together, comment and approve it.</span>
          </button>
          <button className="start-card" onClick={() => setStart("word")}>
            <strong>Open a Word file</strong>
            <span>Upload a .docx, or pick one already in this matter.</span>
          </button>
        </div>
      )}
      {start !== "menu" && (
        <button className="link start-back" onClick={() => setStart("menu")}>
          ‹ Other ways to start
        </button>
      )}
      {start === "template" && <FromTemplate busy={busy} onPick={(key) => make(() => collab.createDraft(props.matterId, { template: key }))} />}
      {start === "studio" && (
        <FromStudio busy={busy} onPick={(id) => make(() => collab.fromStudio(props.matterId, { studio_document_id: id }))} />
      )}
      {start === "word" && (
        <FromWord
          matterId={props.matterId}
          busy={busy}
          onOpen={(file, docId, kind, title) => make(() => collab.importWord(props.matterId, file, docId, kind, title || undefined))}
        />
      )}
    </Modal>
  );
}

function FromTemplate(props: { busy: boolean; onPick: (key: string) => void }) {
  const list = useLoad(() => collab.templates(), []);
  return (
    <div className="start-list">
      {list.error && <ErrorNote>{list.error}</ErrorNote>}
      {list.loading && !list.data && <p className="muted">Loading…</p>}
      <ul>
        {(list.data ?? []).map((t) => (
          <li key={t.key}>
            <button className="start-item" disabled={props.busy} onClick={() => props.onPick(t.key)}>
              <strong>{t.name}</strong>
              <span className="muted">{t.description}</span>
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small">Templates are a starting point. Fill in the [square brackets] and check every clause.</p>
    </div>
  );
}

function FromStudio(props: { busy: boolean; onPick: (id: string) => void }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  useEffect(() => {
    const t = window.setTimeout(() => setQuery(q.trim()), 300);
    return () => window.clearTimeout(t);
  }, [q]);
  const list = useLoad(() => studio.documents({ q: query || undefined }), [query]);
  const done = (list.data ?? []).filter((x) => x.status === "complete");
  return (
    <div className="start-list">
      <input className="start-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search studio documents" aria-label="Search studio documents" />
      {list.error && <ErrorNote>{list.error}</ErrorNote>}
      {list.data && done.length === 0 && <p className="muted">No finished studio documents{query ? " match" : " yet"}.</p>}
      <ul>
        {done.map((x) => (
          <li key={x.id}>
            <button className="start-item" disabled={props.busy} onClick={() => props.onPick(x.id)}>
              <strong>{x.title}</strong>
              <span className="muted">
                {x.template_name} · {x.created_by.name}, {when(x.updated_at)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small">The studio document stays as it is. The draft is a copy that belongs to this matter.</p>
    </div>
  );
}

function FromWord(props: {
  matterId: string;
  busy: boolean;
  onOpen: (file: File | null, documentId: string | null, kind: DraftKind, title: string) => void;
}) {
  const docs = useLoad(() => api.documents(props.matterId), [props.matterId]);
  const words = (docs.data ?? []).filter((x) => x.title.toLowerCase().endsWith(".docx") && x.status !== "failed");
  const [file, setFile] = useState<File | null>(null);
  const [docId, setDocId] = useState("");
  const [kind, setKind] = useState<DraftKind>("contract");
  const [title, setTitle] = useState("");
  return (
    <div className="start-list form">
      <label className="field">
        <span>Upload a Word file (.docx)</span>
        <input
          type="file"
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
            setDocId("");
          }}
        />
      </label>
      <label className="field">
        <span>Or a Word file already in this matter</span>
        <select
          value={docId}
          onChange={(e) => {
            setDocId(e.target.value);
            if (e.target.value) setFile(null);
          }}
        >
          <option value="">{words.length ? "Choose a document" : "No Word files in this matter"}</option>
          {words.map((x) => (
            <option key={x.id} value={x.id}>
              {x.title}
            </option>
          ))}
        </select>
      </label>
      <div className="row">
        <label className="field grow">
          <span>Title (optional)</span>
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="The file name is used if left empty" />
        </label>
        <label className="field">
          <span>Type</span>
          <select value={kind} onChange={(e) => setKind(e.target.value as DraftKind)}>
            {KINDS.map((k) => (
              <option key={k.id} value={k.id}>
                {k.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="muted small">
        Text, bold words, numbered clauses and tables come across. Tracked changes in the file are accepted. Word comments, pictures, headers
        and footers are left out.
      </p>
      <div className="row">
        <button className="btn btn-primary" disabled={props.busy || (!file && !docId)} onClick={() => props.onOpen(file, docId || null, kind, title.trim())}>
          {props.busy ? "Opening…" : "Open as a draft"}
        </button>
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- Word in and out (C2)

export function WordExport(props: { d: Draft; onError: (e: string) => void }) {
  const { d } = props;
  const earlier = d.versions.filter((v) => v.version_no < d.current_version_no).map((v) => v.version_no);
  const [since, setSince] = useState<number>(earlier[0] ?? 0);
  useEffect(() => {
    if (!earlier.includes(since)) setSince(earlier[0] ?? 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [d.current_version_no]);
  const fail = (e: unknown) => props.onError(errorText(e));
  return (
    <div className="row editor-foot">
      <button className="btn btn-small" onClick={() => collab.exportWord(d.id).catch(fail)}>
        Export v{d.current_version_no} to Word
      </button>
      {d.approved_version_no && d.approved_version_no !== d.current_version_no && (
        <button className="btn btn-small" onClick={() => collab.exportWord(d.id, d.approved_version_no!).catch(fail)}>
          Export approved v{d.approved_version_no}
        </button>
      )}
      {earlier.length > 0 && (
        <span className="word-changes">
          <button className="btn btn-small" onClick={() => collab.exportWord(d.id, d.current_version_no, since).catch(fail)} title="Changes appear as Word tracked changes">
            Word with changes since
          </button>
          <select value={since} onChange={(e) => setSince(Number(e.target.value))} aria-label="Show changes since version">
            {earlier.map((n) => (
              <option key={n} value={n}>
                v{n}
              </option>
            ))}
          </select>
        </span>
      )}
    </div>
  );
}

export function ImportVersion(props: { d: Draft; disabled: boolean; run: Run }) {
  const input = useRef<HTMLInputElement>(null);
  const locked = props.d.status === "in_review";
  return (
    <div className="import-version">
      <input
        ref={input}
        type="file"
        hidden
        accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) void props.run(() => collab.importVersion(props.d.id, f, null));
        }}
      />
      <button
        className="btn btn-small"
        disabled={props.disabled || locked}
        title={locked ? "The draft is waiting for approval" : props.disabled ? "Save or discard your changes first" : undefined}
        onClick={() => input.current?.click()}
      >
        Import a Word file as the next version
      </button>
      <p className="muted small">For a file sent back to you, for example with the other side's tracked changes. Then compare it with the version before.</p>
    </div>
  );
}

// --------------------------------------------------------------------------- comments (C4, C5)

function authorOf(c: Comment): string {
  return c.author?.name ?? c.guest_name ?? "Someone";
}

export function Comments(props: { d: Draft; matterId: string; grab: () => string | null; run: Run }) {
  const { d } = props;
  const people = useLoad(() => api.people(props.matterId), [props.matterId]);
  const [body, setBody] = useState("");
  const [quote, setQuote] = useState<string | null>(null);
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [reply, setReply] = useState("");
  const top = d.comments.filter((c) => !c.parent_id);
  const replies = (id: string) => d.comments.filter((c) => c.parent_id === id);
  const names = (people.data?.members ?? []).map((m: MemberDetail) => m.name);

  const grab = () => {
    const q = props.grab();
    if (q) setQuote(q);
  };

  return (
    <div className="comments">
      {top.length === 0 && <p className="muted">No comments yet. Anyone on the matter can comment.</p>}
      <ol>
        {top.map((c) => {
          const thread = replies(c.id);
          return (
            <li key={c.id} className={`${c.resolved_at ? "is-resolved" : ""} ${c.external ? "is-external" : ""}`}>
              {c.external && (
                <p className="external-mark">
                  From outside the firm: {c.guest_name}
                  {c.guest_link_label ? ` (${c.guest_link_label})` : ""}
                </p>
              )}
              {c.quote && <blockquote>{c.quote}</blockquote>}
              <p>{c.body}</p>
              <div className="row">
                <span className="muted">
                  {authorOf(c)} on v{c.version_no}, {when(c.created_at)}
                </span>
                <span className="toolbar-gap" />
                {!c.resolved_at && (
                  <button className="link" onClick={() => setReplyTo(replyTo === c.id ? null : c.id)}>
                    Reply
                  </button>
                )}
                {c.resolved_at ? (
                  <span className="muted">Resolved by {c.resolved_by?.name}</span>
                ) : (
                  <button className="link" onClick={() => props.run(() => collab.resolveComment(d.id, c.id))}>
                    Resolve
                  </button>
                )}
              </div>
              {thread.length > 0 && (
                <ol className="replies">
                  {thread.map((r) => (
                    <li key={r.id} className={r.external ? "is-external" : undefined}>
                      {r.external && <p className="external-mark">From outside the firm: {r.guest_name}</p>}
                      <p>{r.body}</p>
                      <span className="muted">
                        {authorOf(r)}, {when(r.created_at)}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
              {replyTo === c.id && (
                <div className="comment-new reply-box">
                  {c.external && <p className="note note-warn small">Your reply will be shown to {c.guest_name}.</p>}
                  <textarea value={reply} onChange={(e) => setReply(e.target.value)} rows={2} placeholder="Write a reply" aria-label="Reply" />
                  <div className="row">
                    <button
                      className="btn btn-small btn-primary"
                      disabled={!reply.trim()}
                      onClick={() =>
                        props.run(
                          () => collab.comment(d.id, reply.trim(), null, c.id),
                          () => {
                            setReply("");
                            setReplyTo(null);
                          },
                        )
                      }
                    >
                      Reply
                    </button>
                    <button className="btn btn-small btn-quiet" onClick={() => setReplyTo(null)}>
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
      <div className="comment-new">
        {quote ? (
          <blockquote>
            {quote}{" "}
            <button className="link" onClick={() => setQuote(null)}>
              remove
            </button>
          </blockquote>
        ) : (
          <button className="link" onMouseDown={grab}>
            Quote the text selected in the draft
          </button>
        )}
        <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={3} placeholder="Add a comment" aria-label="Comment" />
        <p className="muted small">Type @Name to notify someone on the matter.</p>
        {names.length > 0 && (
          <div className="mention-chips" aria-label="People on this matter">
            {names.map((n) => (
              <button key={n} className="who-chip" onClick={() => setBody((b) => `${b}${b && !b.endsWith(" ") ? " " : ""}@${n} `)}>
                @{n}
              </button>
            ))}
          </div>
        )}
        <button
          className="btn btn-small btn-primary"
          disabled={!body.trim()}
          onClick={() =>
            props.run(
              () => collab.comment(d.id, body.trim(), quote, null),
              () => {
                setBody("");
                setQuote(null);
              },
            )
          }
        >
          Comment
        </button>
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- approval (C6)

export function ApprovalList(props: { d: Draft }) {
  const { d } = props;
  return (
    <ol className="ver-list">
      {d.reviews.length === 0 && <p className="muted">No approval requests yet.</p>}
      {d.reviews.map((r) => (
        <li key={r.id}>
          <div className="ver-head">
            <strong>v{r.version_no}</strong>
            <span className={`chip chip-r-${r.status}`}>{r.status.replace("_", " ")}</span>
            <span className="muted">{when(r.created_at)}</span>
          </div>
          <p className="ver-note">
            {r.requested_by.name} asked for approval{r.message ? `: “${r.message}”` : "."}
          </p>
          {r.groups.length > 0 && (
            <ul className="group-list">
              {r.groups.map((g) => (
                <li key={g.key} className={g.satisfied ? "is-done" : undefined}>
                  <span aria-hidden="true">{g.satisfied ? "✓" : "○"}</span> {g.key === "chosen" ? "Chosen approvers" : `Firm rule: ${g.label}`} ·{" "}
                  {g.mode === "all" ? "all of them" : "any one of them"}
                </li>
              ))}
            </ul>
          )}
          <ul className="approver-list">
            {(r.approvers.length ? r.approvers : [{ user: r.reviewer, status: r.status === "pending" ? "pending" : r.status, note: null, decided_at: r.decided_at, groups: [] }]).map(
              (a) => (
                <li key={a.user.id}>
                  <span className={`chip chip-a-${a.status}`}>{APPROVER_STATUS[a.status] ?? a.status}</span> {a.user.name}
                  {a.decided_at && a.status !== "pending" ? <span className="muted"> · {when(a.decided_at)}</span> : null}
                  {a.note && <span className="ver-note"> · “{a.note}”</span>}
                </li>
              ),
            )}
          </ul>
          {r.decision_note && !r.approvers.some((a) => a.note === r.decision_note) && <p className="ver-note">Note: {r.decision_note}</p>}
        </li>
      ))}
    </ol>
  );
}

export function AskApproval(props: {
  d: Draft;
  matterId: string;
  who: Identity;
  busy: boolean;
  run: Run;
  onClose: () => void;
}) {
  const people = useLoad(() => api.people(props.matterId), [props.matterId]);
  const required = useLoad(() => collab.required(props.d.id), [props.d.id, props.d.contract_type, props.d.contract_value, props.d.kind]);
  const approvers = (people.data?.members ?? []).filter(
    (m: MemberDetail) =>
      (m.matter_role === "lead" || m.matter_role === "partner") && m.user_id !== props.who.user_id && !NEVER_APPROVE.includes(m.firm_role),
  );
  const [chosen, setChosen] = useState<string[]>([]);
  const [mode, setMode] = useState<ApprovalMode>("any");
  const [message, setMessage] = useState("");
  const rules = required.data?.groups ?? [];
  const problems = required.data?.problems ?? [];
  const canSend = !props.busy && problems.length === 0 && (chosen.length > 0 || rules.length > 0) && !required.loading;

  return (
    <div className="banner ask-approval">
      <p>
        <strong>Who should approve version {props.d.current_version_no}?</strong>
      </p>
      <div className="approver-picks">
        {approvers.map((m) => (
          <label key={m.user_id} className="check">
            <input
              type="checkbox"
              checked={chosen.includes(m.user_id)}
              onChange={(e) => setChosen((c) => (e.target.checked ? [...c, m.user_id] : c.filter((x) => x !== m.user_id)))}
            />{" "}
            {m.name} ({m.matter_role})
          </label>
        ))}
      </div>
      {people.data && approvers.length === 0 && <p className="muted">Nobody else on this matter is a lead or partner. Add one on the People tab.</p>}
      {chosen.length > 1 && (
        <div className="row" role="radiogroup" aria-label="How many must approve">
          <label className="check">
            <input type="radio" checked={mode === "any"} onChange={() => setMode("any")} /> Any one of them
          </label>
          <label className="check">
            <input type="radio" checked={mode === "all"} onChange={() => setMode("all")} /> All of them
          </label>
        </div>
      )}
      {rules.length > 0 && (
        <div className="rule-adds">
          <p className="muted small">The firm's approval rules for this contract also need:</p>
          <ul className="group-list">
            {rules.map((g) => (
              <li key={g.key}>
                <strong>{g.label}</strong> · {g.mode === "all" ? "all of" : "any one of"}: {(required.data?.people[g.key] ?? []).map((p) => p.name).join(", ")}
              </li>
            ))}
          </ul>
        </div>
      )}
      {problems.map((p) => (
        <p key={p} className="note note-warn small">
          {p}
        </p>
      ))}
      {required.error && <ErrorNote>{required.error}</ErrorNote>}
      <div className="row">
        <input className="grow" value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Message (optional)" maxLength={2000} />
        <button
          className="btn btn-primary"
          disabled={!canSend}
          onClick={() =>
            props.run(() => collab.requestReview(props.d.id, { reviewer_ids: chosen, mode, message: message.trim() || undefined }), props.onClose)
          }
        >
          Send for approval
        </button>
        <button className="btn btn-quiet" onClick={props.onClose}>
          Cancel
        </button>
      </div>
      {chosen.length === 0 && rules.length === 0 && <p className="muted small">Choose at least one approver.</p>}
    </div>
  );
}

// --------------------------------------------------------------------------- the firm's approval rules (C6)

const EMPTY_RULE: RuleInput = {
  name: "",
  contract_type: null,
  min_value: null,
  approver_roles: [],
  approver_ids: [],
  mode: "any",
  active: true,
};

function describeRule(r: Rule): string {
  const what = `${r.contract_type ? `${r.contract_type} contracts` : "Contracts of any type"}${r.min_value !== null ? ` worth ${rupees(r.min_value)} or more` : ""}`;
  const roles = r.approver_roles.map((x) => (x === "lead" ? "the matter lead" : "a partner on the matter"));
  const who = [...roles, ...r.approvers.map((p) => p.name)];
  return `${what} need ${r.mode === "all" ? "all of" : "one of"}: ${who.join(", ")}.`;
}

export function RulesPanel(props: { onClose: () => void }) {
  const [rev, setRev] = useState(0);
  const rules = useLoad(() => collab.rules(), [rev]);
  const users = useLoad(() => api.users(), []);
  const templates = useLoad(() => collab.templates(), []);
  const [editing, setEditing] = useState<{ id: string | null; rule: RuleInput } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const eligible = (users.data ?? []).filter((u) => !NEVER_APPROVE.includes(u.role));

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setErr(null);
    try {
      await action();
      setEditing(null);
      setRev((r) => r + 1);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const e = editing?.rule;
  const set = (patch: Partial<RuleInput>) => setEditing((x) => (x ? { ...x, rule: { ...x.rule, ...patch } } : x));

  return (
    <Modal title="Approval rules for contracts" onClose={props.onClose} wide>
      <p className="muted">
        When a contract draft is sent for approval, every rule that matches its type and value adds its approvers. Approvers must be a lead or
        partner on the matter. Paralegals never approve.
      </p>
      {rules.error && <ErrorNote>{rules.error}</ErrorNote>}
      {err && <ErrorNote>{err}</ErrorNote>}
      {!editing && (
        <>
          <ul className="rule-list">
            {(rules.data ?? []).map((r) => (
              <li key={r.id} className={r.active ? undefined : "is-off"}>
                <div className="ver-head">
                  <strong>{r.name}</strong>
                  {!r.active && <span className="tag">off</span>}
                  <span className="toolbar-gap" />
                  <button
                    className="link"
                    onClick={() =>
                      setEditing({
                        id: r.id,
                        rule: {
                          name: r.name,
                          contract_type: r.contract_type,
                          min_value: r.min_value,
                          approver_roles: r.approver_roles,
                          approver_ids: r.approver_ids,
                          mode: r.mode,
                          active: r.active,
                        },
                      })
                    }
                  >
                    Change
                  </button>
                  <button className="link btn-danger-text" disabled={busy} onClick={() => window.confirm(`Delete the rule “${r.name}”?`) && act(() => collab.deleteRule(r.id))}>
                    Delete
                  </button>
                </div>
                <p className="ver-note">{describeRule(r)}</p>
                <p className="muted small">
                  Changed by {r.updated_by.name}, {when(r.updated_at)}
                </p>
              </li>
            ))}
          </ul>
          {rules.data && rules.data.length === 0 && <p className="muted">No rules yet. Contracts go to whoever the author chooses.</p>}
          <button className="btn btn-primary" onClick={() => setEditing({ id: null, rule: { ...EMPTY_RULE } })}>
            New rule
          </button>
        </>
      )}
      {e && (
        <div className="form rule-form">
          <label className="field">
            <span>Name</span>
            <input value={e.name} onChange={(x) => set({ name: x.target.value })} maxLength={120} placeholder="e.g. Contracts over ₹1 crore" />
          </label>
          <div className="row">
            <label className="field grow">
              <span>Contract type (empty: any type)</span>
              <input list="dv-rule-types" value={e.contract_type ?? ""} onChange={(x) => set({ contract_type: x.target.value || null })} maxLength={60} />
              <datalist id="dv-rule-types">
                {[...new Set((templates.data ?? []).map((t) => t.contract_type))].map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
            </label>
            <label className="field grow">
              <span>Value of at least ₹ (empty: any value)</span>
              <input
                inputMode="decimal"
                value={e.min_value === null ? "" : String(e.min_value)}
                onChange={(x) => set({ min_value: x.target.value.replace(/[₹,\s]/g, "") || null })}
              />
            </label>
          </div>
          <fieldset className="rule-who">
            <legend>Who must approve</legend>
            {(["lead", "partner"] as const).map((role) => (
              <label key={role} className="check">
                <input
                  type="checkbox"
                  checked={e.approver_roles.includes(role)}
                  onChange={(x) =>
                    set({ approver_roles: x.target.checked ? [...e.approver_roles, role] : e.approver_roles.filter((y) => y !== role) })
                  }
                />{" "}
                {role === "lead" ? "The matter lead" : "Partners on the matter"}
              </label>
            ))}
            <div className="rule-people">
              {eligible.map((u) => (
                <label key={u.id} className="check">
                  <input
                    type="checkbox"
                    checked={e.approver_ids.includes(u.id)}
                    onChange={(x) => set({ approver_ids: x.target.checked ? [...e.approver_ids, u.id] : e.approver_ids.filter((y) => y !== u.id) })}
                  />{" "}
                  {u.name}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="row" role="radiogroup" aria-label="How many must approve">
            <label className="check">
              <input type="radio" checked={e.mode === "any"} onChange={() => set({ mode: "any" })} /> Any one of them
            </label>
            <label className="check">
              <input type="radio" checked={e.mode === "all"} onChange={() => set({ mode: "all" })} /> All of them
            </label>
            <span className="toolbar-gap" />
            <label className="check">
              <input type="checkbox" checked={e.active} onChange={(x) => set({ active: x.target.checked })} /> Rule is on
            </label>
          </div>
          <div className="row">
            <button
              className="btn btn-primary"
              disabled={busy || !e.name.trim() || (e.approver_roles.length === 0 && e.approver_ids.length === 0)}
              onClick={() => act(() => (editing!.id ? collab.updateRule(editing!.id, e) : collab.createRule(e)))}
            >
              Save rule
            </button>
            <button className="btn btn-quiet" onClick={() => setEditing(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </Modal>
  );
}

// --------------------------------------------------------------------------- guest links (C4)

export function GuestLinks(props: { d: Draft; canShare: boolean; run: Run }) {
  const { d } = props;
  const [label, setLabel] = useState("");
  const [until, setUntil] = useState(localDate(14));
  const [canComment, setCanComment] = useState(true);
  const [made, setMade] = useState<GuestLinkCreated | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const url = made ? `${window.location.origin}${window.location.pathname}#/guest/${made.token}` : "";

  async function create() {
    setBusy(true);
    setErr(null);
    try {
      const out = await collab.createGuestLink(d.id, { label: label.trim(), expires_on: until, can_comment: canComment });
      setMade(out);
      setCopied(false);
      setLabel("");
      await props.run(async () => undefined);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="guest-links">
      <p className="muted small">
        A guest link lets a client or the other side read one version of this draft and, if you allow it, comment. They never see your team's
        comments, other versions or the matter's documents.
      </p>
      {made && (
        <div className="note note-ok guest-made">
          <p>
            <strong>Link for {made.link.label}</strong>. Copy it now: it will not be shown again.
          </p>
          <input readOnly value={url} onFocus={(e) => e.target.select()} aria-label="Guest link" />
          <div className="row">
            <button className="btn btn-small btn-primary" onClick={copy}>
              {copied ? "Copied" : "Copy"}
            </button>
            <button className="btn btn-small btn-quiet" onClick={() => setMade(null)}>
              Done
            </button>
          </div>
        </div>
      )}
      {props.canShare && !made && (
        <div className="form guest-new">
          <label className="field">
            <span>Who is it for?</span>
            <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={200} placeholder="e.g. Zenith Ltd (their counsel)" />
          </label>
          <label className="field">
            <span>Works until</span>
            <input type="date" value={until} min={localDate(0)} max={localDate(30)} onChange={(e) => setUntil(e.target.value)} />
          </label>
          <label className="check">
            <input type="checkbox" checked={canComment} onChange={(e) => setCanComment(e.target.checked)} /> They can comment
          </label>
          <button className="btn btn-small btn-primary" disabled={busy || !label.trim() || !until} onClick={create}>
            Make a link to v{d.current_version_no}
          </button>
          <p className="muted small">At most 30 days. Unsaved changes are not shared: save a version first.</p>
        </div>
      )}
      {err && <ErrorNote>{err}</ErrorNote>}
      {d.guest_links.length > 0 && (
        <ol className="ver-list">
          {d.guest_links.map((l) => {
            const state = l.revoked_at ? "withdrawn" : l.active ? "active" : "expired";
            return (
              <li key={l.id} className={state !== "active" ? "is-off" : undefined}>
                <div className="ver-head">
                  <strong>{l.label}</strong>
                  <span className={`chip chip-link-${state}`}>{state === "active" ? "Active" : state === "expired" ? "Expired" : "Withdrawn"}</span>
                </div>
                <p className="ver-note muted">
                  Shows v{l.version_no} · {l.can_comment ? "can comment" : "read only"} · {state === "active" ? "works until" : "ended"}{" "}
                  {day(l.revoked_at ?? l.expires_at)}
                </p>
                <p className="ver-note muted">
                  {l.views ? `Opened ${l.views} time${l.views === 1 ? "" : "s"}, last ${when(l.last_seen_at ?? l.created_at)}` : "Not opened yet"} · made by{" "}
                  {l.created_by.name}
                </p>
                {state === "active" && props.canShare && (
                  <div className="row">
                    {l.version_no < d.current_version_no && (
                      <button className="link" onClick={() => props.run(() => collab.shareLatest(d.id, l.id))}>
                        Show them the newest version (v{d.current_version_no})
                      </button>
                    )}
                    <button
                      className="link btn-danger-text"
                      onClick={() => window.confirm(`Withdraw the link for ${l.label}? It stops working at once.`) && props.run(() => collab.revokeGuestLink(d.id, l.id))}
                    >
                      Withdraw
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {!props.canShare && d.guest_links.length === 0 && <p className="muted">Nothing is shared outside the firm.</p>}
    </div>
  );
}
