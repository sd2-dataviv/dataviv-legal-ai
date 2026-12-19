import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, errorText, label, type Identity } from "../api";
import {
  contractsApi,
  day,
  inDays,
  STAGE_LABEL,
  STATE_LABEL,
  TYPE_LABEL,
  type Contract,
  type ContractDetail,
  type ContractFields,
  type ContractFilter,
  type ContractState,
  type ContractType,
  type Deadline,
  type DeadlineFilter,
  type DeadlineInput,
  type DeadlineKind,
  type Evidence,
  type ImportResult,
  type Renewal,
  type SavedView,
  type Stage,
  type ViewPage,
} from "../contracts-api";
import { useInterval, useLoad } from "../hooks";
import { ClausesPanel } from "./ClausesPanel";
import type { Selection } from "./Inspector";
import { AskContracts, NO_ASK, Overview, useVisible, type Asked, type Drill } from "./Insights";
import { Empty, ErrorNote } from "./ui";
import { roleName } from "./UserMenu";
import "./contracts.css";

const STATE: Record<ContractState, string> = STATE_LABEL;
const KIND: Record<DeadlineKind, string> = {
  expiry: "Contract ends",
  renewal_notice: "Notice",
  payment: "Payment",
  obligation: "Obligation",
  hearing: "Hearing",
  filing: "Filing",
  reply: "Reply",
  limitation: "Limitation",
  other: "Other",
};
const PERSON_KINDS: DeadlineKind[] = ["payment", "obligation", "hearing", "filing", "reply", "limitation", "other"];

type View = "open" | "overdue" | "7" | "30" | "check" | "mine" | "closed";
/** The deadline filters beyond the view, kept in a saved view too (gap C16). */
type DeadlineExtra = Pick<DeadlineFilter, "kind" | "due_from" | "due_to" | "contracts_only" | "shared">;
const STAGES: Stage[] = ["drafting", "in_review", "approved", "out_for_signature", "signed"];
const TYPES = Object.keys(TYPE_LABEL) as ContractType[];

/** A saved view's stored filters, back into the shapes the lists use. Unknown keys are ignored. */
function contractFilterOf(f: SavedView["filters"]): ContractFilter {
  const out: ContractFilter = {};
  const str = (k: keyof ContractFilter) => (typeof f[k] === "string" && f[k] ? (f[k] as string) : undefined);
  for (const k of ["q", "owner_id", "client", "department", "ends_from", "ends_to", "min_amount", "max_amount"] as const) {
    const v = str(k);
    if (v) out[k] = v;
  }
  if (str("state") && str("state")! in STATE) out.state = str("state") as ContractState;
  if (str("stage") && STAGES.includes(str("stage") as Stage)) out.stage = str("stage") as Stage;
  if (str("contract_type") && TYPES.includes(str("contract_type") as ContractType)) out.contract_type = str("contract_type") as ContractType;
  for (const k of ["mine", "shared", "unchecked", "ending"] as const) if (f[k] === true) out[k] = true;
  return out;
}
const FILTER: Record<View, DeadlineFilter> = {
  open: {},
  overdue: { overdue: true },
  "7": { within_days: 7 },
  "30": { within_days: 30 },
  check: { to_check: true },
  mine: { mine: true },
  closed: { status: "all" },
};

/** Contracts and deadlines of one matter, or (matterId null) of every matter the person can open. */
export function ContractsBoard(props: {
  matterId: string | null;
  onInspect: (s: Selection) => void;
  onChanged?: () => void;
  /** Who is signed in: lets the contract page check its document against a playbook */
  who?: Identity | null;
  /** Open this contract first (a link from an alert) */
  openId?: string | null;
}) {
  const { matterId, onInspect } = props;
  const [pane, setPane] = useState<"deadlines" | "contracts" | "overview" | "ask">("deadlines");
  const [view, setView] = useState<View>("open");
  const [open, setOpen] = useState<string | null>(props.openId ?? null); // a contract id, or "new"
  const [rev, setRev] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const sum = useLoad(() => contractsApi.summary(matterId), [matterId, rev]);
  // Live: lists and counts follow other people's changes while the tab is in front (the overview polls itself)
  const visible = useVisible();
  const [asked, setAsked] = useState<Asked>(NO_ASK);
  const [cf, setCf] = useState<ContractFilter>({});
  const [dx, setDx] = useState<DeadlineExtra>({});
  const [note, setNote] = useState<string | null>(null);
  useInterval(() => setRev((r) => r + 1), 30000, visible && !open && (pane === "deadlines" || pane === "contracts"));
  const changed = () => {
    setRev((r) => r + 1);
    props.onChanged?.();
  };
  const show = (v: View) => {
    setPane("deadlines");
    setView(v);
    setDx({});
  };
  /** A click on the dashboard opens the list it counts, filtered (gap C12). */
  const drill = (d: Drill) => {
    if ("contracts" in d) {
      setPane("contracts");
      setCf(d.contracts);
      return;
    }
    const f = d.deadlines;
    const v: View = f.overdue ? "overdue" : f.within_days === 7 ? "7" : f.within_days === 30 ? "30" : f.to_check ? "check" : f.status === "all" ? "closed" : "open";
    setPane("deadlines");
    setView(v);
    setDx({ contracts_only: f.contracts_only ?? true });
  };
  async function readEverything() {
    setErr(null);
    setNote(null);
    try {
      const r = await contractsApi.scanEverything();
      setNote(
        r.documents
          ? `Reading ${r.documents} ${r.documents === 1 ? "document" : "documents"} in ${r.matters} ${r.matters === 1 ? "matter" : "matters"} for contracts and dates. They appear here as they are read.`
          : r.busy
            ? "The documents in your matters are being read already."
            : "Every document in your matters has already been read for dates.",
      );
    } catch (e) {
      setErr(errorText(e));
    }
  }
  const s = sum.data;

  if (open) {
    return (
      <ContractEditor
        key={open}
        id={open === "new" ? null : open}
        matterId={matterId}
        who={props.who ?? null}
        onInspect={onInspect}
        onBack={() => setOpen(null)}
        onOpen={setOpen}
        onChanged={changed}
      />
    );
  }

  return (
    <section>
      {s && (
        <div className="ct-tiles">
          <Tile n={s.overdue} name="Overdue" tone={s.overdue ? "red" : ""} on={pane === "deadlines" && view === "overdue"} onClick={() => show("overdue")} />
          <Tile n={s.next_7} name="Next 7 days" tone={s.next_7 ? "amber" : ""} on={pane === "deadlines" && view === "7"} onClick={() => show("7")} />
          <Tile n={s.next_30} name="Next 30 days" on={pane === "deadlines" && view === "30"} onClick={() => show("30")} />
          <Tile n={s.to_check} name="To check" tone={s.to_check ? "blue" : ""} on={pane === "deadlines" && view === "check"} onClick={() => show("check")} />
          <Tile
            n={s.contracts_expiring}
            name={`of ${s.contracts} contracts end soon`}
            on={pane === "contracts" && !!cf.ending}
            onClick={() => {
              setPane("contracts");
              setCf({ ending: true });
            }}
          />
          {s.contracts_pending > 0 && (
            <Tile
              n={s.contracts_pending}
              name="not signed yet"
              on={pane === "contracts" && cf.state === "pending"}
              onClick={() => {
                setPane("contracts");
                setCf({ state: "pending" });
              }}
            />
          )}
        </div>
      )}
      {sum.error && <ErrorNote>{sum.error}</ErrorNote>}
      {matterId && <ScanBar matterId={matterId} rev={rev} onDone={changed} onInspect={onInspect} />}

      <div className="toolbar">
        <div className="seg" role="group" aria-label="Show">
          <button className={pane === "deadlines" ? "is-on" : ""} onClick={() => setPane("deadlines")}>
            Deadlines
          </button>
          <button className={pane === "contracts" ? "is-on" : ""} onClick={() => setPane("contracts")}>
            Contracts
          </button>
          <button className={pane === "overview" ? "is-on" : ""} onClick={() => setPane("overview")}>
            Dashboard
          </button>
          <button className={pane === "ask" ? "is-on" : ""} onClick={() => setPane("ask")}>
            Ask
          </button>
        </div>
        {pane === "deadlines" && (
          <label className="field field-inline">
            <span>Show</span>
            <select value={view} onChange={(e) => setView(e.target.value as View)}>
              <option value="open">All open</option>
              <option value="overdue">Overdue</option>
              <option value="7">Next 7 days and overdue</option>
              <option value="30">Next 30 days and overdue</option>
              <option value="check">To check</option>
              <option value="mine">Assigned to me</option>
              <option value="closed">Everything, with done and dismissed</option>
            </select>
          </label>
        )}
        {(pane === "deadlines" || pane === "contracts") && (
          <Views
            page={pane}
            current={pane === "deadlines" ? { view, ...dx } : { ...cf }}
            onApply={(f) => {
              if (pane === "deadlines") {
                setView((f.view as View) in FILTER ? (f.view as View) : "open");
                setDx({
                  kind: typeof f.kind === "string" && f.kind in KIND ? (f.kind as DeadlineKind) : undefined,
                  due_from: typeof f.due_from === "string" ? f.due_from : undefined,
                  due_to: typeof f.due_to === "string" ? f.due_to : undefined,
                  contracts_only: f.contracts_only === true || undefined,
                  shared: f.shared === true || undefined,
                });
              } else setCf(contractFilterOf(f));
            }}
          />
        )}
        <span className="toolbar-gap" />
        {!matterId && (pane === "deadlines" || pane === "contracts") && (
          <button
            className="btn btn-quiet"
            title="Read every document not read yet, in every matter you can change, for contracts and dates"
            onClick={readEverything}
          >
            Read every matter
          </button>
        )}
        <button
          className="btn btn-quiet"
          title="Open deadlines with reminders, for Outlook, Google Calendar or a phone"
          onClick={() => contractsApi.exportCalendar(matterId).catch((e) => setErr(errorText(e)))}
        >
          Calendar file
        </button>
        <button className="btn btn-quiet" onClick={() => contractsApi.exportRegister(matterId).catch((e) => setErr(errorText(e)))}>
          Excel
        </button>
      </div>
      {err && <ErrorNote>{err}</ErrorNote>}
      {note && <p className="note">{note}</p>}

      {pane === "deadlines" ? (
        <Deadlines matterId={matterId} view={view} extra={dx} setExtra={setDx} rev={rev} onChanged={changed} onInspect={onInspect} onOpenContract={setOpen} />
      ) : pane === "contracts" ? (
        <Contracts matterId={matterId} rev={rev} onOpen={setOpen} filter={cf} setFilter={setCf} onChanged={changed} />
      ) : pane === "overview" ? (
        <Overview matterId={matterId} rev={rev} onOpen={drill} />
      ) : (
        <AskContracts matterId={matterId} onOpen={setOpen} asked={asked} onAsked={setAsked} />
      )}
    </section>
  );
}

function Tile(props: { n: number; name: string; tone?: string; on: boolean; onClick: () => void }) {
  return (
    <button className={`ct-tile ${props.tone ? `ct-${props.tone}` : ""} ${props.on ? "is-on" : ""}`} aria-pressed={props.on} onClick={props.onClick}>
      <strong>{props.n}</strong>
      <span>{props.name}</span>
    </button>
  );
}

// ---------------------------------------------------------------- reading documents

function ScanBar(props: { matterId: string; rev: number; onDone: () => void; onInspect: (s: Selection) => void }) {
  const scan = useLoad(() => contractsApi.scan(props.matterId), [props.matterId, props.rev]);
  const [err, setErr] = useState<string | null>(null);
  const d = scan.data;
  const busy = d?.job?.status === "queued" || d?.job?.status === "running";
  useInterval(scan.reload, 2000, busy);
  const wasBusy = useRef(false);
  const { onDone } = props;
  useEffect(() => {
    if (wasBusy.current && !busy) onDone(); // a reading just finished: refresh the lists
    wasBusy.current = busy;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy]);

  async function start() {
    setErr(null);
    try {
      await contractsApi.startScan(props.matterId);
      scan.reload();
    } catch (e) {
      setErr(errorText(e));
    }
  }

  if (!d) return scan.error ? <ErrorNote>{scan.error}</ErrorNote> : null;
  return (
    <div className="ct-scan">
      {busy ? (
        <>
          <p>
            Reading documents for dates: {d.job!.done} of {d.job!.total}. <span className="muted">{d.job!.current_step}</span>
          </p>
          <div className="bar" role="progressbar" aria-valuenow={d.job!.progress} aria-valuemin={0} aria-valuemax={100}>
            <div className="bar-fill" style={{ width: `${d.job!.progress}%` }} />
          </div>
        </>
      ) : d.unread > 0 ? (
        <div className="row">
          <span>
            <strong>{d.unread}</strong> {d.unread === 1 ? "document has" : "documents have"} not been read for dates.
          </span>
          {d.can_edit && (
            <button className="btn btn-primary btn-small" onClick={start}>
              Find contracts and dates
            </button>
          )}
        </div>
      ) : (
        <p className="muted">{d.read ? `Every document in this matter has been read for dates${d.problems.length ? ", except:" : "."}` : "Upload documents to have their dates found, or add deadlines by hand."}</p>
      )}
      {err && <ErrorNote>{err}</ErrorNote>}
      {!busy && d.problems.length > 0 && (
        <ul className="ct-problems">
          {d.problems.map((x) => (
            <li key={x.document_id}>
              <button className="link" onClick={() => props.onInspect({ kind: "doc", docId: x.document_id })}>
                {x.title}
              </button>
              : {x.note}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The words a date came from, where they are, and any doubt about them. */
function Proof(props: { proof: Evidence | Deadline; docId: string | null; onInspect: (s: Selection) => void }) {
  const { proof: e, docId } = props;
  const pages = e.page_from ? (e.page_from === e.page_to ? `p. ${e.page_from}` : `pp. ${e.page_from}–${e.page_to}`) : null;
  const edited = "edited" in e && e.edited;
  const conflict = "conflict" in e ? e.conflict : null;
  return (
    <span className="ct-proof">
      {edited && <span className="muted">Entered by a person. </span>}
      {!edited && e.quote && (
        <>
          <q>{e.quote}</q>{" "}
          {docId ? (
            <button
              className="link"
              onClick={(ev) => {
                ev.stopPropagation();
                props.onInspect(e.chunk_id ? { kind: "chunk", docId, chunkId: e.chunk_id, terms: [e.quote!] } : { kind: "doc", docId });
              }}
            >
              {pages ?? "source"}
            </button>
          ) : (
            pages && <span className="muted">{pages}</span>
          )}
        </>
      )}
      {!edited && e.flag && <span className="ct-flag">{e.flag}</span>}
      {conflict && <span className="ct-flag">{conflict}</span>}
    </span>
  );
}

// ---------------------------------------------------------------- deadlines

function Deadlines(props: {
  matterId: string | null;
  view: View;
  extra: DeadlineExtra;
  setExtra: (x: DeadlineExtra) => void;
  rev: number;
  onChanged: () => void;
  onInspect: (s: Selection) => void;
  onOpenContract: (id: string) => void;
}) {
  const { extra, setExtra } = props;
  const key = JSON.stringify(extra);
  const rows = useLoad(
    () => contractsApi.deadlines(props.matterId, { ...FILTER[props.view], ...extra }),
    [props.matterId, props.view, key, props.rev],
  );
  const matter = useLoad(props.matterId ? () => api.matter(props.matterId!) : null, [props.matterId]);
  const canAdd = !!matter.data?.my_role && matter.data.my_role !== "viewer";
  const [editing, setEditing] = useState<string | null>(null); // a deadline id, or "new"
  const set = (x: Partial<DeadlineExtra>) => setExtra({ ...extra, ...x });
  const filtered = Object.values(extra).some((v) => v !== undefined && v !== "" && v !== false);

  return (
    <>
      <div className="toolbar ct-filters">
        <label className="field field-inline">
          <span>Kind</span>
          <select value={extra.kind ?? ""} onChange={(e) => set({ kind: (e.target.value || undefined) as DeadlineKind | undefined })}>
            <option value="">Any</option>
            {(Object.keys(KIND) as DeadlineKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND[k]}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-inline">
          <span>Due from</span>
          <input type="date" value={extra.due_from ?? ""} onChange={(e) => set({ due_from: e.target.value || undefined })} />
        </label>
        <label className="field field-inline">
          <span>to</span>
          <input type="date" value={extra.due_to ?? ""} onChange={(e) => set({ due_to: e.target.value || undefined })} />
        </label>
        <label className="check">
          <input type="checkbox" checked={!!extra.contracts_only} onChange={(e) => set({ contracts_only: e.target.checked || undefined })} /> Contracts
          only
        </label>
        {!props.matterId && (
          <label className="check">
            <input type="checkbox" checked={!!extra.shared} onChange={(e) => set({ shared: e.target.checked || undefined })} /> Shared with me
          </label>
        )}
        {filtered && (
          <button className="btn btn-quiet btn-small" onClick={() => setExtra({})}>
            Clear
          </button>
        )}
      </div>
      {canAdd &&
        (editing === "new" ? (
          <DeadlineForm matterId={props.matterId!} onClose={() => setEditing(null)} onSaved={props.onChanged} />
        ) : (
          <button className="btn ct-add" onClick={() => setEditing("new")}>
            Add a deadline
          </button>
        ))}
      {rows.error && <ErrorNote>{rows.error}</ErrorNote>}
      {rows.data?.length === 0 && (
        <Empty title={props.view === "open" ? "No open deadlines" : "Nothing here"}>
          {props.view === "open"
            ? props.matterId
              ? "Dates found in documents and dates you add appear here, earliest first."
              : "Open a matter and use its Contracts & dates tab to find dates in its documents."
            : "Choose another filter to see more."}
        </Empty>
      )}
      {rows.data && rows.data.length > 0 && (
        <DeadlineTable
          rows={rows.data}
          showMatter={!props.matterId}
          editing={editing}
          onEdit={setEditing}
          onChanged={props.onChanged}
          onInspect={props.onInspect}
          onOpenContract={props.onOpenContract}
        />
      )}
    </>
  );
}

function DeadlineTable(props: {
  rows: Deadline[];
  showMatter: boolean;
  editing: string | null;
  onEdit: (id: string | null) => void;
  onChanged: () => void;
  onInspect: (s: Selection) => void;
  onOpenContract: ((id: string) => void) | null;
}) {
  const [err, setErr] = useState<string | null>(null);
  async function act(d: Deadline, body: Parameters<typeof contractsApi.updateDeadline>[1]) {
    setErr(null);
    try {
      await contractsApi.updateDeadline(d.id, body);
      props.onChanged();
    } catch (e) {
      setErr(errorText(e));
    }
  }
  return (
    <>
      {err && <ErrorNote>{err}</ErrorNote>}
      <table className="table ct-table">
        <thead>
          <tr>
            <th>Due</th>
            <th>Deadline</th>
            {props.showMatter && <th>Matter</th>}
            <th>Assigned to</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {props.rows.map((d) =>
            props.editing === d.id ? (
              <tr key={d.id} className="is-static">
                <td colSpan={props.showMatter ? 5 : 4}>
                  <DeadlineForm matterId={d.matter_id} deadline={d} onClose={() => props.onEdit(null)} onSaved={props.onChanged} />
                </td>
              </tr>
            ) : (
              <tr key={d.id} className={`is-static ct-u-${d.urgency}`}>
                <td className="nowrap ct-due">
                  <strong>{day(d.due_date)}</strong>
                  <small>{d.status === "open" ? inDays(d.days_left) : `${label(d.status)}${d.closed_by ? ` · ${d.closed_by.name}` : ""}`}</small>
                </td>
                <td className="cell-title">
                  <span className="chip">{KIND[d.kind]}</span> {d.title}
                  {!d.confirmed_by && d.status === "open" && <span className="chip ct-chip-check">To check</span>}
                  <Proof proof={d} docId={d.document_id} onInspect={props.onInspect} />
                  {d.notes && <small className="muted">{d.notes}</small>}
                </td>
                {props.showMatter && <td>{d.matter_title}</td>}
                <td>{d.assigned_to?.name ?? <span className="muted">–</span>}</td>
                <td className="ct-actions">
                  {d.contract_id && d.source === "contract" && props.onOpenContract && (
                    <button className="btn btn-small" onClick={() => props.onOpenContract!(d.contract_id!)}>
                      {d.confirmed_by || !d.can_edit ? "Open contract" : "Check contract"}
                    </button>
                  )}
                  {d.can_edit && d.status === "open" && (
                    <>
                      {!d.confirmed_by && d.source !== "contract" && (
                        <button className="btn btn-small btn-primary" onClick={() => act(d, { confirmed: true })}>
                          Confirm
                        </button>
                      )}
                      <button className="btn btn-small" onClick={() => act(d, { status: "done" })}>
                        Done
                      </button>
                      <button className="btn btn-small btn-quiet" onClick={() => props.onEdit(d.id)}>
                        Edit
                      </button>
                      <button className="btn btn-small btn-quiet btn-danger-text" onClick={() => act(d, { status: "dismissed" })}>
                        Dismiss
                      </button>
                    </>
                  )}
                  {d.can_edit && d.status !== "open" && (
                    <button className="btn btn-small btn-quiet" onClick={() => act(d, { status: "open" })}>
                      Reopen
                    </button>
                  )}
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </>
  );
}

function DeadlineForm(props: { matterId: string; deadline?: Deadline; onClose: () => void; onSaved: () => void }) {
  const d = props.deadline;
  const fixed = d?.source === "contract"; // its date and title belong to the contract
  const people = useLoad(() => api.people(props.matterId), [props.matterId]);
  const [f, setF] = useState<DeadlineInput>({
    title: d?.title ?? "",
    kind: d?.kind ?? "other",
    due_date: d?.due_date ?? "",
    remind_days: d?.remind_days ?? null,
    notes: d?.notes ?? null,
    assigned_to: d?.assigned_to?.id ?? null,
  });
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const walled = new Set((people.data?.walls ?? []).map((w) => w.user_id));
  const set = (x: Partial<DeadlineInput>) => setF((old) => ({ ...old, ...x }));

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setErr(null);
    try {
      const { remind_days, notes, assigned_to } = f;
      if (!d) await contractsApi.addDeadline(props.matterId, f);
      else if (fixed) await contractsApi.updateDeadline(d.id, { notes, assigned_to, ...(remind_days === null ? {} : { remind_days }) });
      else await contractsApi.updateDeadline(d.id, { title: f.title, kind: f.kind, due_date: f.due_date, notes, assigned_to, ...(remind_days === null ? {} : { remind_days }) });
      props.onClose();
      props.onSaved();
    } catch (x) {
      setErr(errorText(x));
      setSaving(false);
    }
  }

  return (
    <form className="card ct-form" onSubmit={save}>
      <label className="field ct-wide">
        <span>What must happen</span>
        <input required autoFocus disabled={fixed} value={f.title} onChange={(e) => set({ title: e.target.value })} maxLength={300} />
      </label>
      <label className="field">
        <span>Due date</span>
        <input type="date" required disabled={fixed} value={f.due_date} onChange={(e) => set({ due_date: e.target.value })} />
      </label>
      <label className="field">
        <span>Kind</span>
        <select disabled={fixed} value={f.kind} onChange={(e) => set({ kind: e.target.value as DeadlineKind })}>
          {(fixed ? [f.kind] : PERSON_KINDS).map((k) => (
            <option key={k} value={k}>
              {KIND[k]}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Assigned to</span>
        <select value={f.assigned_to ?? ""} onChange={(e) => set({ assigned_to: e.target.value || null })}>
          <option value="">Nobody</option>
          {(people.data?.members ?? [])
            .filter((m) => !walled.has(m.user_id))
            .map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {m.name}
              </option>
            ))}
        </select>
      </label>
      <label className="field">
        <span>Remind, days before</span>
        <input
          type="number"
          min={0}
          max={365}
          placeholder="Default"
          value={f.remind_days ?? ""}
          onChange={(e) => set({ remind_days: e.target.value === "" ? null : Number(e.target.value) })}
        />
      </label>
      <label className="field ct-wide">
        <span>Notes</span>
        <input value={f.notes ?? ""} onChange={(e) => set({ notes: e.target.value || null })} />
      </label>
      {err && <ErrorNote>{err}</ErrorNote>}
      <div className="row ct-wide">
        <button className="btn btn-primary" disabled={saving}>
          {d ? "Save" : "Add deadline"}
        </button>
        <button type="button" className="btn btn-quiet" onClick={props.onClose}>
          Cancel
        </button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- contracts

function Contracts(props: {
  matterId: string | null;
  rev: number;
  onOpen: (id: string) => void;
  filter: ContractFilter;
  setFilter: (f: ContractFilter) => void;
  onChanged: () => void;
}) {
  const { filter: f, setFilter } = props;
  const key = JSON.stringify(f);
  const rows = useLoad(() => contractsApi.contracts(props.matterId, f), [props.matterId, key, props.rev]);
  const matter = useLoad(props.matterId ? () => api.matter(props.matterId!) : null, [props.matterId]);
  const users = useLoad(() => api.users(), []);
  const canAdd = !!matter.data?.my_role && matter.data.my_role !== "viewer";
  const [more, setMore] = useState(false);
  const [importing, setImporting] = useState(false);
  const set = (x: Partial<ContractFilter>) => setFilter({ ...f, ...x });
  const filtered = Object.values(f).some((v) => v !== undefined && v !== "" && v !== false);
  const people = (users.data ?? []).filter((u) => u.role !== "client");
  return (
    <>
      <div className="toolbar ct-filters">
        <label className="field field-inline">
          <span>Find</span>
          <input value={f.q ?? ""} onChange={(e) => set({ q: e.target.value || undefined })} placeholder="Title, party, client, matter" />
        </label>
        <label className="field field-inline">
          <span>Status</span>
          <select value={f.state ?? ""} onChange={(e) => set({ state: (e.target.value || undefined) as ContractState | undefined, ending: undefined })}>
            <option value="">Any</option>
            {(Object.keys(STATE) as ContractState[]).map((s) => (
              <option key={s} value={s}>
                {STATE[s]}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-inline">
          <span>Type</span>
          <select value={f.contract_type ?? ""} onChange={(e) => set({ contract_type: (e.target.value || undefined) as ContractType | undefined })}>
            <option value="">Any</option>
            {TYPES.map((t) => (
              <option key={t} value={t}>
                {TYPE_LABEL[t]}
              </option>
            ))}
          </select>
        </label>
        <button className="btn btn-quiet btn-small" onClick={() => setMore((m) => !m)} aria-expanded={more}>
          {more ? "Fewer filters" : "More filters"}
        </button>
        {filtered && (
          <button className="btn btn-quiet btn-small" onClick={() => setFilter({})}>
            Clear
          </button>
        )}
        <span className="toolbar-gap" />
        {canAdd && (
          <>
            <button className="btn btn-quiet" onClick={() => setImporting((v) => !v)}>
              Import a register…
            </button>
            <button className="btn" onClick={() => props.onOpen("new")}>
              Add a contract
            </button>
          </>
        )}
      </div>
      {more && (
        <div className="toolbar ct-filters">
          <label className="field field-inline">
            <span>Stage</span>
            <select value={f.stage ?? ""} onChange={(e) => set({ stage: (e.target.value || undefined) as Stage | undefined })}>
              <option value="">Any</option>
              {STAGES.map((s) => (
                <option key={s} value={s}>
                  {STAGE_LABEL[s]}
                </option>
              ))}
            </select>
          </label>
          <label className="field field-inline">
            <span>Owner</span>
            <select value={f.owner_id ?? ""} onChange={(e) => set({ owner_id: e.target.value || undefined })}>
              <option value="">Anyone</option>
              {people.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field field-inline">
            <span>Client</span>
            <input value={f.client ?? ""} onChange={(e) => set({ client: e.target.value || undefined })} />
          </label>
          <label className="field field-inline">
            <span>Ends from</span>
            <input type="date" value={f.ends_from ?? ""} onChange={(e) => set({ ends_from: e.target.value || undefined })} />
          </label>
          <label className="field field-inline">
            <span>to</span>
            <input type="date" value={f.ends_to ?? ""} onChange={(e) => set({ ends_to: e.target.value || undefined })} />
          </label>
          <label className="field field-inline">
            <span>Value at least</span>
            <input type="number" min={0} value={f.min_amount ?? ""} onChange={(e) => set({ min_amount: e.target.value || undefined })} />
          </label>
          <label className="check">
            <input type="checkbox" checked={!!f.mine} onChange={(e) => set({ mine: e.target.checked || undefined })} /> Mine
          </label>
          {!props.matterId && (
            <label className="check">
              <input type="checkbox" checked={!!f.shared} onChange={(e) => set({ shared: e.target.checked || undefined })} /> Shared with me
            </label>
          )}
          <label className="check">
            <input type="checkbox" checked={!!f.unchecked} onChange={(e) => set({ unchecked: e.target.checked || undefined })} /> Not checked yet
          </label>
        </div>
      )}
      {f.ending && <p className="muted">Showing contracts ending soon, and those past an automatic renewal to check.</p>}
      {importing && props.matterId && (
        <ImportRegister
          matterId={props.matterId}
          onClose={() => setImporting(false)}
          onDone={props.onChanged}
          onOpen={props.onOpen}
        />
      )}
      {rows.error && <ErrorNote>{rows.error}</ErrorNote>}
      {rows.data?.length === 0 && (
        <Empty title={filtered ? "No contracts match" : "No contracts yet"}>
          {filtered ? "Clear the filters to see more." : "Agreements in a matter's documents are added when they are read for dates."}
        </Empty>
      )}
      {rows.data && rows.data.length > 0 && (
        <div className="ct-table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Contract</th>
                {!props.matterId && <th>Matter</th>}
                <th>Type</th>
                <th>Status</th>
                <th>Owner</th>
                <th>Ends</th>
                <th>Give notice by</th>
                <th>Value</th>
              </tr>
            </thead>
            <tbody>
              {rows.data.map((c) => (
                <tr key={c.id} tabIndex={0} onClick={() => props.onOpen(c.id)} onKeyDown={(e) => e.key === "Enter" && props.onOpen(c.id)}>
                  <td className="cell-title">
                    {c.title} {!c.confirmed_by && c.stage === "signed" && <span className="chip ct-chip-check">To check</span>}
                    {c.access === "shared" && <span className="chip">Shared with you</span>}
                    {(c.counterparty || c.parties) && <small className="muted">{c.counterparty ?? c.parties}</small>}
                  </td>
                  {!props.matterId && (
                    <td className="cell-title">
                      {c.matter_title}
                      <small className="muted">{c.client}</small>
                    </td>
                  )}
                  <td>{c.contract_type ? TYPE_LABEL[c.contract_type] : "–"}</td>
                  <td>
                    <StateChip c={c} />
                  </td>
                  <td>{c.owner?.name ?? "–"}</td>
                  <td className="nowrap">
                    {day(c.ends_on)}
                    {c.days_left !== null && c.state !== "terminated" && c.state !== "pending" && <small className="ct-sub">{inDays(c.days_left)}</small>}
                  </td>
                  <td className="nowrap">{day(c.notice_deadline)}</td>
                  <td className="nowrap">{amount(c) ?? c.value ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function amount(c: { amount: string | null; currency: string | null }): string | null {
  if (c.amount === null) return null;
  const n = Number(c.amount);
  return c.currency === "INR" || !c.currency
    ? `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`
    : `${c.currency} ${n.toLocaleString("en-GB", { maximumFractionDigits: 2 })}`;
}

/** Bring an existing register into this matter from Excel or CSV (gap C10). */
function ImportRegister(props: { matterId: string; onClose: () => void; onDone: () => void; onOpen: (id: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [out, setOut] = useState<ImportResult | null>(null);
  async function go(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setErr(null);
    try {
      setOut(await contractsApi.importRegister(props.matterId, file));
      props.onDone();
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="card ct-import" onSubmit={go}>
      <p>
        Choose an Excel workbook (.xlsx) or a CSV file. The first row names the columns: a <strong>Title</strong> (or Contract) column
        is needed; Counterparty, Type, Start date, End date, Renewal, Notice (such as 3 months), Amount, Currency, Value, Owner (e-mail
        or name), Department, Term and Notes are read when present. Rows already on this matter's register are skipped.
      </p>
      <div className="row">
        <input type="file" accept=".xlsx,.csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} aria-label="Register file" />
        <button className="btn btn-primary" disabled={!file || busy}>
          {busy ? "Importing…" : "Import"}
        </button>
        <button type="button" className="btn btn-quiet" onClick={props.onClose}>
          Close
        </button>
      </div>
      {err && <ErrorNote>{err}</ErrorNote>}
      {out && (
        <>
          <p>
            Added {out.added}, skipped {out.skipped}
            {out.errors ? `, ${out.errors} with problems` : ""}.
          </p>
          {out.rows.some((r) => r.status !== "added") && (
            <ul className="ct-problems">
              {out.rows
                .filter((r) => r.status !== "added")
                .map((r) => (
                  <li key={r.row}>
                    Row {r.row}
                    {r.title ? ` (${r.title})` : ""}: {r.message}
                  </li>
                ))}
            </ul>
          )}
        </>
      )}
    </form>
  );
}

function StateChip({ c }: { c: Contract }) {
  return c.stage !== "signed" ? (
    <span className="chip ct-s-pending">{STAGE_LABEL[c.stage]}</span>
  ) : (
    <span className={`chip ct-s-${c.state}`}>{STATE[c.state]}</span>
  );
}

const BLANK: ContractFields = {
  title: "",
  parties: null,
  value: null,
  effective_date: null,
  expiry_date: null,
  term: null,
  renewal: null,
  notice_count: null,
  notice_unit: null,
  terminated_on: null,
  notes: null,
  contract_type: null,
  owner_id: null,
  department: null,
  counterparty: null,
  amount: null,
  currency: null,
  signed_on: null,
};

function fieldsOf(c: Contract): ContractFields {
  const all = { ...c, owner_id: c.owner?.id ?? null } as unknown as ContractFields;
  return Object.fromEntries((Object.keys(BLANK) as (keyof ContractFields)[]).map((k) => [k, all[k]])) as ContractFields;
}

function ContractEditor(props: {
  id: string | null;
  matterId: string | null;
  who: Identity | null;
  onInspect: (s: Selection) => void;
  onBack: () => void;
  onOpen: (id: string) => void;
  onChanged: () => void;
}) {
  const [rev, setRev] = useState(0);
  const load = useLoad(props.id ? () => contractsApi.contract(props.id!) : null, [props.id, rev]);
  const c = load.data;
  const [edits, setEdits] = useState<Partial<ContractFields>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState<Stage>("signed");
  const [action, setAction] = useState<"renew" | "end" | null>(null);
  const [asked, setAsked] = useState<Asked>(NO_ASK);
  const users = useLoad(() => api.users(), []);
  const people = (users.data ?? []).filter((u) => u.role !== "client");
  const saved = c ? fieldsOf(c) : BLANK;
  const f: ContractFields = { ...saved, ...edits };
  const canEdit = props.id ? !!c?.can_edit : true;
  const dirty = (Object.keys(edits) as (keyof ContractFields)[]).some((k) => edits[k] !== saved[k]);
  const set = (x: Partial<ContractFields>) => setEdits((old) => ({ ...old, ...x }));

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const refresh = () => {
    setEdits({});
    setRev((r) => r + 1);
    props.onChanged();
  };
  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      if (props.id) {
        await contractsApi.update(props.id, edits);
        refresh();
      } else {
        const made = await contractsApi.create(props.matterId!, { ...f, stage });
        props.onChanged();
        props.onOpen(made.id);
      }
    });
  };

  const proof = (key: string) => {
    const e = c?.evidence[key];
    return e ? <Proof proof={e} docId={c!.document_id} onInspect={props.onInspect} /> : null;
  };
  const text = (
    key: "title" | "parties" | "value" | "term" | "notes" | "counterparty" | "department",
    name: string,
    hint?: string,
  ) => (
    <label className={`field ${key === "title" || key === "parties" || key === "notes" ? "ct-wide" : ""}`}>
      <span>{name}</span>
      <input
        required={key === "title"}
        disabled={!canEdit}
        placeholder={hint}
        value={f[key] ?? ""}
        onChange={(e) => set({ [key]: key === "title" ? e.target.value : e.target.value || null })}
      />
      {proof(key)}
    </label>
  );
  const date = (key: "effective_date" | "expiry_date" | "terminated_on" | "signed_on", name: string) => (
    <label className="field">
      <span>{name}</span>
      <input type="date" disabled={!canEdit} value={f[key] ?? ""} onChange={(e) => set({ [key]: e.target.value || null })} />
      {proof(key)}
    </label>
  );

  return (
    <section>
      <button className="btn btn-quiet ct-back" onClick={props.onBack}>
        ← Back to the list
      </button>
      {load.error && <ErrorNote>{load.error}</ErrorNote>}
      {props.id && !c && !load.error && <p className="muted">Loading…</p>}
      {(c || !props.id) && (
        <>
          <div className="ct-head">
            <h2>{c ? c.title : "New contract"}</h2>
            {c && <StateChip c={c} />}
            {c?.document_id && c.access === "shared" ? (
              <button className="link" onClick={() => contractsApi.openDocument(c.id, c.document_title ?? "contract").catch((e) => setErr(errorText(e)))}>
                {c.document_title}
              </button>
            ) : c?.document_id ? (
              <button className="link" onClick={() => props.onInspect({ kind: "doc", docId: c.document_id! })}>
                {c.document_title}
              </button>
            ) : (
              c?.document_title && <span className="muted">{c.document_title}</span>
            )}
            <span className="toolbar-gap" />
            {c && (
              <button
                className="btn btn-quiet"
                title="One page in Word: the terms, the words each came from, and the dates to act on"
                onClick={() => contractsApi.summaryDocx(c.id).catch((e) => setErr(errorText(e)))}
              >
                Terms summary (Word)
              </button>
            )}
          </div>
          {c?.access === "firm_admin" && (
            <p className="note">
              You see this contract as a firm administrator: {c.matter_title} is not one of your matters. You can read its terms and
              dates, but not change them or open its documents.
            </p>
          )}
          {c?.access === "shared" && (
            <p className="note">
              This contract from {c.matter_title} was shared with you to read
              {c.shared_until ? ` until ${day(c.shared_until)}` : ""}.{" "}
              {c.can_open_document
                ? "You can open its document, but not change it or open the matter's other documents."
                : "You cannot change it or open the matter's documents."}
            </p>
          )}
          {c && c.stage !== "signed" && (
            <p className="note">
              Not signed yet: <strong>{STAGE_LABEL[c.stage]}</strong>.{" "}
              {c.draft_id
                ? "It follows its draft: the stage changes as the draft is reviewed, approved and sent for signature. When the signed copy comes back, it is read for dates."
                : "Its dates become deadlines once it is signed."}
            </p>
          )}
          {c && !c.confirmed_by && c.stage === "signed" && (
            <div className="note note-warn">
              <p>These terms were read by the AI. Check each one against its source, correct what is wrong, then confirm.</p>
              {c.can_edit && (
                <button
                  className="btn btn-primary"
                  disabled={busy || dirty}
                  title={dirty ? "Save your changes first" : undefined}
                  onClick={() => run(async () => { await contractsApi.confirm(c.id); refresh(); })}
                >
                  I have checked these terms
                </button>
              )}
            </div>
          )}
          {c?.state === "check_renewal" && (
            <p className="note note-warn">This contract renews automatically and its end date has passed. If it was renewed, record the renewal.</p>
          )}
          {c?.can_edit && c.stage === "signed" && (
            <LifeActions c={c} action={action} setAction={setAction} onDone={refresh} />
          )}
          <form className="ct-form ct-terms" onSubmit={save}>
            {text("title", "Title")}
            {!props.id && (
              <label className="field">
                <span>Stage</span>
                <select value={stage} onChange={(e) => setStage(e.target.value as Stage)}>
                  {STAGES.map((s) => (
                    <option key={s} value={s}>
                      {STAGE_LABEL[s]}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {c && !c.draft_id && c.stage !== "signed" && c.can_edit && (
              <label className="field">
                <span>Stage</span>
                <select
                  value={c.stage}
                  disabled={busy || dirty}
                  onChange={(e) => {
                    const next = e.target.value as Stage;
                    void run(async () => {
                      await contractsApi.update(c.id, { stage: next });
                      refresh();
                    });
                  }}
                >
                  {STAGES.map((s) => (
                    <option key={s} value={s}>
                      {STAGE_LABEL[s]}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="field">
              <span>Type</span>
              <select disabled={!canEdit} value={f.contract_type ?? ""} onChange={(e) => set({ contract_type: (e.target.value || null) as ContractType | null })}>
                <option value="">Not stated</option>
                {TYPES.map((t) => (
                  <option key={t} value={t}>
                    {TYPE_LABEL[t]}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Owner in the firm</span>
              <select disabled={!canEdit} value={f.owner_id ?? ""} onChange={(e) => set({ owner_id: e.target.value || null })}>
                <option value="">Nobody</option>
                {people.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
              </select>
            </label>
            {text("counterparty", "Counterparty", "The other side")}
            {text("department", "Department")}
            {text("parties", "Parties")}
            {date("effective_date", "Starts")}
            {date("expiry_date", "Ends (last day)")}
            {text("term", "Term, as written")}
            <label className="field">
              <span>At the end of the term</span>
              <select disabled={!canEdit} value={f.renewal ?? ""} onChange={(e) => set({ renewal: (e.target.value || null) as Renewal | null })}>
                <option value="">Not known</option>
                <option value="auto">Renews automatically</option>
                <option value="option">Renews by agreement or option</option>
                <option value="none">Does not renew</option>
              </select>
              {proof("renewal")}
            </label>
            <div className="field">
              <span id="ct-notice">Notice period</span>
              <div className="ct-notice" role="group" aria-labelledby="ct-notice">
                <input
                  type="number"
                  min={1}
                  max={1000}
                  aria-label="Number"
                  disabled={!canEdit}
                  value={f.notice_count ?? ""}
                  onChange={(e) =>
                    set(e.target.value ? { notice_count: Number(e.target.value), notice_unit: f.notice_unit ?? "days" } : { notice_count: null, notice_unit: null })
                  }
                />
                <select
                  aria-label="Unit"
                  disabled={!canEdit || !f.notice_count}
                  value={f.notice_unit ?? "days"}
                  onChange={(e) => set({ notice_unit: e.target.value as "days" | "months" })}
                >
                  <option value="days">days</option>
                  <option value="months">months</option>
                </select>
              </div>
              {c?.notice_deadline && !dirty && (
                <span className="ct-proof">
                  Give notice by <strong>{day(c.notice_deadline)}</strong>, counted back from the end date.
                </span>
              )}
              {proof("notice")}
            </div>
            {text("value", "Value, as written", "Rs. 2,40,000 a month")}
            <div className="field">
              <span id="ct-amount">Value as a number</span>
              <div className="ct-notice" role="group" aria-labelledby="ct-amount">
                <input
                  type="number"
                  min={0}
                  step="0.01"
                  aria-label="Amount"
                  disabled={!canEdit}
                  value={f.amount ?? ""}
                  onChange={(e) => set({ amount: e.target.value || null, currency: e.target.value ? (f.currency ?? "INR") : null })}
                />
                <input
                  aria-label="Currency"
                  maxLength={3}
                  disabled={!canEdit || !f.amount}
                  value={f.currency ?? "INR"}
                  onChange={(e) => set({ currency: e.target.value.toUpperCase() || null })}
                  style={{ width: "5em" }}
                />
              </div>
            </div>
            {date("signed_on", "Signed on")}
            {c?.terminated_on && (
              <div className="field">
                <span>Terminated</span>
                <span>
                  Ends on {day(c.terminated_on)}
                  {c.can_edit && (
                    <>
                      {" "}
                      <button
                        type="button"
                        className="link"
                        disabled={busy}
                        onClick={() => run(async () => { await contractsApi.update(c.id, { terminated_on: null }); refresh(); })}
                      >
                        Remove the termination
                      </button>
                    </>
                  )}
                </span>
              </div>
            )}
            {text("notes", "Notes")}
            {err && <ErrorNote>{err}</ErrorNote>}
            {canEdit && (
              <div className="row ct-wide">
                <button className="btn btn-primary" disabled={busy || (!!props.id && !dirty)}>
                  {props.id ? "Save changes" : "Add contract"}
                </button>
                {dirty && props.id && (
                  <button type="button" className="btn btn-quiet" onClick={() => setEdits({})}>
                    Discard changes
                  </button>
                )}
                <span className="toolbar-gap" />
                {c &&
                  (confirmDelete ? (
                    <>
                      <button type="button" className="btn btn-quiet" onClick={() => setConfirmDelete(false)}>
                        Keep
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger"
                        disabled={busy}
                        onClick={() => run(async () => { await contractsApi.remove(c.id); props.onChanged(); props.onBack(); })}
                      >
                        Remove from the register
                      </button>
                    </>
                  ) : (
                    <button type="button" className="btn btn-quiet btn-danger-text" onClick={() => setConfirmDelete(true)}>
                      Remove…
                    </button>
                  ))}
              </div>
            )}
          </form>
          {c?.confirmed_by && <p className="muted">Checked by {c.confirmed_by.name}.</p>}
          {c && c.document_title && <Clauses c={c} onInspect={props.onInspect} />}
          {c && c.can_open_document && props.who && <PlaybookCheck c={c} who={props.who} />}
          {c && (
            <details className="ct-ask">
              <summary>Ask about this contract</summary>
              <AskContracts matterId={c.matter_id} contractId={c.id} onOpen={props.onOpen} asked={asked} onAsked={setAsked} />
            </details>
          )}
          {c && (c.access === "edit" || c.access === "read") && <Sharing c={c} onChanged={() => setRev((r) => r + 1)} />}
          {c && c.events.length > 0 && <History c={c} />}
          {c && c.deadlines.length > 0 && (
            <>
              <h3>Deadlines of this contract</h3>
              <DeadlineTable
                rows={c.deadlines}
                showMatter={false}
                editing={editing}
                onEdit={setEditing}
                onChanged={() => {
                  setRev((r) => r + 1);
                  props.onChanged();
                }}
                onInspect={props.onInspect}
                onOpenContract={null}
              />
            </>
          )}
        </>
      )}
    </section>
  );
}

/** Record a renewal or a termination: what happened, when, and who did it (gaps A4, B1, B3). */
function LifeActions(props: {
  c: ContractDetail;
  action: "renew" | "end" | null;
  setAction: (a: "renew" | "end" | null) => void;
  onDone: () => void;
}) {
  const { c, action, setAction } = props;
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function go(e: FormEvent) {
    e.preventDefault();
    if (!when) return;
    setBusy(true);
    setErr(null);
    try {
      if (action === "renew") await contractsApi.renew(c.id, when, note.trim() || null);
      else await contractsApi.end(c.id, when, note.trim() || null);
      setAction(null);
      setWhen("");
      setNote("");
      props.onDone();
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  }
  if (!action)
    return (
      <div className="row ct-life">
        {!c.terminated_on && (
          <button className="btn" onClick={() => setAction("renew")}>
            Record a renewal…
          </button>
        )}
        {c.state !== "terminated" && (
          <button className="btn btn-quiet" onClick={() => setAction("end")}>
            {c.terminated_on ? "Change the termination…" : "Terminate…"}
          </button>
        )}
      </div>
    );
  return (
    <form className="card ct-form" onSubmit={go}>
      <label className="field">
        <span>{action === "renew" ? "New end date (last day of the new term)" : "Ends on (may be a later day)"}</span>
        <input type="date" required autoFocus value={when} onChange={(e) => setWhen(e.target.value)} />
      </label>
      <label className="field ct-wide">
        <span>Note (optional)</span>
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} />
      </label>
      <p className="muted ct-wide">
        {action === "renew"
          ? "The open dates of the current term are marked done by you and kept. The new term's end and last day to give notice become deadlines."
          : "Until that day the contract stays live and its end is a deadline. On that day it shows as terminated."}
      </p>
      {err && <ErrorNote>{err}</ErrorNote>}
      <div className="row ct-wide">
        <button className="btn btn-primary" disabled={busy || !when}>
          {action === "renew" ? "Record the renewal" : "Terminate"}
        </button>
        <button type="button" className="btn btn-quiet" onClick={() => setAction(null)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/** The headings of the contract's document: its clauses, in order (gap C9). */
function Clauses({ c, onInspect }: { c: ContractDetail; onInspect: (s: Selection) => void }) {
  const [open, setOpen] = useState(false);
  const list = useLoad(open ? () => contractsApi.clauses(c.id) : null, [open, c.id]);
  return (
    <details className="ct-clauses" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>Clauses</summary>
      {list.error && <ErrorNote>{list.error}</ErrorNote>}
      {list.data?.length === 0 && <p className="muted">No headings were found in its document.</p>}
      {list.data && list.data.length > 0 && (
        <ol className="ct-clause-list">
          {list.data.map((x, i) => (
            <li key={i}>
              {x.chunk_id && c.document_id ? (
                <button className="link" onClick={() => onInspect({ kind: "chunk", docId: c.document_id!, chunkId: x.chunk_id!, terms: [x.heading] })}>
                  {x.number ? `${x.number} ` : ""}
                  {x.heading}
                </button>
              ) : (
                <span>
                  {x.number ? `${x.number} ` : ""}
                  {x.heading}
                </span>
              )}
              {x.page !== null && <span className="muted"> · p. {x.page}</span>}
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}

/** Check the contract's document against one of the firm's playbooks (gap C8). */
function PlaybookCheck({ c, who }: { c: ContractDetail; who: Identity }) {
  const [open, setOpen] = useState(false);
  const text = useLoad(open ? () => contractsApi.text(c.id) : null, [open, c.id]);
  return (
    <details className="ct-clauses" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>Check against a playbook</summary>
      {text.error && <ErrorNote>{text.error}</ErrorNote>}
      {text.data?.truncated && <p className="muted">This document is very long: only its first part is checked.</p>}
      {text.data && (
        <ClausesPanel target={{ getText: () => text.data!.text, label: c.title }} who={who} onInsert={null} />
      )}
    </details>
  );
}

const EVENT: Record<ContractDetail["events"][number]["kind"], string> = {
  registered: "Added to the register",
  stage: "Stage changed",
  signed: "Signed",
  renewed: "Renewed",
  terminated: "Terminated",
};

function History({ c }: { c: ContractDetail }) {
  return (
    <div className="ct-history">
      <h3>History</h3>
      <ul>
        {c.events.map((e, i) => (
          <li key={i}>
            <strong>{EVENT[e.kind]}</strong> {day(e.on_date)}
            {e.kind === "renewed" && typeof e.detail.until === "string" && ` · until ${day(e.detail.until)}`}
            {e.kind === "stage" && typeof e.detail.stage === "string" && ` · ${STAGE_LABEL[e.detail.stage as Stage] ?? e.detail.stage}`}
            {e.by ? <span className="muted"> · {e.by.name}</span> : <span className="muted"> · by the system</span>}
            {typeof e.detail.note === "string" && e.detail.note && <span className="muted"> · “{e.detail.note}”</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Share one contract with colleagues who are not on its matter: they read its terms and dates, and its document
 * only if allowed, until a date if one is set (gap C17). */
function Sharing({ c, onChanged }: { c: ContractDetail; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const users = useLoad(open ? () => api.users() : null, [open]);
  const people = useLoad(open ? () => api.people(c.matter_id) : null, [open, c.matter_id]);
  const [picked, setPicked] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [until, setUntil] = useState("");
  const [withDoc, setWithDoc] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const onMatter = new Set((people.data?.members ?? []).map((m) => m.user_id));
  const walled = new Set((people.data?.walls ?? []).map((w) => w.user_id));
  const choices = (users.data ?? []).filter((u) => u.role !== "client" && !onMatter.has(u.id) && !walled.has(u.id));

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setErr(null);
    try {
      await fn();
      setPicked([]);
      setNote("");
      setUntil("");
      setWithDoc(false);
      onChanged();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ct-share">
      <h3>Shared outside the matter</h3>
      {c.shares.length === 0 ? (
        <p className="muted">Only the people on {c.matter_title} (and firm administrators) see this contract.</p>
      ) : (
        <ul className="ct-share-list">
          {c.shares.map((s) => (
            <li key={s.user.id} className={s.expired ? "muted" : ""}>
              <strong>{s.user.name}</strong> <span className="muted">{s.email}</span>
              {s.note && <span className="muted"> · “{s.note}”</span>}
              <span className="muted">
                {" "}
                · {s.can_open_document ? "terms and document" : "terms only"}
                {s.expires_on ? (s.expired ? ` · ended ${day(s.expires_on)}` : ` · until ${day(s.expires_on)}`) : ""} · shared by{" "}
                {s.shared_by.name}
              </span>{" "}
              {c.can_edit && (
                <button className="link" disabled={busy} onClick={() => act(() => contractsApi.unshare(c.id, s.user.id))}>
                  Stop sharing
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {c.can_edit &&
        (open ? (
          <form
            className="ct-share-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (picked.length)
                void act(() =>
                  contractsApi.share(c.id, { user_ids: picked, note: note.trim() || null, expires_on: until || null, can_open_document: withDoc }),
                );
            }}
          >
            <fieldset className="ct-share-people">
              <legend>Colleagues</legend>
              {choices.length === 0 && <p className="muted">Everyone else is on the matter or walled off it.</p>}
              {choices.map((u) => (
                <label key={u.id} className="check">
                  <input
                    type="checkbox"
                    checked={picked.includes(u.id)}
                    onChange={(e) => setPicked((old) => (e.target.checked ? [...old, u.id] : old.filter((x) => x !== u.id)))}
                  />{" "}
                  {u.name} · {roleName(u.role)}
                  {c.shares.some((s) => s.user.id === u.id) && <span className="muted"> (already shared: this updates it)</span>}
                </label>
              ))}
            </fieldset>
            <div className="row">
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why they need it (optional)" maxLength={1000} />
              <label className="field field-inline">
                <span>Until</span>
                <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} aria-label="Shared until" />
              </label>
              <label className="check">
                <input type="checkbox" checked={withDoc} onChange={(e) => setWithDoc(e.target.checked)} /> They may open its document
              </label>
            </div>
            <div className="row">
              <button className="btn btn-primary" disabled={!picked.length || busy}>
                Share {picked.length > 1 ? `with ${picked.length} people` : ""}
              </button>
              <button type="button" className="btn btn-quiet" onClick={() => setOpen(false)}>
                Cancel
              </button>
            </div>
            <p className="muted">
              They see this contract's terms and dates in their Contracts &amp; deadlines and on their dashboard, and its document if
              you allow it, but not the matter or its other documents. Leave Until empty to share with no end date. Only the matter
              lead or a partner on the matter can share.
            </p>
          </form>
        ) : (
          <button className="btn btn-quiet" onClick={() => setOpen(true)}>
            Share with colleagues…
          </button>
        ))}
      {err && <ErrorNote>{err}</ErrorNote>}
    </div>
  );
}

/** Saved views: a named set of filters, yours or shared with the firm. Opening one only sets the filters. */
function Views(props: {
  page: ViewPage;
  current: SavedView["filters"];
  onApply: (filters: SavedView["filters"]) => void;
}) {
  const [rev, setRev] = useState(0);
  const list = useLoad(() => contractsApi.views(props.page), [props.page, rev]);
  const [chosen, setChosen] = useState("");
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [shared, setShared] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const views = list.data ?? [];
  const picked = views.find((v) => v.id === chosen);

  async function act(fn: () => Promise<void>) {
    setErr(null);
    try {
      await fn();
      setRev((r) => r + 1);
    } catch (e) {
      setErr(errorText(e));
    }
  }

  return (
    <div className="ct-views">
      <select
        aria-label="Saved views"
        value={chosen}
        onChange={(e) => {
          setChosen(e.target.value);
          const v = views.find((x) => x.id === e.target.value);
          if (v) props.onApply(v.filters);
        }}
      >
        <option value="">Saved views…</option>
        {views.some((v) => v.mine) && (
          <optgroup label="Yours">
            {views.filter((v) => v.mine).map((v) => (
              <option key={v.id} value={v.id}>
                {v.name}
                {v.shared ? " (shared)" : ""}
              </option>
            ))}
          </optgroup>
        )}
        {views.some((v) => !v.mine) && (
          <optgroup label="Shared by colleagues">
            {views.filter((v) => !v.mine).map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} · {v.owner.name}
              </option>
            ))}
          </optgroup>
        )}
      </select>
      {picked?.mine && (
        <>
          <button
            className="btn btn-quiet btn-small"
            title="Save the filters shown now into this view"
            onClick={() => act(async () => void (await contractsApi.updateView(picked.id, { filters: props.current })))}
          >
            Update
          </button>
          <button
            className="btn btn-quiet btn-small btn-danger-text"
            onClick={() =>
              act(async () => {
                await contractsApi.deleteView(picked.id);
                setChosen("");
              })
            }
          >
            Delete
          </button>
        </>
      )}
      {saving ? (
        <form
          className="ct-views-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) return;
            void act(async () => {
              const v = await contractsApi.saveView({ name: name.trim(), page: props.page, filters: props.current, shared });
              setChosen(v.id);
              setSaving(false);
              setName("");
              setShared(false);
            });
          }}
        >
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Name this view" maxLength={100} />
          <label className="check">
            <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> Share with the firm
          </label>
          <button className="btn btn-primary btn-small" disabled={!name.trim()}>
            Save
          </button>
          <button type="button" className="btn btn-quiet btn-small" onClick={() => setSaving(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button className="btn btn-quiet btn-small" onClick={() => setSaving(true)}>
          Save view…
        </button>
      )}
      {err && <span className="ct-flag">{err}</span>}
    </div>
  );
}
