// Drafting studio add-on: write contracts, legal notices, affidavits, letters and other documents from a
// template and the lawyer's facts. A document is kept in a matter (its members see it) or kept private to its
// owner, who can share it. Every saved edit is kept; download as Word; check against a playbook.

import { useMemo, useRef, useState, type FormEvent } from "react";
import { api, errorText, when, type Identity, type Matter } from "../api";
import { useLoad } from "../hooks";
import {
  isEditConflict,
  studio,
  type ShareAccess,
  type StudioDetail,
  type StudioDoc,
  type StudioEvent,
  type StudioSaveDetail,
  type StudioTemplate,
} from "../studio-api";
import { ClausesPanel } from "./ClausesPanel";
import { Empty, ErrorNote } from "./ui";
import "./studio.css";

type Live = { id: string | null; title: string; text: string; notice: string | null; error: string | null };

const STATUS_TEXT: Record<string, string> = { streaming: "Writing", complete: "Ready", failed: "Failed" };

export function DraftingStudio({ who }: { who: Identity }) {
  const templates = useLoad(() => studio.templates(), []);
  const matters = useLoad(() => api.matters(), []);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [mine, setMine] = useState(false);
  const [rev, setRev] = useState(0);
  const history = useLoad(() => studio.documents({ q: query || undefined, mine }), [query, mine, rev]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [live, setLive] = useState<Live | null>(null);
  const [writing, setWriting] = useState(false);

  /** Shared by "write" and "revise": follow the stream, then open the stored document. */
  const follow = async (start: (onEvent: (e: StudioEvent) => void) => Promise<void>, title: string) => {
    setWriting(true);
    setLive({ id: null, title, text: "", notice: null, error: null });
    try {
      await start((e) => {
        if (e.type === "meta") {
          setOpenId(e.data.document_id);
          setLive((l) => l && { ...l, id: e.data.document_id, title: e.data.title });
          setRev((r) => r + 1);
        } else if (e.type === "delta") setLive((l) => l && { ...l, text: l.text + e.data.text, notice: null });
        else if (e.type === "notice") setLive((l) => l && { ...l, notice: e.data.text });
        else if (e.type === "error") setLive((l) => l && { ...l, error: e.data.detail });
        else if (e.type === "done") setLive(null);
      });
    } catch (err) {
      setLive((l) => (l ? { ...l, error: errorText(err) } : l));
    } finally {
      setWriting(false);
      setRev((r) => r + 1);
    }
  };

  if (templates.error) {
    return (
      <div className="studio studio-blocked">
        <ErrorNote>Drafting studio unavailable: {templates.error}</ErrorNote>
      </div>
    );
  }

  // Matters a person can file a document under: those they may change (not viewers)
  const fileable = (matters.data ?? []).filter((m) => m.my_role && m.my_role !== "viewer" && m.status !== "closed");

  return (
    <div className="studio">
      <aside className="studio-rail" aria-label="Studio documents">
        <button
          className="btn btn-primary studio-new"
          onClick={() => {
            setOpenId(null);
            setLive(null);
          }}
          disabled={writing}
        >
          New document
        </button>
        <form
          className="studio-search"
          onSubmit={(e) => {
            e.preventDefault();
            setQuery(search.trim());
          }}
        >
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search parties, titles, text"
            aria-label="Search studio documents"
          />
          <label className="studio-mine">
            <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Mine only
          </label>
        </form>
        <p className="studio-rail-head">Documents you can see{history.data ? ` · ${history.data.length}` : ""}</p>
        {history.error && <ErrorNote>{history.error}</ErrorNote>}
        {history.data && history.data.length === 0 && (
          <p className="muted studio-rail-empty">{query ? "Nothing matches." : "No documents yet."}</p>
        )}
        <ul className="studio-list">
          {(history.data ?? []).map((d) => (
            <HistoryItem key={d.id} doc={d} on={openId !== null && d.family_id === familyOf(openId, history.data)} onOpen={() => setOpenId(d.id)} />
          ))}
        </ul>
      </aside>

      <section className="studio-main">
        {openId === null && live === null ? (
          <Composer
            templates={templates.data ?? []}
            matters={fileable}
            loading={templates.loading}
            busy={writing}
            onWrite={(body, title) => follow((cb) => studio.generate(body, cb), title)}
          />
        ) : (
          <DocView
            key={openId ?? "pending"}
            id={openId}
            live={live && (live.id === null || live.id === openId) ? live : null}
            who={who}
            matters={fileable}
            rev={rev}
            busy={writing}
            onOpen={setOpenId}
            onChanged={() => setRev((r) => r + 1)}
            onDeleted={() => {
              setOpenId(null);
              setRev((r) => r + 1);
            }}
            onRevise={(id, change, title) => follow((cb) => studio.revise(id, change, cb), title)}
          />
        )}
      </section>
    </div>
  );
}

function familyOf(id: string, docs: StudioDoc[] | null): string {
  return docs?.find((d) => d.id === id)?.family_id ?? id;
}

/** Where the document is kept and who sees it, in a few words. */
function placeText(doc: StudioDoc): string {
  if (doc.matter_title) return doc.matter_title;
  return doc.shared ? "Shared" : "Only you";
}

function HistoryItem({ doc, on, onOpen }: { doc: StudioDoc; on: boolean; onOpen: () => void }) {
  return (
    <li>
      <button className={`studio-item ${on ? "is-on" : ""}`} onClick={onOpen}>
        <span className="studio-item-title">{doc.title}</span>
        <span className="studio-item-meta">
          <span className={`chip chip-s-${doc.status}`}>{STATUS_TEXT[doc.status] ?? doc.status}</span>
          {doc.template_name}
          {doc.versions > 1 && <> · v{doc.versions}</>}
        </span>
        <span className="studio-item-meta">
          {doc.created_by.name} · {when(doc.updated_at)}
        </span>
        <span className="studio-item-meta studio-item-place">
          {doc.matter_id ? "Matter: " : ""}
          {doc.owner && !doc.matter_id && doc.owner.id !== doc.created_by.id ? `${doc.owner.name}'s · ` : ""}
          {placeText(doc)}
        </span>
      </button>
    </li>
  );
}

// ---------------------------------------------------------------- composer

function Composer(props: {
  templates: StudioTemplate[];
  matters: Matter[];
  loading: boolean;
  busy: boolean;
  onWrite: (
    body: { template: string; title?: string; inputs: Record<string, string>; instructions: string; matter_id?: string | null },
    title: string,
  ) => void;
}) {
  const [key, setKey] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [title, setTitle] = useState("");
  const [instructions, setInstructions] = useState("");
  const [matterId, setMatterId] = useState("");
  const t = props.templates.find((x) => x.key === key) ?? null;
  const groups = useMemo(() => {
    const m = new Map<string, StudioTemplate[]>();
    props.templates.forEach((x) => m.set(x.category, [...(m.get(x.category) ?? []), x]));
    return [...m.entries()];
  }, [props.templates]);

  if (!t) {
    return (
      <div className="studio-pad">
        <h1 className="work-title">Drafting studio</h1>
        <p className="work-meta">
          Write a contract, legal notice, reply, affidavit, power of attorney, opinion or letter from your own facts. No
          matter or documents needed; anything you leave out becomes a [placeholder] to fill in. Every document is a
          first draft for a lawyer to review.
        </p>
        {props.loading && <p className="muted">Loading document types…</p>}
        {groups.map(([category, list]) => (
          <div key={category} className="studio-group">
            <h2 className="studio-group-title">{category}</h2>
            <div className="studio-cards">
              {list.map((x) => (
                <button
                  key={x.key}
                  className="studio-card"
                  onClick={() => {
                    setKey(x.key);
                    setValues({});
                    setTitle("");
                    setInstructions("");
                  }}
                >
                  <span className="studio-card-name">{x.name}</span>
                  <span className="studio-card-desc">{x.description}</span>
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    );
  }

  const missing = t.fields.filter((f) => f.required && !(values[f.key] ?? "").trim());
  const ready = missing.length === 0 || instructions.trim().length > 0;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!ready || props.busy) return;
    const inputs = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim()));
    props.onWrite(
      { template: t.key, title: title.trim() || undefined, inputs, instructions, matter_id: matterId || null },
      title.trim() || t.name,
    );
  };

  return (
    <form className="studio-pad studio-form" onSubmit={submit}>
      <button type="button" className="btn btn-quiet btn-small studio-back" onClick={() => setKey(null)}>
        ← All document types
      </button>
      <h1 className="work-title">{t.name}</h1>
      <p className="work-meta">{t.description}</p>
      <label className="field">
        <span>Title (optional)</span>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t.name} maxLength={300} />
      </label>
      <label className="field">
        <span>Keep it in</span>
        <select value={matterId} onChange={(e) => setMatterId(e.target.value)}>
          <option value="">My documents (only me, until I share it)</option>
          {props.matters.map((m) => (
            <option key={m.id} value={m.id}>
              Matter: {m.title}
            </option>
          ))}
        </select>
        <small className="muted">
          {matterId ? "Everyone on the matter can see it; viewers can only read it." : "You can share it with colleagues later."}
        </small>
      </label>
      <div className="studio-fields">
        {t.fields.map((f) => (
          <label key={f.key} className={`field ${f.long ? "studio-field-long" : ""}`}>
            <span>
              {f.label}
              {f.required && <em className="studio-req"> required</em>}
            </span>
            {f.long ? (
              <textarea
                rows={3}
                value={values[f.key] ?? ""}
                placeholder={f.hint}
                maxLength={6000}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              />
            ) : (
              <input
                value={values[f.key] ?? ""}
                placeholder={f.hint}
                maxLength={6000}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              />
            )}
          </label>
        ))}
      </div>
      <label className="field">
        <span>Instructions</span>
        <textarea
          rows={4}
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
          placeholder="Anything else: clauses to include or leave out, tone, length, special facts…"
          maxLength={8000}
        />
      </label>
      <div className="studio-actions">
        <button className="btn btn-primary" type="submit" disabled={!ready || props.busy}>
          {props.busy ? "Writing…" : "Write document"}
        </button>
        {!ready && (
          <span className="muted">
            Fill in {missing.map((f) => f.label).join(", ")}, or describe the document in the instructions.
          </span>
        )}
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- document view

type Side = "none" | "clauses" | "history" | "sharing";
type Clash = { message: string; theirs: StudioDetail; showing: boolean };

function DocView(props: {
  id: string | null;
  live: Live | null;
  who: Identity;
  matters: Matter[];
  rev: number;
  busy: boolean;
  onOpen: (id: string) => void;
  onChanged: () => void;
  onDeleted: () => void;
  onRevise: (id: string, change: string, title: string) => void;
}) {
  const doc = useLoad(props.id ? () => studio.document(props.id!) : null, [props.id, props.rev]);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [base, setBase] = useState(1); // the saved version the edit started from
  const [clash, setClash] = useState<Clash | null>(null);
  const [side, setSide] = useState<Side>("none");
  const [change, setChange] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const editor = useRef<HTMLTextAreaElement>(null);
  const d: StudioDetail | null = doc.data && doc.data.id === props.id ? doc.data : null;
  const streaming = !!props.live && !props.live.error;
  const text = streaming || (props.live && !d) ? props.live!.text : (d?.content ?? "");
  const mayEdit = !!d && d.can_edit;

  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setSaving(true);
    setMsg(null);
    try {
      await fn();
      if (done) setMsg(done);
    } catch (err) {
      setMsg(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  const startEditing = () => {
    if (!d) return;
    setDraft(d.content);
    setBase(d.edit_version);
    setClash(null);
    setEditing(true);
  };

  /** Save the edits on top of `base`; if someone saved since, offer keep mine / take theirs / view theirs. */
  const save = async (force: boolean) => {
    if (!d) return;
    setSaving(true);
    setMsg(null);
    try {
      await studio.update(d.id, { content: draft, base_version: base, force });
      setEditing(false);
      setClash(null);
      setMsg(force ? "Saved on top of the other version. Both are kept in the edit history." : "Saved.");
      props.onChanged();
    } catch (err) {
      if (isEditConflict(err)) {
        try {
          setClash({ message: errorText(err), theirs: await studio.document(d.id), showing: false });
        } catch (again) {
          setMsg(errorText(again));
        }
      } else setMsg(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  /** Put text at the cursor in the editor (clause library). */
  const insert = (t: string): boolean => {
    const el = editor.current;
    if (!editing || !el) return false;
    const start = el.selectionStart ?? draft.length;
    const end = el.selectionEnd ?? start;
    const piece = (start > 0 && draft[start - 1] !== "\n" ? "\n" : "") + t + "\n";
    setDraft(draft.slice(0, start) + piece + draft.slice(end));
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + piece.length, start + piece.length);
    });
    return true;
  };

  const toggle = (s: Side) => setSide((cur) => (cur === s ? "none" : s));

  return (
    <div className={`studio-pad studio-doc ${side !== "none" && d ? "studio-doc-split" : ""}`}>
      <div className="studio-doc-body">
        <div className="studio-doc-head">
          <div className="studio-doc-titles">
            {d && mayEdit && !streaming ? (
              <input
                className="studio-title-input"
                defaultValue={d.title}
                key={d.id + d.title}
                aria-label="Document title"
                onBlur={(e) => {
                  const v = e.target.value.trim();
                  if (v && v !== d.title) void act(() => studio.update(d.id, { title: v }).then(props.onChanged));
                }}
              />
            ) : (
              <h1 className="work-title">{d?.title ?? props.live?.title ?? "Document"}</h1>
            )}
            <p className="work-meta">
              {d ? (
                <>
                  {d.template_name} · {d.created_by.name} · {when(d.created_at)} · {d.matter_title ? `Matter: ${d.matter_title}` : d.shared ? "Shared" : "Only you"}
                  {d.edited_by && d.edited_at && (
                    <>
                      {" "}
                      · last edited by {d.edited_by.name} {when(d.edited_at)}
                    </>
                  )}
                </>
              ) : (
                "Starting…"
              )}
            </p>
          </div>
          <div className="studio-doc-actions">
            {d && !streaming && d.content.trim() && (
              <button className="btn" onClick={() => void act(() => studio.exportWord(d.id))} disabled={saving}>
                Download Word
              </button>
            )}
            {d && mayEdit && !streaming && (
              <>
                {editing ? (
                  <>
                    <button className="btn btn-primary" disabled={saving || draft === d.content || !!clash} onClick={() => void save(false)}>
                      Save edits
                    </button>
                    <button
                      className="btn btn-quiet"
                      onClick={() => {
                        setEditing(false);
                        setClash(null);
                      }}
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <button className="btn" onClick={startEditing}>
                    Edit text
                  </button>
                )}
              </>
            )}
            {d && !streaming && (
              <>
                <button className={`btn btn-quiet ${side === "clauses" ? "is-on" : ""}`} onClick={() => toggle("clauses")} aria-expanded={side === "clauses"}>
                  Clauses and playbooks
                </button>
                <button className={`btn btn-quiet ${side === "history" ? "is-on" : ""}`} onClick={() => toggle("history")} aria-expanded={side === "history"}>
                  Edit history
                </button>
                <button className={`btn btn-quiet ${side === "sharing" ? "is-on" : ""}`} onClick={() => toggle("sharing")} aria-expanded={side === "sharing"}>
                  Who can see it
                </button>
              </>
            )}
            {d && d.can_manage && !streaming && (
              <button
                className="btn btn-quiet btn-danger-text"
                disabled={saving}
                onClick={() => {
                  if (window.confirm(`Delete "${d.title}" and all its versions?`)) void act(() => studio.remove(d.id).then(props.onDeleted));
                }}
              >
                Delete
              </button>
            )}
          </div>
        </div>

        {msg && <p className="note">{msg}</p>}
        {clash && d && (
          <div className="studio-clash" role="alert">
            <p>{clash.message}</p>
            <div className="row">
              <button className="btn btn-primary btn-small" disabled={saving} onClick={() => void save(true)}>
                Keep mine
              </button>
              <button
                className="btn btn-small"
                disabled={saving}
                onClick={() => {
                  setEditing(false);
                  setClash(null);
                  setMsg("Your changes were dropped; this is their version.");
                  props.onChanged();
                }}
              >
                Take theirs
              </button>
              <button className="btn btn-quiet btn-small" onClick={() => setClash({ ...clash, showing: !clash.showing })} aria-expanded={clash.showing}>
                {clash.showing ? "Hide theirs" : "View theirs"}
              </button>
            </div>
            {clash.showing && (
              <div className="studio-theirs">
                <p className="muted">
                  Saved by {clash.theirs.edited_by?.name ?? clash.theirs.created_by.name}
                  {clash.theirs.edited_at ? ` ${when(clash.theirs.edited_at)}` : ""}. Your text stays in the editor below.
                </p>
                <Preview text={clash.theirs.content} streaming={false} />
              </div>
            )}
          </div>
        )}
        {doc.error && !props.live && <ErrorNote>{doc.error}</ErrorNote>}
        {props.live?.notice && <p className="note">{props.live.notice}</p>}
        {props.live?.error && <ErrorNote>Writing stopped: {props.live.error}</ErrorNote>}
        {d?.status === "failed" && !props.live && d.error && <ErrorNote>{d.error}</ErrorNote>}
        {d?.status === "complete" && !props.live && d.error && <p className="note studio-warn">{d.error}</p>}
        {d && !d.can_edit && !streaming && <p className="muted">You can read this document but not change it.</p>}

        {d && d.revisions.length > 1 && (
          <div className="studio-versions" aria-label="Versions">
            {d.revisions.map((r, i) => (
              <button
                key={r.id}
                className={`btn btn-small ${r.id === d.id ? "is-on" : ""}`}
                title={r.instructions || "First version"}
                onClick={() => props.onOpen(r.id)}
              >
                v{i + 1}
                {r.status !== "complete" && ` · ${STATUS_TEXT[r.status]}`}
              </button>
            ))}
            {d.parent_id && d.instructions && <span className="muted studio-change">Change asked: {d.instructions}</span>}
          </div>
        )}

        {editing && d ? (
          <textarea ref={editor} className="studio-editor" value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck aria-label="Document text" />
        ) : text ? (
          <Preview text={text} streaming={streaming} />
        ) : streaming ? (
          <p className="muted studio-waiting">{props.live?.notice ?? "Waiting for the model…"}</p>
        ) : doc.loading ? (
          <p className="muted">Loading…</p>
        ) : (
          <Empty title="No text">This version has no text.</Empty>
        )}

        {d && d.status === "complete" && mayEdit && !streaming && !editing && (
          <form
            className="studio-revise"
            onSubmit={(e) => {
              e.preventDefault();
              if (!change.trim() || props.busy) return;
              props.onRevise(d.id, change.trim(), d.title);
              setChange("");
            }}
          >
            <label className="field">
              <span>Ask for changes (writes a new version; this one is kept)</span>
              <textarea
                rows={2}
                value={change}
                onChange={(e) => setChange(e.target.value)}
                placeholder="e.g. Add an arbitration clause with a sole arbitrator seated at Delhi; make the notice period 30 days"
                maxLength={8000}
              />
            </label>
            <button className="btn btn-primary" type="submit" disabled={!change.trim() || props.busy}>
              Revise
            </button>
          </form>
        )}
      </div>

      {d && side !== "none" && (
        <aside className="studio-side" aria-label="Document tools">
          {side === "clauses" && (
            <>
              {!editing && (
                <p className="muted studio-side-hint">
                  {mayEdit ? "Choose Edit text to insert clauses at the cursor. You can copy them now." : "You can copy clauses; this document is read only for you."}
                </p>
              )}
              <ClausesPanel
                who={props.who}
                target={{ getText: () => (editing ? draft : d.content), studioDocumentId: d.id, label: d.title }}
                onInsert={editing ? insert : null}
              />
            </>
          )}
          {side === "history" && (
            <EditHistory
              doc={d}
              onRestored={() => {
                setEditing(false);
                props.onChanged();
              }}
            />
          )}
          {side === "sharing" && <Sharing doc={d} who={props.who} matters={props.matters} onChanged={props.onChanged} />}
        </aside>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- edit history (every saved version)

function EditHistory({ doc, onRestored }: { doc: StudioDetail; onRestored: () => void }) {
  const saves = useLoad(() => studio.saves(doc.id), [doc.id, doc.edit_version]);
  const [open, setOpen] = useState<StudioSaveDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const view = async (n: number) => {
    setErr(null);
    if (open?.version_no === n) return setOpen(null);
    try {
      setOpen(await studio.save(doc.id, n));
    } catch (x) {
      setErr(errorText(x));
    }
  };
  const restore = async (n: number) => {
    setErr(null);
    setBusy(true);
    try {
      await studio.restore(doc.id, n, doc.edit_version);
      setOpen(null);
      onRestored();
    } catch (x) {
      setErr(isEditConflict(x) ? `${errorText(x)} Reopen the document to see the latest text.` : errorText(x));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="studio-tool">
      <h4>Edit history</h4>
      <p className="muted studio-side-hint">Every save of this version's text is kept. Restoring saves it again as the newest version.</p>
      {saves.error && <ErrorNote>{saves.error}</ErrorNote>}
      {err && <ErrorNote>{err}</ErrorNote>}
      <ol className="studio-saves">
        {(saves.data ?? []).map((s) => (
          <li key={s.version_no} className={s.current ? "is-current" : undefined}>
            <div>
              <strong>Version {s.version_no}</strong> · {s.note}
              {s.current && <span className="chip chip-s-complete">Current</span>}
            </div>
            <div className="muted">
              {s.saved_by.name} · {when(s.saved_at)} · {s.chars.toLocaleString("en-IN")} characters
            </div>
            <div className="row">
              <button className="btn btn-quiet btn-small" onClick={() => void view(s.version_no)} aria-expanded={open?.version_no === s.version_no}>
                {open?.version_no === s.version_no ? "Hide" : "View"}
              </button>
              {!s.current && doc.can_edit && (
                <button className="btn btn-small" disabled={busy} onClick={() => void restore(s.version_no)}>
                  Restore
                </button>
              )}
            </div>
            {open?.version_no === s.version_no && <Preview text={open.content} streaming={false} />}
          </li>
        ))}
      </ol>
    </section>
  );
}

// ---------------------------------------------------------------- who can see it

function Sharing(props: { doc: StudioDetail; who: Identity; matters: Matter[]; onChanged: () => void }) {
  const d = props.doc;
  const [rev, setRev] = useState(0);
  const shares = useLoad(() => studio.shares(d.id), [d.id, rev]);
  const users = useLoad(d.can_manage && !d.matter_id ? () => api.users() : null, [d.id, d.can_manage, d.matter_id]);
  const [person, setPerson] = useState("");
  const [access, setAccess] = useState<ShareAccess>("edit");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    setBusy(true);
    try {
      await fn();
      setRev((r) => r + 1);
      props.onChanged();
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  };
  const taken = new Set([d.owner?.id, ...(shares.data ?? []).map((s) => s.user.id)]);
  const candidates = (users.data ?? []).filter((u) => !taken.has(u.id) && u.role !== "client");

  return (
    <section className="studio-tool">
      <h4>Who can see it</h4>
      {err && <ErrorNote>{err}</ErrorNote>}
      {d.matter_id ? (
        <p>
          It is kept in the matter <strong>{d.matter_title}</strong>. Everyone on the matter can see it; viewers can only read it. People walled off from
          the matter cannot see it.
        </p>
      ) : (
        <>
          <p>
            Only {d.owner?.id === props.who.user_id ? "you" : (d.owner?.name ?? "its owner")}
            {(shares.data ?? []).length > 0 ? " and the people below" : ""} can see it.
          </p>
          <ul className="studio-shares">
            {(shares.data ?? []).map((s) => (
              <li key={s.user.id}>
                <span>{s.user.name}</span>
                {d.can_manage ? (
                  <select
                    value={s.access}
                    disabled={busy}
                    aria-label={`What ${s.user.name} can do`}
                    onChange={(e) => void act(() => studio.share(d.id, s.user.id, e.target.value as ShareAccess))}
                  >
                    <option value="edit">Can edit</option>
                    <option value="view">Can read</option>
                  </select>
                ) : (
                  <span className="muted">{s.access === "edit" ? "Can edit" : "Can read"}</span>
                )}
                {(d.can_manage || s.user.id === props.who.user_id) && (
                  <button className="btn btn-quiet btn-small" disabled={busy} onClick={() => void act(() => studio.unshare(d.id, s.user.id))}>
                    {s.user.id === props.who.user_id ? "Leave" : "Remove"}
                  </button>
                )}
              </li>
            ))}
          </ul>
          {d.can_manage && (
            <form
              className="studio-share-add"
              onSubmit={(e) => {
                e.preventDefault();
                if (person) void act(() => studio.share(d.id, person, access).then(() => setPerson("")));
              }}
            >
              <select value={person} onChange={(e) => setPerson(e.target.value)} aria-label="Colleague">
                <option value="">Share with…</option>
                {candidates.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
              </select>
              <select value={access} onChange={(e) => setAccess(e.target.value as ShareAccess)} aria-label="What they can do">
                <option value="edit">Can edit</option>
                <option value="view">Can read</option>
              </select>
              <button className="btn btn-small" disabled={!person || busy}>
                Share
              </button>
            </form>
          )}
        </>
      )}
      {d.can_manage && (
        <label className="field studio-move">
          <span>Keep it in</span>
          <select
            value={d.matter_id ?? ""}
            disabled={busy}
            onChange={(e) => {
              const target = e.target.value || null;
              const warn = target
                ? "Move this document and all its versions into the matter? Everyone on the matter will see it, and the people it is shared with lose access unless they are on the matter."
                : "Take this document out of its matter? Only you will see it until you share it.";
              if (window.confirm(warn)) void act(() => studio.update(d.id, { matter_id: target }));
            }}
          >
            <option value="">My documents (not in a matter)</option>
            {d.matter_id && !props.matters.some((m) => m.id === d.matter_id) && <option value={d.matter_id}>Matter: {d.matter_title}</option>}
            {props.matters.map((m) => (
              <option key={m.id} value={m.id}>
                Matter: {m.title}
              </option>
            ))}
          </select>
        </label>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- preview

const NOTES = /^\s*DRAFTING NOTES:?\s*$/i;

function Marked({ text }: { text: string }) {
  const parts = text.split(/(\[[^[\]\n]{1,120}\])/g);
  return (
    <>
      {parts.map((p, i) =>
        i % 2 === 1 ? (
          <mark key={i} className="studio-ph">
            {p}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}

function isHeading(line: string): boolean {
  const letters = line.replace(/[^A-Za-z]/g, "");
  return letters.length > 0 && line.length <= 90 && letters === letters.toUpperCase() && !line.endsWith(",");
}

/** Reads like the Word export: centred title, bold headings, indented sub-clauses, notes set apart. */
function Preview({ text, streaming }: { text: string; streaming: boolean }) {
  const lines = text.split("\n");
  const cut = lines.findIndex((l) => NOTES.test(l));
  const body = cut >= 0 ? lines.slice(0, cut) : lines;
  const notes = cut >= 0 ? lines.slice(cut + 1).map((l) => l.replace(/^\s*[-•*]\s*/, "").trim()).filter(Boolean) : [];
  let titled = false;
  return (
    <div className="studio-paper" aria-live={streaming ? "polite" : undefined}>
      {body.map((raw, i) => {
        const line = raw.trim();
        if (!line) return null;
        if (!titled) {
          titled = true;
          return (
            <p key={i} className="studio-p-title">
              <Marked text={line} />
            </p>
          );
        }
        const cls = isHeading(line)
          ? "studio-p-head"
          : /^\d+\.\d+/.test(line)
            ? "studio-p-sub"
            : /^(\([a-z]{1,3}\)|\([ivx]{1,6}\)|[-•] )/i.test(line)
              ? "studio-p-item"
              : "studio-p";
        return (
          <p key={i} className={cls}>
            <Marked text={line} />
          </p>
        );
      })}
      {streaming && <span className="studio-caret" aria-hidden="true" />}
      {notes.length > 0 && (
        <div className="studio-notes">
          <p className="studio-notes-title">Drafting notes (not part of the document)</p>
          <ul>
            {notes.map((n, i) => (
              <li key={i}>
                <Marked text={n} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
