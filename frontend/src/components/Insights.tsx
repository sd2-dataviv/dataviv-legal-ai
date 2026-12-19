// Live contract dashboard, team efficiency, the admin's firm overview, and asking the register (Step 10).
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { errorText } from "../api";
import { contractsApi, day, STATE_LABEL, type AskAnswer, type ContractState, type Insights } from "../contracts-api";
import { useInterval, useLoad } from "../hooks";
import { Empty, ErrorNote } from "./ui";
import { roleName } from "./UserMenu";
import "./insights.css";

const REFRESH_MS = 30000;
const STATES: ContractState[] = ["expired", "check_renewal", "expiring", "active", "no_end_date", "terminated"];
const SERIES = ["var(--series-1)", "var(--series-2)"];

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

/** Dashboard over one matter, every matter the person can open, or (firm) the whole firm for an admin. */
export function Overview(props: { matterId: string | null; firm?: boolean; rev?: number }) {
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
      {d && <Dashboard d={d} />}
    </section>
  );
}

function Dashboard({ d }: { d: Insights }) {
  const ending = d.by_state.expiring + d.by_state.check_renewal;
  return (
    <>
      <div className="in-tiles">
        <Stat
          n={d.contracts}
          name={d.scope === "firm" ? "contracts in the firm" : "contracts"}
          sub={d.scope === "firm" ? `The firm has ${d.matters} ${d.matters === 1 ? "matter" : "matters"}` : undefined}
        />
        <Stat n={ending} name="ending soon or to check for renewal" tone={ending ? "amber" : ""} />
        <Stat n={d.overdue} name="deadlines overdue" tone={d.overdue ? "red" : ""} sub={d.overdue_unassigned ? `${d.overdue_unassigned} with nobody assigned` : undefined} />
        <Stat n={d.next_7} name="due in the next 7 days" />
        <Stat n={d.closed} name={`closed in ${period(d.days)}`} sub={d.closed ? `${pct(d.on_time_rate)} on time` : undefined} />
        <Stat n={d.approvals_decided} name="approvals decided" sub={d.decision_hours !== null ? `${hours(d.decision_hours)} on average` : undefined} />
      </div>

      <div className="in-grid">
        <Panel title="Contracts by state">
          {d.contracts ? (
            <Bars
              rows={STATES.map((s) => ({ label: STATE_LABEL[s], value: d.by_state[s] }))}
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
          />
        </Panel>
        <Panel title={`Deadlines closed per week`}>
          <Columns
            labels={d.weeks.map((w) => day(w.start).replace(/ \d{4}$/, ""))}
            series={[
              { name: "On time", values: d.weeks.map((w) => w.on_time) },
              { name: "Late", values: d.weeks.map((w) => w.closed - w.on_time) },
            ]}
            mode="stack"
            extra={(i) => `${d.weeks[i].added} added`}
          />
        </Panel>
      </div>

      <Panel title="Team">
        <Team d={d} />
      </Panel>
    </>
  );
}

function period(days: number): string {
  return days === 365 ? "12 months" : `${days} days`;
}

function month(iso: string): string {
  const [y, m] = iso.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-GB", { month: "short" });
}

function Stat(props: { n: number; name: string; tone?: string; sub?: string }) {
  return (
    <div className={`in-stat ${props.tone ? `in-${props.tone}` : ""}`}>
      <strong>{props.n}</strong>
      <span>{props.name}</span>
      {props.sub && <small>{props.sub}</small>}
    </div>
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
function Bars(props: { rows: { label: string; value: number }[]; unit: string }) {
  const max = Math.max(1, ...props.rows.map((r) => r.value));
  return (
    <table className="in-bars">
      <tbody>
        {props.rows.map((r) => (
          <tr key={r.label} title={`${r.label}: ${r.value} ${props.unit}`}>
            <th scope="row">{r.label}</th>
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
      {/* Nine columns: in a narrow window the table scrolls on its own, not the whole dashboard */}
      <div className="in-team-wrap">
      <table className="table in-team">
        <thead>
          <tr>
            <th>Person</th>
            <th title="Open deadlines assigned to them">Open</th>
            <th title="Of those, past their date">Overdue</th>
            <th title={`Deadlines they marked done in ${period(d.days)}`}>Closed</th>
            <th title="Of those closed, done on or before the date">On time</th>
            <th title="Contracts and dates they checked against the document">Checked</th>
            <th title="Draft and workflow approvals they decided">Approvals</th>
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

/** Ask the contract register a question. Cited contracts open in the register. */
export type Asked = { question: string; out: AskAnswer | null };

export function AskContracts(props: {
  matterId: string | null;
  onOpen: (contractId: string) => void;
  /** Kept by the parent, so the answer is still there after opening a cited contract and coming back. */
  asked: Asked;
  onAsked: (a: Asked) => void;
}) {
  const [question, setQuestion] = useState(props.asked.question);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // Answers can take a minute or more on a busy model: show that it is still working, and for how long
  const [secs, setSecs] = useState(0);
  useInterval(() => setSecs((s) => s + 1), 1000, busy);
  const out = props.asked.out;
  const setOut = (o: AskAnswer) => props.onAsked({ question: question.trim(), out: o });

  async function ask(e: FormEvent) {
    e.preventDefault();
    if (question.trim().length < 3) return;
    setSecs(0);
    setBusy(true);
    setErr(null);
    try {
      setOut(await contractsApi.ask(question.trim(), props.matterId));
    } catch (x) {
      setErr(errorText(x));
    } finally {
      setBusy(false);
    }
  }

  const byRef = new Map((out?.sources ?? []).map((s) => [s.ref, s]));
  return (
    <section className="in-ask">
      <form onSubmit={ask} className="in-ask-form">
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about your contracts, e.g. Which leases end before June? Who must we give notice to this month?"
          aria-label="Question about your contracts"
          maxLength={1000}
        />
        <button className="btn btn-primary" disabled={busy || question.trim().length < 3}>
          {busy ? "Asking…" : "Ask"}
        </button>
      </form>
      <p className="in-note">
        The AI reads the contract list (terms, dates and states), not the documents. Open a contract to see where each term
        came from.
      </p>
      {busy && (
        <p className="in-note" role="status">
          Reading the register… {secs} s. Answers can take a minute or two.
        </p>
      )}
      {err && <ErrorNote>{err}</ErrorNote>}
      {out && (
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
                      <button key={r} className="cite" title={s.title} onClick={() => props.onOpen(s.contract_id)}>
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
              Check {out.odd_dates.map(day).join(", ")}: no contract cited in the answer has this date, so the AI may have
              worked it out itself.
            </p>
          )}
          {out.note && <p className="in-note">{out.note}</p>}
          {out.sources.length > 0 && (
            <ol className="in-sources">
              {out.sources.map((s) => (
                <li key={s.ref} value={Number(s.ref.slice(1))}>
                  <button className="link" onClick={() => props.onOpen(s.contract_id)}>
                    {s.title}
                  </button>{" "}
                  <span className={`chip ct-s-${s.state}`}>{STATE_LABEL[s.state]}</span>
                  <span className="in-src-meta">
                    {s.matter_title}
                    {s.expiry_date && ` · ends ${day(s.expiry_date)}`}
                    {s.notice_deadline && ` · notice by ${day(s.notice_deadline)}`}
                  </span>
                </li>
              ))}
            </ol>
          )}
          <p className="in-note">
            Read {out.considered} of {out.total} contracts{out.model ? ` · ${out.model}` : ""}
          </p>
        </div>
      )}
    </section>
  );
}
