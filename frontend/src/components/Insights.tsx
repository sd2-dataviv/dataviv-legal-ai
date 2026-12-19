// Live contract dashboard, team efficiency, the admin's firm overview, and talking to contracts (Step 10).
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { errorText } from "../api";
import {
  contractsApi,
  day,
  STAGE_LABEL,
  STATE_LABEL,
  type AskAnswer,
  type AskTurn,
  type Bucket,
  type ContractFilter,
  type ContractState,
  type DeadlineFilter,
  type Insights,
  type Stage,
} from "../contracts-api";
import { useInterval, useLoad } from "../hooks";
import { Empty, ErrorNote } from "./ui";
import { roleName } from "./UserMenu";
import "./insights.css";

const REFRESH_MS = 30000;
const STATES: ContractState[] = ["expired", "check_renewal", "expiring", "active", "no_end_date", "terminated", "pending"];
const STAGES: Stage[] = ["drafting", "in_review", "approved", "out_for_signature"];
const SERIES = ["var(--series-1)", "var(--series-2)"];

/** Where a click on the dashboard leads: the Contracts or the Deadlines list, filtered (gap C12). */
export type Drill = { contracts: ContractFilter } | { deadlines: DeadlineFilter };

/** True while the browser tab is in front, so a dashboard left open in the background stops calling the API. */
export function useVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState === "visible");
  useEffect(() => {
    const on = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return visible;
}

function time(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function pct(r: number | null): string {
  return r === null ? "–" : `${Math.round(r * 100)}%`;
}

function hours(h: number | null): string {
  if (h === null) return "–";
  return h < 48 ? `${h} h` : `${Math.round(h / 24)} days`;
}

function money(amounts: Record<string, number>): string {
  const parts = Object.entries(amounts).map(([cur, v]) =>
    cur === "INR"
      ? `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`
      : `${cur} ${v.toLocaleString("en-GB", { maximumFractionDigits: 0 })}`,
  );
  return parts.length ? parts.join(" + ") : "–";
}

function lastDay(iso: string): string {
  const [y, m] = iso.split("-").map(Number);
  const d = new Date(Date.UTC(y, m, 0));
  return d.toISOString().slice(0, 10);
}

/** Dashboard over one matter, every matter the person can open, or (firm) the whole firm for an admin. */
export function Overview(props: { matterId: string | null; firm?: boolean; rev?: number; onOpen?: (d: Drill) => void }) {
  const [days, setDays] = useState(30);
  const [tick, setTick] = useState(0);
  const visible = useVisible();
  const load = useLoad(
    () => (props.firm ? contractsApi.firmInsights(days) : contractsApi.insights(props.matterId, days)),
    [props.matterId, props.firm, days, props.rev, tick],
  );
  useInterval(() => setTick((t) => t + 1), REFRESH_MS, visible);
  const d = load.data;

  return (
    <section className="in-wrap" aria-busy={load.loading}>
      <div className="toolbar">
        <label className="field field-inline">
          <span>Work done in the last</span>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>7 days</option>
            <option value={30}>30 days</option>
            <option value={90}>90 days</option>
            <option value={365}>12 months</option>
          </select>
        </label>
        <span className="toolbar-gap" />
        {d && (
          <span className="in-live" title="Refreshes every 30 seconds while this tab is open">
            <span className={`in-live-dot ${visible ? "is-on" : ""}`} aria-hidden="true" />
            Updated {time(d.generated_at)}
          </span>
        )}
        <button className="btn btn-quiet" onClick={() => setTick((t) => t + 1)} disabled={load.loading}>
          Refresh
        </button>
      </div>
      {load.error && <ErrorNote>{load.error}</ErrorNote>}
      {props.firm && (
        <p className="in-note">
          Every matter in the firm and everyone's contract work. To read the contracts themselves, open Contracts &amp; deadlines:
          as an administrator you see every matter's contracts and dates there, read only, except matters you are walled from.
          Each time this page loads, it is recorded in the audit log.
        </p>
      )}
      {d && <Dashboard d={d} onOpen={props.onOpen} />}
    </section>
  );
}

function Dashboard({ d, onOpen }: { d: Insights; onOpen?: (x: Drill) => void }) {
  const ending = d.by_state.expiring + d.by_state.check_renewal;
  const pending = STAGES.reduce((n, s) => n + (d.by_stage[s] ?? 0), 0);
  const go = (x: Drill) => (onOpen ? () => onOpen(x) : undefined);
  return (
    <>
      <div className="in-tiles">
        <Stat
          n={d.contracts}
          name={d.scope === "firm" ? "contracts in the firm" : "contracts"}
          sub={
            d.scope === "firm"
              ? `The firm has ${d.matters} ${d.matters === 1 ? "matter" : "matters"}`
              : d.shared_contracts
                ? `${d.shared_contracts} shared with you`
                : undefined
          }
          onClick={go({ contracts: {} })}
        />
        <Stat n={pending} name="not signed yet" sub="drafting, in review or out for signature" onClick={go({ contracts: { state: "pending" } })} />
        <Stat n={ending} name="ending soon or to check for renewal" tone={ending ? "amber" : ""} onClick={go({ contracts: { ending: true } })} />
        <Stat
          n={d.overdue}
          name="contract deadlines overdue"
          tone={d.overdue ? "red" : ""}
          sub={d.overdue_unassigned ? `${d.overdue_unassigned} with nobody assigned` : undefined}
          onClick={go({ deadlines: { overdue: true } })}
        />
        <Stat n={d.next_7} name="due in the next 7 days" onClick={go({ deadlines: { within_days: 7 } })} />
        <Stat
          n={d.contracts_closed}
          name={`contracts closed in ${period(d.days)}`}
          sub={`${d.contracts_signed} signed · ${d.contracts_renewed} renewed · ${d.contracts_ended} ended`}
        />
        <Stat
          n={d.closed}
          name={`deadlines done in ${period(d.days)}`}
          sub={d.on_time_rate !== null ? `${pct(d.on_time_rate)} on time, counting ${d.late} still overdue` : undefined}
          onClick={go({ deadlines: { status: "all", contracts_only: true } })}
        />
        <Stat n={d.approvals_decided} name="contract approvals decided" sub={d.decision_hours !== null ? `${hours(d.decision_hours)} on average` : undefined} />
      </div>
      {Object.keys(d.amounts).length > 0 && (
        <p className="in-note">Value of live signed contracts: {money(d.amounts)}.</p>
      )}

      <div className="in-grid">
        <Panel title="Contracts by state">
          {d.contracts ? (
            <Bars
              rows={STATES.map((s) => ({ label: STATE_LABEL[s], value: d.by_state[s] ?? 0, onClick: go({ contracts: { state: s } }) }))}
              unit="contracts"
            />
          ) : (
            <Empty title="No contracts yet">Open a matter's Contracts &amp; dates tab and click Find contracts and dates.</Empty>
          )}
        </Panel>
        <Panel title="Next 12 months">
          <Columns
            labels={d.endings.map((m) => month(m.month))}
            series={[
              { name: "Contracts ending", values: d.endings.map((m) => m.contracts_ending) },
              { name: "Last days to give notice", values: d.endings.map((m) => m.notice_days) },
            ]}
            mode="group"
            onPick={onOpen ? (i) => onOpen({ contracts: { ends_from: d.endings[i].month, ends_to: lastDay(d.endings[i].month) } }) : undefined}
          />
        </Panel>
        <Panel title="Contract work per week">
          <Columns
            labels={d.weeks.map((w) => day(w.start).replace(/ \d{4}$/, ""))}
            series={[
              { name: "Deadlines done on time", values: d.weeks.map((w) => w.on_time) },
              { name: "Done late", values: d.weeks.map((w) => w.closed - w.on_time) },
            ]}
            mode="stack"
            extra={(i) => `${d.weeks[i].added} added · ${d.weeks[i].contracts_closed} contracts closed`}
          />
        </Panel>
      </div>

      <div className="in-grid">
        {pending > 0 && (
          <Panel title="Not signed yet">
            <Bars
              rows={STAGES.map((s) => ({ label: STAGE_LABEL[s], value: d.by_stage[s] ?? 0, onClick: go({ contracts: { stage: s } }) }))}
              unit="contracts"
            />
          </Panel>
        )}
        <Breakdown title="Live contracts by type" rows={d.by_type} pick={(b) => go({ contracts: { contract_type: (b.key || undefined) as ContractFilter["contract_type"] } })} />
        <Breakdown title="By owner" rows={d.by_owner} pick={(b) => (b.key ? go({ contracts: { owner_id: b.key } }) : undefined)} />
        <Breakdown title="By client" rows={d.by_client} pick={(b) => (b.key ? go({ contracts: { client: b.key } }) : undefined)} />
      </div>

      <Panel title="Team">
        <Team d={d} />
      </Panel>
    </>
  );
}

/** Live signed contracts grouped one way: count, how many end soon, and their value. */
function Breakdown(props: { title: string; rows: Bucket[]; pick: (b: Bucket) => (() => void) | undefined }) {
  if (!props.rows.length) return null;
  return (
    <Panel title={props.title}>
      <table className="table in-table">
        <thead>
          <tr>
            <th />
            <th>Contracts</th>
            <th>End soon</th>
            <th>Value</th>
          </tr>
        </thead>
        <tbody>
          {props.rows.map((b) => {
            const open = props.pick(b);
            return (
              <tr key={b.key || "none"}>
                <td>
                  {open ? (
                    <button className="link" onClick={open}>
                      {b.label}
                    </button>
                  ) : (
                    b.label
                  )}
                </td>
                <td>{b.contracts}</td>
                <td className={b.ending_soon ? "in-warn" : ""}>{b.ending_soon}</td>
                <td>{money(b.amounts)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Panel>
  );
}

function period(days: number): string {
  return days === 365 ? "12 months" : `${days} days`;
}

function month(iso: string): string {
  const [y, m] = iso.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-GB", { month: "short" });
}

function Stat(props: { n: number; name: string; tone?: string; sub?: string; onClick?: () => void }) {
  const body = (
    <>
      <strong>{props.n}</strong>
      <span>{props.name}</span>
      {props.sub && <small>{props.sub}</small>}
    </>
  );
  const cls = `in-stat ${props.tone ? `in-${props.tone}` : ""}`;
  return props.onClick ? (
    <button className={`${cls} in-stat-link`} onClick={props.onClick} title="Open the list">
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function Panel(props: { title: string; children: ReactNode }) {
  return (
    <div className="in-panel">
      <h3>{props.title}</h3>
      {props.children}
    </div>
  );
}

/** One measure per category: horizontal bars, values written beside them. */
function Bars(props: { rows: { label: string; value: number; onClick?: () => void }[]; unit: string }) {
  const max = Math.max(1, ...props.rows.map((r) => r.value));
  return (
    <table className="in-bars">
      <tbody>
        {props.rows.map((r) => (
          <tr key={r.label} title={`${r.label}: ${r.value} ${props.unit}`}>
            <th scope="row">
              {r.onClick && r.value > 0 ? (
                <button className="link" onClick={r.onClick}>
                  {r.label}
                </button>
              ) : (
                r.label
              )}
            </th>
            <td>
              <span className="in-bar" style={{ width: `${(r.value / max) * 100}%` }} />
            </td>
            <td className="in-num">{r.value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Columns for one or two series, side by side (group) or on top of each other (stack). Hover shows the values. */
function Columns(props: {
  labels: string[];
  series: { name: string; values: number[] }[];
  mode: "group" | "stack";
  extra?: (i: number) => string;
  /** Click a column to open what it counts */
  onPick?: (i: number) => void;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const totals = props.labels.map((_, i) => props.series.reduce((a, s) => a + s.values[i], 0));
  const max = Math.max(
    1,
    ...(props.mode === "stack" ? totals : props.series.flatMap((s) => s.values)),
  );
  const empty = totals.every((t) => t === 0);
  return (
    <div className="in-cols-wrap">
      <div className="in-legend">
        {props.series.map((s, k) => (
          <span key={s.name}>
            <i style={{ background: SERIES[k] }} aria-hidden="true" /> {s.name}
          </span>
        ))}
        <button className="btn btn-quiet btn-small" onClick={() => setTable((t) => !t)}>
          {table ? "Chart" : "Table"}
        </button>
      </div>
      {table ? (
        <table className="table in-table">
          <thead>
            <tr>
              <th />
              {props.series.map((s) => (
                <th key={s.name}>{s.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {props.labels.map((l, i) => (
              <tr key={i}>
                <td>{l}</td>
                {props.series.map((s) => (
                  <td key={s.name}>{s.values[i]}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className={`in-cols ${empty ? "is-empty" : ""}`} onMouseLeave={() => setHover(null)}>
          {props.labels.map((l, i) => (
            <div
              key={i}
              className={`in-col ${hover === i ? "is-hover" : ""}`}
              onMouseEnter={() => setHover(i)}
              onFocus={() => setHover(i)}
              onClick={props.onPick && totals[i] > 0 ? () => props.onPick!(i) : undefined}
              onKeyDown={(e) => e.key === "Enter" && props.onPick && totals[i] > 0 && props.onPick(i)}
              style={props.onPick && totals[i] > 0 ? { cursor: "pointer" } : undefined}
              tabIndex={0}
              aria-label={`${l}: ${props.series.map((s) => `${s.name} ${s.values[i]}`).join(", ")}`}
            >
              <div className={`in-col-plot in-${props.mode}`}>
                {props.series.map((s, k) =>
                  s.values[i] > 0 || props.mode === "group" ? (
                    <span
                      key={s.name}
                      style={{ height: `${(s.values[i] / max) * 100}%`, background: SERIES[k] }}
                      className={s.values[i] === 0 ? "is-zero" : ""}
                    />
                  ) : null,
                )}
              </div>
              <span className="in-col-label">{l}</span>
              {hover === i && (
                <div className="in-tip" role="tooltip">
                  <b>{l}</b>
                  {props.series.map((s, k) => (
                    <span key={s.name}>
                      <i style={{ background: SERIES[k] }} aria-hidden="true" /> {s.name}: {s.values[i]}
                    </span>
                  ))}
                  {props.extra && <span>{props.extra(i)}</span>}
                </div>
              )}
            </div>
          ))}
          {empty && <p className="in-cols-empty">Nothing yet</p>}
        </div>
      )}
    </div>
  );
}

function Team({ d }: { d: Insights }) {
  if (!d.people.length) return <Empty title="Nobody on these matters yet" />;
  return (
    <>
      {d.people_limited && (
        <p className="in-note">You see the totals and your own work. Partners and administrators see everyone's.</p>
      )}
      {/* Ten columns: in a narrow window the table scrolls on its own, not the whole dashboard */}
      <div className="in-team-wrap">
      <table className="table in-team">
        <thead>
          <tr>
            <th>Person</th>
            <th title="Open deadlines assigned to them">Open</th>
            <th title="Of those, past their date">Overdue</th>
            <th title={`Contracts they had signed, renewed or ended in ${period(d.days)}`}>Contracts closed</th>
            <th title={`Contract deadlines they marked done in ${period(d.days)}`}>Deadlines done</th>
            <th title="Of those closed, done on or before the date">On time</th>
            <th title="Contracts, and dates found in documents, they checked against the document">Checked</th>
            <th title="Contract draft and contract workflow approvals they decided">Approvals</th>
            <th title="Average time from request to their decision">Time to decide</th>
            <th title="Draft approvals sent to them and not decided">Waiting on them</th>
          </tr>
        </thead>
        <tbody>
          {d.people.map((p) => (
            <tr key={p.user_id}>
              <td>
                {p.name} <span className="in-role">{roleName(p.firm_role)}</span>
              </td>
              <td>{p.open_assigned}</td>
              <td className={p.overdue_assigned ? "in-bad" : ""}>{p.overdue_assigned}</td>
              <td>{p.contracts_closed}</td>
              <td>{p.closed}</td>
              <td>{p.closed ? pct(p.closed_on_time / p.closed) : "–"}</td>
              <td>{p.checked}</td>
              <td>{p.decided}</td>
              <td>{hours(p.decision_hours)}</td>
              <td className={p.waiting_on_them ? "in-warn" : ""}>{p.waiting_on_them}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </>
  );
}

/** A conversation with the contracts: their terms on the register and their documents. Cited contracts open in
 * the register. Kept by the parent, so it is still there after opening a cited contract and coming back. */
export type Asked = { threadId: string | null; turns: { question: string; out: AskAnswer }[] };
export const NO_ASK: Asked = { threadId: null, turns: [] };

export function AskContracts(props: {
  matterId: string | null;
  /** One contract: its document is read in full */
  contractId?: string | null;
  onOpen: (contractId: string) => void;
  asked: Asked;
  onAsked: (a: Asked) => void;
}) {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [showPast, setShowPast] = useState(false);
  // Answers can take a minute or more on a busy model: show that it is still working, and for how long
  const [secs, setSecs] = useState(0);
  useInterval(() => setSecs((s) => s + 1), 1000, busy);
  const past = useLoad(showPast ? () => contractsApi.askThreads(props.contractId ?? null) : null, [showPast, props.contractId]);
  const { asked } = props;

  async function ask(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (q.length < 3) return;
    setSecs(0);
    setBusy(true);
    setErr(null);
    try {
      const out = await contractsApi.ask(q, {
        matter_id: props.contractId ? null : props.matterId,
        contract_id: props.contractId ?? null,
        thread_id: asked.threadId,
      });
      props.onAsked({ threadId: out.thread_id, turns: [...asked.turns, { question: q, out }] });
      setQuestion("");
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  }

  async function reopen(threadId: string) {
    setErr(null);
    try {
      const turns: AskTurn[] = await contractsApi.askThread(threadId);
      props.onAsked({
        threadId,
        turns: turns.map((t) => ({
          question: t.question,
          out: { answer: t.answer, sources: t.sources, considered: 0, total: 0, model: null, note: null, odd_dates: [], thread_id: threadId, documents_read: 0 },
        })),
      });
      setShowPast(false);
    } catch (x) {
      setErr(errorText(x));
    }
  }

  return (
    <section className="in-ask">
      {asked.turns.map((t, i) => (
        <div key={i} className="in-turn">
          <p className="in-q">{t.question}</p>
          <Answer out={t.out} onOpen={props.onOpen} />
        </div>
      ))}
      <form onSubmit={ask} className="in-ask-form">
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={
            asked.turns.length
              ? "Ask a follow-up question"
              : props.contractId
                ? "Ask about this contract, e.g. Can we terminate early? What is the liability cap?"
                : "Ask about your contracts, e.g. Which leases end before June? Which contracts have no liability cap?"
          }
          aria-label="Question about your contracts"
          maxLength={1000}
        />
        <button className="btn btn-primary" disabled={busy || question.trim().length < 3}>
          {busy ? "Asking…" : "Ask"}
        </button>
        {asked.turns.length > 0 && (
          <button type="button" className="btn btn-quiet" disabled={busy} onClick={() => props.onAsked(NO_ASK)}>
            New conversation
          </button>
        )}
        <button type="button" className="btn btn-quiet" onClick={() => setShowPast((v) => !v)}>
          {showPast ? "Hide earlier" : "Earlier conversations"}
        </button>
      </form>
      <p className="in-note">
        {props.contractId
          ? "The AI reads this contract's terms and its document. Each answer quotes the passages it used."
          : "The AI reads the contract list (terms, dates and states) and the passages of the contracts' documents that bear on your question. Ask a follow-up and it remembers the conversation."}
      </p>
      {showPast && (
        <div className="in-past">
          {past.error && <ErrorNote>{past.error}</ErrorNote>}
          {past.data?.length === 0 && <p className="muted">No earlier conversations.</p>}
          {past.data?.map((t) => (
            <button key={t.thread_id} className="link in-past-item" onClick={() => reopen(t.thread_id)}>
              {t.first_question} <span className="muted">· {day(t.started_at.slice(0, 10))} · {t.turns} {t.turns === 1 ? "question" : "questions"}</span>
            </button>
          ))}
        </div>
      )}
      {busy && (
        <p className="in-note" role="status">
          Reading the contracts… {secs} s. Answers can take a minute or two.
        </p>
      )}
      {err && <ErrorNote>{err}</ErrorNote>}
    </section>
  );
}

function Answer({ out, onOpen }: { out: AskAnswer; onOpen: (contractId: string) => void }) {
  const byRef = new Map(out.sources.map((s) => [s.ref, s]));
  return (
    <div className="in-answer">
      <p className="in-answer-text">
        {out.answer.split(/(\[[^\]]*S\d+[^\]]*\])/).map((part, i) => {
          const refs = part.match(/S\d+/g);
          if (!part.startsWith("[") || !refs) return <span key={i}>{part}</span>;
          return (
            <span key={i}>
              {refs.map((r) => {
                const s = byRef.get(r);
                return s ? (
                  <button key={r} className="cite" title={s.title} onClick={() => onOpen(s.contract_id)}>
                    {r.slice(1)}
                  </button>
                ) : null;
              })}
            </span>
          );
        })}
      </p>
      {out.odd_dates.length > 0 && (
        <p className="in-flag">
          Check {out.odd_dates.map(day).join(", ")}: no contract cited in the answer has this date, so the AI may have worked it
          out itself.
        </p>
      )}
      {out.note && <p className="in-note">{out.note}</p>}
      {out.sources.length > 0 && (
        <ol className="in-sources">
          {out.sources.map((s) => (
            <li key={s.ref} value={Number(s.ref.slice(1))}>
              <button className="link" onClick={() => onOpen(s.contract_id)}>
                {s.title}
              </button>{" "}
              <span className={`chip ct-s-${s.state}`}>{STATE_LABEL[s.state]}</span>
              <span className="in-src-meta">
                {s.matter_title}
                {s.expiry_date && ` · ends ${day(s.expiry_date)}`}
                {s.notice_deadline && ` · notice by ${day(s.notice_deadline)}`}
              </span>
              {s.quotes.map((q, k) => (
                <blockquote key={k} className="in-quote">
                  {q.text}
                  {q.page !== null && <span className="muted"> · p. {q.page}</span>}
                </blockquote>
              ))}
            </li>
          ))}
        </ol>
      )}
      {out.total > 0 && (
        <p className="in-note">
          Read {out.considered} of {out.total} contracts
          {out.documents_read ? `, and passages of ${out.documents_read} ${out.documents_read === 1 ? "document" : "documents"}` : ""}.
        </p>
      )}
    </div>
  );
}
