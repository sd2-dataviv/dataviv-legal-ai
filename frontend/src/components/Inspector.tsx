import { useState } from "react";
import { api, bytes, DOC_TYPES, docError, docExtra, documentsApi, errorText, label, scanNote, when } from "../api";
import { useInterval, useLoad } from "../hooks";
import { Empty, ErrorNote, Highlighted, StatusChip } from "./ui";

export type Selection =
  | { kind: "doc"; docId: string }
  | { kind: "chunk"; docId: string; chunkId: string; terms: string[] }
  | null;

export function Inspector(props: {
  selection: Selection;
  onInspect: (s: Selection) => void;
  onDeleted: () => void;
  docsRev: number;
}) {
  const s = props.selection;
  return (
    <aside className="inspector" aria-label="Document details">
      {s && (
        <div className="inspector-bar">
          <button className="btn btn-small btn-quiet" onClick={() => props.onInspect(null)} aria-label="Close the document panel">
            Close ✕
          </button>
        </div>
      )}
      {!s && (
        <Empty title="Nothing selected">
          Pick a document to see its versions, or a search result to open the exact passage it cites.
        </Empty>
      )}
      {s?.kind === "doc" && <DocPanel docId={s.docId} rev={props.docsRev} onDeleted={props.onDeleted} />}
      {s?.kind === "chunk" && (
        <ChunkPanel
          docId={s.docId}
          chunkId={s.chunkId}
          terms={s.terms}
          onOpenDoc={() => props.onInspect({ kind: "doc", docId: s.docId })}
        />
      )}
    </aside>
  );
}

function DocPanel({ docId, rev, onDeleted }: { docId: string; rev: number; onDeleted: () => void }) {
  const doc = useLoad(() => api.document(docId), [docId, rev]);
  const [confirm, setConfirm] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const d = doc.data;
  const reading = !!d && (d.status === "queued" || d.status === "processing");
  useInterval(doc.reload, 2000, reading); // follow a "Read again" until it finishes

  async function act(fn: () => Promise<unknown>, done: string) {
    setErr(null);
    setNote(null);
    setBusy(true);
    try {
      await fn();
      setNote(done);
      doc.reload();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setErr(null);
    try {
      await api.deleteDocument(docId);
      onDeleted();
    } catch (e) {
      setErr(errorText(e));
      setConfirm(false);
    }
  }

  if (doc.error) return <ErrorNote>{doc.error}</ErrorNote>;
  if (!d) return <p className="muted pad">Loading…</p>;
  return (
    <div className="panel">
      <h2 className="panel-title">{d.title}</h2>
      <StatusChip status={d.status} pending={d.ocr_pending_pages} />
      {d.error && <ErrorNote>{docError(d)}</ErrorNote>}
      {!d.error && scanNote(d) && <p className="note">{scanNote(d)}</p>}
      {d.ocr_pending_pages.length > 0 && !reading && (
        <div className="row">
          {docExtra(d).ocr_ready ? (
            <button className="btn btn-small" disabled={busy} onClick={() => act(() => documentsApi.reprocess(d.id), "Reading the document again…")}>
              Read again
            </button>
          ) : (
            <span className="muted">Once your administrator sets up OCR, you can read it again here.</span>
          )}
        </div>
      )}
      {note && <p className="note">{note}</p>}
      <dl className="facts">
        <dt>Type</dt>
        <dd>
          <select
            value={d.doc_type}
            aria-label="Document type"
            disabled={busy || reading}
            onChange={(e) => {
              const t = e.target.value;
              void act(() => documentsApi.setType(d.id, t), `Type changed to ${label(t).toLowerCase()}.`);
            }}
          >
            {DOC_TYPES.map((t) => (
              <option key={t} value={t}>
                {label(t)}
              </option>
            ))}
          </select>
          <small className="muted doc-type-source">
            {docExtra(d).doc_type_source === "manual" ? " Set by hand; kept when the document is read again." : " Set automatically. Change it if it is wrong."}
          </small>
        </dd>
        <dt>Pages</dt>
        <dd>{d.page_count ?? "–"}</dd>
        <dt>Added</dt>
        <dd>{when(d.created_at)}</dd>
      </dl>

      <h3>Versions</h3>
      <ol className="versions" reversed>
        {[...d.versions]
          .sort((a, b) => b.version_no - a.version_no)
          .map((v) => (
            <li key={v.id} className={v.id === d.current_version_id ? "is-current" : undefined}>
              <span className="v-no">v{v.version_no}</span>
              <span className="v-name">{v.original_filename}</span>
              <span className="muted">
                {bytes(v.size_bytes)} · {when(v.created_at)}
              </span>
            </li>
          ))}
      </ol>

      {err && <ErrorNote>{err}</ErrorNote>}
      <div className="row">
        <button
          className="btn"
          onClick={() => api.download(d.id, d.versions.find((v) => v.id === d.current_version_id)?.original_filename ?? d.title).catch((e) => setErr(errorText(e)))}
        >
          Download current version
        </button>
        <span className="toolbar-gap" />
        {confirm ? (
          <>
            <button className="btn btn-quiet" onClick={() => setConfirm(false)}>
              Keep
            </button>
            <button className="btn btn-danger" onClick={remove}>
              Delete document
            </button>
          </>
        ) : (
          <button className="btn btn-quiet btn-danger-text" onClick={() => setConfirm(true)}>
            Delete…
          </button>
        )}
      </div>
    </div>
  );
}

function ChunkPanel(props: { docId: string; chunkId: string; terms: string[]; onOpenDoc: () => void }) {
  const chunk = useLoad(() => api.chunk(props.docId, props.chunkId), [props.docId, props.chunkId]);
  const c = chunk.data;
  if (chunk.error) return <ErrorNote>{chunk.error}</ErrorNote>;
  if (!c) return <p className="muted pad">Loading…</p>;
  return (
    <div className="panel">
      <p className="cite-label">Cited passage</p>
      <h2 className="panel-title">{c.section_path ?? `Passage ${c.ordinal + 1}`}</h2>
      <dl className="facts">
        <dt>Pages</dt>
        <dd>{c.page_from === c.page_to ? c.page_from : `${c.page_from}–${c.page_to}`}</dd>
        {c.ocr_confidence !== null && (
          <>
            <dt>Scan quality</dt>
            <dd title="How sure the text recognition was when reading this scanned page">{Math.round(c.ocr_confidence * 100)}%</dd>
          </>
        )}
      </dl>
      <blockquote className="passage">
        <Highlighted text={c.text} terms={props.terms} />
      </blockquote>
      <button className="btn" onClick={props.onOpenDoc}>
        Open the document
      </button>
    </div>
  );
}
