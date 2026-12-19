import { useState, type FormEvent } from "react";
import { errorText, when, type Identity } from "../api";
import {
  actionAreas,
  actionText,
  adminApi,
  detailText,
  FIRM_ROLES,
  type AdminMatter,
  type AdminUser,
  type AuditFilters,
  type Deployment,
  type FirmRole,
} from "../admin-api";
import { useLoad } from "../hooks";
import { Empty, ErrorNote } from "./ui";
import { roleName } from "./UserMenu";
import "./admin.css";

type Section = "people" | "matters" | "audit" | "setup";
const SECTIONS: { id: Section; name: string }[] = [
  { id: "people", name: "People" },
  { id: "matters", name: "Matters and walls" },
  { id: "audit", name: "Audit log" },
  { id: "setup", name: "How this server is set up" },
];

/** Firm administration, for firm admins only (the server refuses everyone else). */
export function AdminPanel({ who }: { who: Identity }) {
  const [section, setSection] = useState<Section>("people");
  const deployment = useLoad(() => adminApi.deployment(), []);
  const users = useLoad(() => adminApi.users(), []);

  return (
    <div className="admin">
      <div className="seg admin-sections" role="tablist" aria-label="Admin sections">
        {SECTIONS.map((s) => (
          <button key={s.id} role="tab" aria-selected={section === s.id} className={section === s.id ? "is-on" : ""} onClick={() => setSection(s.id)}>
            {s.name}
          </button>
        ))}
      </div>
      {deployment.data?.ai.leaves_office && section !== "setup" && (
        <p className="note note-warn admin-ai-note">
          AI answers run on {deployment.data.ai.where}: passages from matter documents leave the office.{" "}
          <button className="link" onClick={() => setSection("setup")}>
            Details
          </button>
        </p>
      )}
      {section === "people" && <People who={who} users={users} deployment={deployment.data} />}
      {section === "matters" && <Matters people={users.data ?? []} />}
      {section === "audit" && <AuditLog people={users.data ?? []} />}
      {section === "setup" && <Setup deployment={deployment.data} error={deployment.error} />}
    </div>
  );
}

// ---------------------------------------------------------------- people

function People(props: {
  who: Identity;
  users: { data: AdminUser[] | null; error: string | null; reload: () => void };
  deployment: Deployment | null;
}) {
  const { who, users, deployment } = props;
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function change(u: AdminUser, body: { role?: FirmRole; is_active?: boolean }, done: string) {
    setMsg(null);
    setBusy(u.id);
    try {
      await adminApi.updateUser(u.id, body);
      setMsg({ ok: true, text: done });
      users.reload();
    } catch (e) {
      setMsg({ ok: false, text: errorText(e) });
    } finally {
      setBusy(null);
    }
  }

  return (
    <section>
      <p className="muted admin-intro">
        {deployment?.sign_in === "platform" ? (
          <>
            People get an account the first time they sign in through the platform
            {deployment.new_user_role ? <>, as {roleName(deployment.new_user_role)}</> : <>, only if an account already exists</>}. A role you
            change here applies at once. Roles marked <em>set by the server</em> come from the server settings and are put back at every
            sign-in: change them there.
          </>
        ) : (
          <>A role you change here applies at once. Switched-off people cannot sign in or open any matter until you switch them on again.</>
        )}
      </p>
      {users.error && <ErrorNote>{users.error}</ErrorNote>}
      {msg && <p className={`note ${msg.ok ? "note-ok" : "note-error"}`} role="status">{msg.text}</p>}
      {users.data && (
        <table className="table admin-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Firm role</th>
              <th>Matters</th>
              <th>Last active</th>
              <th>Account</th>
            </tr>
          </thead>
          <tbody>
            {users.data.map((u) => {
              const self = u.id === who.user_id;
              return (
                <tr key={u.id} className={`is-static ${u.is_active ? "" : "admin-off"}`}>
                  <td className="cell-title">
                    {u.name}
                    {self && <span className="tag tag-you">you</span>}
                    <small className="muted">{u.email}</small>
                  </td>
                  <td>
                    {u.role_fixed ? (
                      <span title="Set in the server settings (DATAVIV_PLATFORM_ROLES)">
                        {roleName(u.role)} <span className="tag">set by the server</span>
                      </span>
                    ) : (
                      <select
                        aria-label={`Firm role of ${u.name}`}
                        value={u.role}
                        disabled={self || busy === u.id}
                        title={self ? "Ask another admin to change your own role" : undefined}
                        onChange={(e) => {
                          const role = e.target.value as FirmRole;
                          void change(u, { role }, `${u.name} is now ${roleName(role)}.`);
                        }}
                      >
                        {FIRM_ROLES.map((r) => (
                          <option key={r} value={r}>
                            {roleName(r)}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                  <td className="nowrap">
                    {u.matters}
                    {u.leads > 0 && <small className="muted">lead or partner on {u.leads}</small>}
                  </td>
                  <td className="nowrap">{u.last_active_at ? when(u.last_active_at) : <span className="muted">Never</span>}</td>
                  <td className="nowrap">
                    {u.is_active ? <span className="chip chip-indexed">Active</span> : <span className="chip chip-failed">Switched off</span>}{" "}
                    {!self && (
                      <button
                        className={`btn btn-small ${u.is_active ? "btn-danger-text" : ""}`}
                        disabled={busy === u.id}
                        onClick={() => {
                          if (u.is_active && !window.confirm(`Switch off ${u.name}'s account? They will not be able to sign in or open any matter.`)) return;
                          void change(u, { is_active: !u.is_active }, u.is_active ? `${u.name} is switched off.` : `${u.name} is switched on again.`);
                        }}
                      >
                        {u.is_active ? "Switch off" : "Switch on"}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- matters and walls

function Matters({ people }: { people: AdminUser[] }) {
  const matters = useLoad(() => adminApi.matters(), []);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function act(fn: () => Promise<unknown>, done: string) {
    setMsg(null);
    try {
      await fn();
      setMsg({ ok: true, text: done });
      matters.reload();
    } catch (e) {
      setMsg({ ok: false, text: errorText(e) });
    }
  }

  return (
    <section>
      <p className="muted admin-intro">
        Every matter in the firm, with its leads and ethical walls. You see no documents or drafts here; to work on a matter you must be
        added to it.
      </p>
      {matters.error && <ErrorNote>{matters.error}</ErrorNote>}
      {msg && <p className={`note ${msg.ok ? "note-ok" : "note-error"}`} role="status">{msg.text}</p>}
      {matters.data && matters.data.length === 0 && <Empty title="No matters yet" />}
      {matters.data && matters.data.length > 0 && (
        <>
          <table className="table admin-table">
            <thead>
              <tr>
                <th>Matter</th>
                <th>Leads</th>
                <th>Members</th>
                <th>Status</th>
                <th>Ethical walls</th>
              </tr>
            </thead>
            <tbody>
              {matters.data.map((m) => (
                <MatterRow key={m.id} m={m} act={act} />
              ))}
            </tbody>
          </table>
          <RaiseWall matters={matters.data} people={people.filter((p) => p.is_active)} act={act} />
        </>
      )}
    </section>
  );
}

function MatterRow({ m, act }: { m: AdminMatter; act: (fn: () => Promise<unknown>, done: string) => Promise<void> }) {
  const closed = m.status === "closed";
  return (
    <tr className="is-static">
      <td className="cell-title">
        {m.title}
        <small className="muted">{m.client_name}</small>
      </td>
      <td>{m.leads.length ? m.leads.join(", ") : <span className="note-inline-warn">No lead</span>}</td>
      <td className="num">{m.members}</td>
      <td className="nowrap">
        {closed ? <span className="chip">Closed{m.closed_at ? ` ${when(m.closed_at)}` : ""}</span> : <span className="chip chip-indexed">Open</span>}{" "}
        <button
          className="btn btn-small"
          onClick={() => {
            if (!closed && !window.confirm(`Close "${m.title}"? People can still read it, but nothing new can be added until it is reopened.`)) return;
            void act(() => (closed ? adminApi.reopenMatter(m.id) : adminApi.closeMatter(m.id)), closed ? `"${m.title}" is open again.` : `"${m.title}" is closed.`);
          }}
        >
          {closed ? "Reopen" : "Close"}
        </button>
      </td>
      <td>
        {m.walls.length === 0 && <span className="muted">None</span>}
        <ul className="walls">
          {m.walls.map((w) => (
            <li key={w.user_id} className="wall">
              <strong>{w.name}</strong> since {when(w.created_at)} <small className="muted">by {w.created_by}</small>
              <p className="muted">{w.reason}</p>
              <button
                className="btn btn-small"
                onClick={() => {
                  const reason = window.prompt(`Why is the wall for ${w.name} being lifted? (at least 5 characters)`);
                  if (reason === null) return;
                  void act(() => adminApi.liftWall(m.id, w.user_id, reason), `Wall lifted. ${w.name} can be added to "${m.title}" again.`);
                }}
              >
                Lift wall
              </button>
            </li>
          ))}
        </ul>
      </td>
    </tr>
  );
}

function RaiseWall(props: {
  matters: AdminMatter[];
  people: AdminUser[];
  act: (fn: () => Promise<unknown>, done: string) => Promise<void>;
}) {
  const [matterId, setMatterId] = useState("");
  const [userId, setUserId] = useState("");
  const [reason, setReason] = useState("");
  const walled = new Set(props.matters.find((m) => m.id === matterId)?.walls.map((w) => w.user_id));

  async function submit(e: FormEvent) {
    e.preventDefault();
    await props.act(() => adminApi.raiseWall(matterId, userId, reason), "Wall raised. That person can no longer open the matter.");
    setUserId("");
    setReason("");
  }

  return (
    <form className="form card admin-wall-form" onSubmit={submit}>
      <strong>Screen someone off a matter</strong>
      <div className="admin-wall-fields">
        <label className="field">
          <span>Matter</span>
          <select value={matterId} onChange={(e) => setMatterId(e.target.value)} required>
            <option value="">Choose a matter</option>
            {props.matters.map((m) => (
              <option key={m.id} value={m.id}>
                {m.title}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Person</span>
          <select value={userId} onChange={(e) => setUserId(e.target.value)} required>
            <option value="">Choose someone</option>
            {props.people
              .filter((p) => !walled.has(p.id))
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} · {roleName(p.role)}
                </option>
              ))}
          </select>
        </label>
        <label className="field field-grow">
          <span>Reason</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} minLength={5} required placeholder="Acted for the opposite party in 2023" />
        </label>
        <button className="btn btn-danger">Raise wall</button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- audit log

function AuditLog({ people }: { people: AdminUser[] }) {
  const [draft, setDraft] = useState<AuditFilters>({});
  const [filters, setFilters] = useState<AuditFilters>({});
  const [cursors, setCursors] = useState<(number | null)[]>([null]); // before_id of each page seen
  const page = cursors[cursors.length - 1];
  const log = useLoad(() => adminApi.audit(filters, page), [filters, page]);
  const facets = useLoad(() => adminApi.auditFacets(), []);
  const [check, setCheck] = useState<{ ok: boolean; text: string } | null>(null);
  const areas = actionAreas(facets.data?.actions ?? []);

  function apply(e?: FormEvent) {
    e?.preventDefault();
    setFilters({ ...draft });
    setCursors([null]);
  }

  async function verify() {
    setCheck(null);
    try {
      const r = await adminApi.verifyAudit();
      setCheck(
        r.intact
          ? { ok: true, text: `All ${r.checked} events check out: nothing has been changed, removed or moved.` }
          : { ok: false, text: `The trail does not check out from event ${r.first_bad_id}. Someone may have changed the records directly in the database.` },
      );
    } catch (e) {
      setCheck({ ok: false, text: errorText(e) });
    }
  }

  return (
    <section>
      <form className="admin-filters card" onSubmit={apply}>
        <label className="field">
          <span>Person</span>
          <select value={draft.actor_id ?? ""} onChange={(e) => setDraft({ ...draft, actor_id: e.target.value || undefined })}>
            <option value="">Anyone</option>
            {people.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Action</span>
          <select value={draft.action ?? ""} onChange={(e) => setDraft({ ...draft, action: e.target.value || undefined })}>
            <option value="">Any action</option>
            {areas.map((a) => (
              <optgroup key={a} label={actionText(a)}>
                <option value={`${a}.`}>Everything about {a.replace(/_/g, " ")}</option>
                {(facets.data?.actions ?? [])
                  .filter((x) => x.startsWith(`${a}.`))
                  .map((x) => (
                    <option key={x} value={x}>
                      {actionText(x)}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Object</span>
          <select value={draft.object_type ?? ""} onChange={(e) => setDraft({ ...draft, object_type: e.target.value || undefined })}>
            <option value="">Any</option>
            {(facets.data?.object_types ?? []).map((t) => (
              <option key={t} value={t}>
                {t.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Object id</span>
          <input value={draft.object_id ?? ""} onChange={(e) => setDraft({ ...draft, object_id: e.target.value.trim() || undefined })} placeholder="Any" />
        </label>
        <label className="field">
          <span>From</span>
          <input type="date" value={draft.since ?? ""} onChange={(e) => setDraft({ ...draft, since: e.target.value || undefined })} />
        </label>
        <label className="field">
          <span>To</span>
          <input type="date" value={draft.until ?? ""} onChange={(e) => setDraft({ ...draft, until: e.target.value || undefined })} />
        </label>
        <div className="admin-filter-actions">
          <button className="btn btn-primary">Show</button>
          <button
            type="button"
            className="btn btn-quiet"
            onClick={() => {
              setDraft({});
              setFilters({});
              setCursors([null]);
            }}
          >
            Clear
          </button>
        </div>
      </form>

      <div className="toolbar">
        <button className="btn" onClick={() => void verify()}>
          Check the trail
        </button>
        <button className="btn" onClick={() => void adminApi.exportAudit(filters).catch((e) => setCheck({ ok: false, text: errorText(e) }))}>
          Download as CSV
        </button>
        <span className="toolbar-gap" />
        <button className="btn btn-small" disabled={cursors.length < 2} onClick={() => setCursors(cursors.slice(0, -1))}>
          Newer
        </button>
        <span className="muted small">Page {cursors.length}</span>
        <button
          className="btn btn-small"
          disabled={!log.data?.next_before_id}
          onClick={() => log.data?.next_before_id && setCursors([...cursors, log.data.next_before_id])}
        >
          Older
        </button>
      </div>
      {check && <p className={`note ${check.ok ? "note-ok" : "note-error"}`} role="status">{check.text}</p>}
      {log.error && <ErrorNote>{log.error}</ErrorNote>}
      {log.data && log.data.events.length === 0 && <Empty title="Nothing matches these filters" />}
      {log.data && log.data.events.length > 0 && (
        <table className="table admin-table admin-audit">
          <thead>
            <tr>
              <th>When</th>
              <th>Who</th>
              <th>What</th>
              <th>Matter</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            {log.data.events.map((e) => (
              <tr key={e.id} className="is-static">
                <td className="nowrap">{when(e.created_at)}</td>
                <td>{e.actor_name ?? <span className="muted">System</span>}</td>
                <td>
                  {actionText(e.action)}
                  <small className="muted mono">{e.action}</small>
                </td>
                <td>{e.matter_title ?? <span className="muted">-</span>}</td>
                <td className="admin-detail" title={JSON.stringify(e.detail)}>
                  {detailText(e.detail)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- setup

function Setup({ deployment: d, error }: { deployment: Deployment | null; error: string | null }) {
  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (!d) return <p className="muted">Loading…</p>;
  return (
    <section className="admin-setup">
      <div className={`banner ${d.ai.leaves_office ? "banner-warn" : "banner-ok"}`}>
        <strong>AI answers: {d.ai.where}</strong>
        <p>
          {d.ai.model && <>Model {d.ai.model}. </>}
          {d.ai.leaves_office
            ? "Passages from matter documents are sent outside the office to get an answer."
            : "Document text stays inside the office network."}
        </p>
        {d.ai.note && <p className="muted">{d.ai.note}</p>}
        {d.ai.leaves_office && (
          <p className="muted">
            To keep document text in the office, the server can use Ollama on the office server instead (DATAVIV_LLM_BACKEND=ollama). Ask
            whoever runs the server; the steps are in its docker-compose file.
          </p>
        )}
      </div>
      <dl className="admin-facts">
        <dt>Search by meaning</dt>
        <dd>
          {d.search.where}
          {d.search.leaves_office && " (passages are sent there to be indexed)"}
        </dd>
        <dt>Sign-in</dt>
        <dd>
          {d.sign_in === "platform"
            ? `Through the platform. New people get ${d.new_user_role ? roleName(d.new_user_role) : "no account (only existing accounts get in)"}.`
            : d.sign_in === "development"
              ? "Development identities (not for real use)"
              : "The firm's single sign-on"}
        </dd>
        <dt>Roles set by the server</dt>
        <dd>{d.fixed_roles.length ? d.fixed_roles.map((f) => `${f.email}: ${roleName(f.role)}`).join("; ") : "None"}</dd>
        <dt>E-signature</dt>
        <dd>
          {d.esign === "docusign" ? "DocuSign" : d.esign === "test" ? "Test mode: nothing is really signed" : "Not set up"}
          {d.simulated_signing && " (signing can be simulated: this is a test server)"}
        </dd>
        <dt>Reminder e-mails</dt>
        <dd>{d.reminder_emails ? "Sent each morning" : d.mail_server_set ? "Off: the mail server needs a sender address, or e-mails are switched off" : "Off: no mail server is set"}</dd>
        <dt>Mode</dt>
        <dd>{d.env === "prod" ? "Production" : d.env === "staging" ? "Staging" : "Development or test"}</dd>
      </dl>
    </section>
  );
}
