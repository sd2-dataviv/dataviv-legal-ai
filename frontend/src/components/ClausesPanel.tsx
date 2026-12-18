// Draft side panel: check the draft against a playbook, and insert clauses from the firm's library (Step 10).
import { useMemo, useState, type FormEvent } from "react";
import { api, errorText, type Identity } from "../api";
import { clausesApi, type ClauseCheck, type ClauseInput, type LibraryClause, type Position } from "../clauses-api";
import { useLoad } from "../hooks";
import { ErrorNote } from "./ui";
import "./clauses.css";

const POSITION: Record<Position, string> = {
  preferred: "Preferred",
  fallback: "Fallback",
  unacceptable: "Unacceptable",
  missing: "Missing",
};
const AUTHORS = new Set(["partner", "admin"]);

export function ClausesPanel(props: {
  draftId: string;
  who: Identity;
  /** Put text at the cursor; false when the draft cannot be changed now. */
  onInsert: ((text: string) => boolean) | null;
}) {
  return (
    <div className="cl-panel">
      <Check draftId={props.draftId} onInsert={props.onInsert} />
      <Library who={props.who} onInsert={props.onInsert} />
    </div>
  );
}

function InsertButton(props: { text: string; onInsert: ((t: string) => boolean) | null; label?: string }) {
  const [done, setDone] = useState<string | null>(null);
  return (
    <>
      {props.onInsert && (
        <button
          className="btn btn-small"
          onClick={() => setDone(props.onInsert!(props.text) ? "Inserted at the cursor" : "The draft cannot be changed now")}
        >
          {props.label ?? "Insert"}
        </button>
      )}
      <button
        className="btn btn-quiet btn-small"
        onClick={() =>
          navigator.clipboard
            .writeText(props.text)
            .then(() => setDone("Copied"))
            .catch(() => setDone("Could not copy"))
        }
      >
        Copy
      </button>
      {done && <span className="muted cl-done">{done}</span>}
    </>
  );
}

function Check(props: { draftId: string; onInsert: ((t: string) => boolean) | null }) {
  const books = useLoad(() => api.playbooks(), []);
  const [bookId, setBookId] = useState("");
  const [side, setSide] = useState("client");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [out, setOut] = useState<ClauseCheck | null>(null);

  async function run(e: FormEvent) {
    e.preventDefault();
    const id = bookId || books.data?.[0]?.id;
    if (!id) return;
    setBusy(true);
    setErr(null);
    try {
      setOut(await clausesApi.check(props.draftId, id, side.trim() || "client"));
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h4>Check against a playbook</h4>
      {books.data?.length === 0 ? (
        <p className="muted">No playbooks yet. A partner can add one in a matter's Workflows tab, under Playbooks.</p>
      ) : (
        <form className="cl-check-form" onSubmit={run}>
          <select value={bookId} onChange={(e) => setBookId(e.target.value)} aria-label="Playbook">
            {(books.data ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <label className="field field-inline">
            <span>We act for the</span>
            <input value={side} onChange={(e) => setSide(e.target.value)} maxLength={60} />
          </label>
          <button className="btn btn-primary btn-small" disabled={busy || !books.data?.length}>
            {busy ? "Checking…" : "Check the draft"}
          </button>
        </form>
      )}
      <p className="muted cl-small">Reads the draft as it is now, including changes not saved as a version yet.</p>
      {err && <ErrorNote>{err}</ErrorNote>}
      {out && (
        <div className="cl-results">
          <p className="cl-counts">
            {(Object.keys(POSITION) as Position[]).map((pos) => (
              <span key={pos} className={`chip cl-${pos}`}>
                {out.counts[pos]} {POSITION[pos].toLowerCase()}
              </span>
            ))}
          </p>
          {out.truncated && (
            <p className="cl-warn">The draft is long: only its first {out.checked_chars.toLocaleString("en-IN")} characters were read.</p>
          )}
          <ol className="cl-rows">
            {out.clauses.map((r) => (
              <li key={r.key} className={`cl-row cl-row-${r.position}`}>
                <div className="cl-row-head">
                  <strong>{r.title}</strong> <span className={`chip cl-${r.position}`}>{POSITION[r.position]}</span>
                </div>
                {r.quote && (
                  <p className="cl-quote">
                    <q>{r.quote}</q>
                    {r.quote_found === false && <span className="cl-warn"> These words are not in the draft: do not rely on this.</span>}
                  </p>
                )}
                {r.reason && <p>{r.reason}</p>}
                {r.position !== "preferred" && r.preferred && <p className="muted">Playbook prefers: {r.preferred}</p>}
                {r.suggested_wording && (
                  <div className="cl-suggest">
                    <p>{r.suggested_wording}</p>
                    <InsertButton text={r.suggested_wording} onInsert={props.onInsert} label="Insert wording" />
                  </div>
                )}
              </li>
            ))}
          </ol>
          <p className="muted cl-small">
            {out.playbook_name} v{out.playbook_version} · {out.model}. The AI can be wrong: read each point in the draft.
          </p>
        </div>
      )}
    </section>
  );
}

const EMPTY: ClauseInput = { title: "", category: "", body: "", guidance: null };

function Library(props: { who: Identity; onInsert: ((t: string) => boolean) | null }) {
  const [q, setQ] = useState("");
  const [rev, setRev] = useState(0);
  const list = useLoad(() => clausesApi.list(q), [q, rev]);
  const [open, setOpen] = useState<string | null>(null);
  const [editing, setEditing] = useState<LibraryClause | "new" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const author = AUTHORS.has(props.who.role);
  const groups = useMemo(() => {
    const out = new Map<string, LibraryClause[]>();
    for (const c of list.data ?? []) out.set(c.category, [...(out.get(c.category) ?? []), c]);
    return [...out.entries()];
  }, [list.data]);

  async function act(fn: () => Promise<unknown>) {
    setErr(null);
    try {
      await fn();
      setEditing(null);
      setRev((r) => r + 1);
    } catch (x) {
      setErr(errorText(x));
    }
  }

  return (
    <section>
      <h4>Clause library</h4>
      <div className="cl-lib-bar">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a clause" aria-label="Find a clause" />
        {author && (
          <button className="btn btn-small" onClick={() => setEditing("new")}>
            New clause
          </button>
        )}
      </div>
      {err && <ErrorNote>{err}</ErrorNote>}
      {list.error && <ErrorNote>{list.error}</ErrorNote>}
      {editing && (
        <ClauseForm
          initial={editing === "new" ? EMPTY : editing}
          onCancel={() => setEditing(null)}
          onSave={(body) => act(() => (editing === "new" ? clausesApi.create(body) : clausesApi.update(editing.id, body)))}
        />
      )}
      {list.data?.length === 0 && !q && (
        <div className="cl-empty">
          <p className="muted">The firm has no standard clauses yet.</p>
          {author && (
            <button className="btn btn-small" onClick={() => act(() => clausesApi.starter())}>
              Add 11 starter clauses for an Indian practice
            </button>
          )}
        </div>
      )}
      {list.data?.length === 0 && q && <p className="muted">No clause matches “{q}”.</p>}
      {groups.map(([category, rows]) => (
        <div key={category} className="cl-group">
          <h5>{category}</h5>
          <ul>
            {rows.map((c) => (
              <li key={c.id}>
                <button className="link cl-title" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
                  {c.title}
                </button>
                {open === c.id && (
                  <div className="cl-body">
                    <p className="cl-text">{c.body}</p>
                    {c.guidance && <p className="muted cl-small">{c.guidance}</p>}
                    <div className="row">
                      <InsertButton text={c.body} onInsert={props.onInsert} />
                      {c.can_edit && (
                        <>
                          <span className="toolbar-gap" />
                          <button className="btn btn-quiet btn-small" onClick={() => setEditing(c)}>
                            Edit
                          </button>
                          <button className="btn btn-quiet btn-small btn-danger-text" onClick={() => act(() => clausesApi.remove(c.id))}>
                            Delete
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function ClauseForm(props: { initial: ClauseInput; onCancel: () => void; onSave: (c: ClauseInput) => void }) {
  const [c, setC] = useState<ClauseInput>(props.initial);
  return (
    <form
      className="cl-form"
      onSubmit={(e) => {
        e.preventDefault();
        props.onSave({ ...c, guidance: c.guidance?.trim() || null });
      }}
    >
      <label className="field">
        <span>Title</span>
        <input required maxLength={200} value={c.title} onChange={(e) => setC({ ...c, title: e.target.value })} />
      </label>
      <label className="field">
        <span>Category</span>
        <input required maxLength={60} value={c.category} placeholder="e.g. Dispute resolution" onChange={(e) => setC({ ...c, category: e.target.value })} />
      </label>
      <label className="field">
        <span>Clause text</span>
        <textarea required rows={6} maxLength={20000} value={c.body} placeholder="Use [square brackets] for what the drafter fills in" onChange={(e) => setC({ ...c, body: e.target.value })} />
      </label>
      <label className="field">
        <span>Guidance (optional)</span>
        <textarea rows={2} maxLength={5000} value={c.guidance ?? ""} placeholder="When to use it, what to watch for" onChange={(e) => setC({ ...c, guidance: e.target.value })} />
      </label>
      <div className="row">
        <button className="btn btn-primary btn-small">Save clause</button>
        <button type="button" className="btn btn-quiet btn-small" onClick={props.onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
