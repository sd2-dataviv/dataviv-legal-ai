import { useState, type FormEvent } from "react";
import { api, errorText, label, when, type Identity, type Matter, type MatterRole } from "../api";
import { adminApi, allowedMatterRoles, canManageMatter } from "../admin-api";
import { useLoad } from "../hooks";
import { Empty, ErrorNote } from "./ui";
import { roleName } from "./UserMenu";
import "./admin.css";

type Msg = { ok: boolean; text: string } | null;
type ClosableMatter = Matter & { closed_at?: string | null };

export function PeopleTab({ matterId, who, onMatterChanged }: { matterId: string; who: Identity; onMatterChanged?: () => void }) {
  const matter = useLoad<ClosableMatter>(() => api.matter(matterId), [matterId]);
  const people = useLoad(() => api.people(matterId), [matterId]);
  const users = useLoad(() => api.users(), []);
  const [msg, setMsg] = useState<Msg>(null);
  const manage = canManageMatter(matter.data?.my_role);
  const isAdmin = who.role === "admin";
  const closed = matter.data?.status === "closed";
  const memberIds = new Set(people.data?.members.map((m) => m.user_id));
  const walledIds = new Set(people.data?.walls.map((w) => w.user_id));
  // clients are never matter members: they would see internal drafts and notes
  const candidates = (users.data ?? []).filter((u) => !memberIds.has(u.id) && u.role !== "client");
  const leads = (people.data?.members ?? []).filter((m) => m.matter_role === "lead").length;

  async function act(fn: () => Promise<unknown>, done: string) {
    setMsg(null);
    try {
      await fn();
      setMsg({ ok: true, text: done });
      people.reload();
      matter.reload();
      // the header and the matters list show the title and "Closed" too
      onMatterChanged?.();
    } catch (e) {
      setMsg({ ok: false, text: errorText(e) });
    }
  }

  return (
    <section className="people">
      {people.error && <ErrorNote>{people.error}</ErrorNote>}
      {closed && (
        <p className="note note-warn">
          This matter is closed{matter.data?.closed_at ? ` since ${when(matter.data.closed_at)}` : ""}. Everyone on it can still read it,
          but nothing new can be added or changed until {manage ? "you reopen it" : "the lead reopens it"}.
        </p>
      )}
      {matter.data && (manage || isAdmin) && <MatterDetails matter={matter.data} onDone={act} />}

      <h3>Members</h3>
      {msg && <p className={`note ${msg.ok ? "note-ok" : "note-error"}`} role="status">{msg.text}</p>}
      {people.data && (
        <table className="table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Firm role</th>
              <th>Matter role</th>
              {manage && <th aria-label="Actions" />}
            </tr>
          </thead>
          <tbody>
            {people.data.members.map((m) => {
              const onlyLead = m.matter_role === "lead" && leads <= 1;
              const roles = allowedMatterRoles(m.firm_role);
              return (
                <tr key={m.user_id} className="is-static">
                  <td className="cell-title">
                    {m.name}
                    {m.user_id === who.user_id && <span className="tag tag-you">you</span>}
                    <small className="muted">{m.email}</small>
                  </td>
                  <td>{roleName(m.firm_role)}</td>
                  <td>
                    {manage ? (
                      <select
                        aria-label={`Matter role of ${m.name}`}
                        value={m.matter_role}
                        disabled={onlyLead}
                        title={onlyLead ? "A matter needs a lead. Make someone else lead first." : undefined}
                        onChange={(e) => {
                          const role = e.target.value as MatterRole;
                          void act(() => adminApi.changeMember(matterId, m.user_id, role), `${m.name} is now ${label(role).toLowerCase()} on this matter.`);
                        }}
                      >
                        {(roles.includes(m.matter_role) ? roles : [m.matter_role, ...roles]).map((r) => (
                          <option key={r} value={r}>
                            {label(r)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      label(m.matter_role)
                    )}
                  </td>
                  {manage && (
                    <td className="nowrap">
                      {!onlyLead && (
                        <button
                          className="btn btn-small btn-danger-text"
                          onClick={() => {
                            const self = m.user_id === who.user_id;
                            if (!window.confirm(self ? "Leave this matter? You will no longer be able to open it." : `Take ${m.name} off this matter?`)) return;
                            void act(() => adminApi.removeMember(matterId, m.user_id), `${m.name} is no longer on this matter.`);
                          }}
                        >
                          Remove
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {manage && (
        <AddMember
          matterId={matterId}
          candidates={candidates.map((u) => ({ ...u, walled: walledIds.has(u.id) }))}
          onDone={people.reload}
        />
      )}

      <h3>Ethical walls</h3>
      {people.data && people.data.walls.length === 0 && (
        <Empty title="No walls on this matter">A firm admin can screen a person off the matter, here or on the Admin screen.</Empty>
      )}
      {people.data && people.data.walls.length > 0 && (
        <ul className="walls">
          {people.data.walls.map((w) => (
            <li key={w.user_id} className="wall">
              <strong>{w.name}</strong> is screened off since {when(w.created_at)}
              <p className="muted">{w.reason}</p>
              {isAdmin && (
                <button
                  className="btn btn-small"
                  onClick={() => {
                    const reason = window.prompt(`Why is the wall for ${w.name} being lifted? (at least 5 characters)`);
                    if (reason === null) return;
                    void act(() => adminApi.liftWall(matterId, w.user_id, reason), `Wall lifted. ${w.name} can be added to this matter again.`);
                  }}
                >
                  Lift wall
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {isAdmin && <RaiseWall matterId={matterId} people={users.data ?? []} walled={walledIds} onDone={people.reload} />}
    </section>
  );
}

function MatterDetails({ matter, onDone }: { matter: ClosableMatter; onDone: (fn: () => Promise<unknown>, done: string) => Promise<void> }) {
  const closed = matter.status === "closed";
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({
    title: matter.title,
    client_name: matter.client_name,
    forum: matter.forum ?? "",
    cnr: matter.cnr ?? "",
    practice_area: matter.practice_area ?? "",
  });

  async function save(e: FormEvent) {
    e.preventDefault();
    await onDone(
      () =>
        adminApi.updateMatter(matter.id, {
          title: form.title.trim(),
          client_name: form.client_name.trim(),
          forum: form.forum.trim() || null,
          cnr: form.cnr.trim().toUpperCase() || null,
          practice_area: form.practice_area.trim() || null,
        }),
      "Matter details saved.",
    );
    setEditing(false);
  }

  return (
    <div className="card matter-details">
      <div className="toolbar">
        <strong>Matter details</strong>
        <span className="toolbar-gap" />
        {!closed && !editing && (
          <button className="btn btn-small" onClick={() => setEditing(true)}>
            Edit details
          </button>
        )}
        <button
          className="btn btn-small"
          onClick={() => {
            if (closed) {
              void onDone(() => adminApi.reopenMatter(matter.id), "The matter is open again.");
              return;
            }
            const note = window.prompt("Close this matter? People can still read it, but nothing new can be added until it is reopened. Add a note if you like (for example, why it is closed).", "");
            if (note === null) return;
            void onDone(() => adminApi.closeMatter(matter.id, note.trim()), "The matter is closed.");
          }}
        >
          {closed ? "Reopen matter" : "Close matter"}
        </button>
      </div>
      {editing && (
        <form className="form" onSubmit={save}>
          {(
            [
              ["title", "Title"],
              ["client_name", "Client"],
              ["forum", "Court or forum"],
              ["cnr", "CNR (case number)"],
              ["practice_area", "Practice area"],
            ] as const
          ).map(([key, name]) => (
            <label key={key} className="field">
              <span>{name}</span>
              <input
                value={form[key]}
                onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                required={key === "title" || key === "client_name"}
                minLength={key === "title" ? 3 : undefined}
                placeholder={key === "cnr" ? "DLHC010230802020" : undefined}
              />
            </label>
          ))}
          <div className="toolbar">
            <button className="btn btn-primary">Save</button>
            <button type="button" className="btn btn-quiet" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function AddMember(props: {
  matterId: string;
  candidates: { id: string; name: string; role: string; walled: boolean }[];
  onDone: () => void;
}) {
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<MatterRole>("member");
  const [msg, setMsg] = useState<Msg>(null);
  const chosen = props.candidates.find((u) => u.id === userId);
  const roles = chosen ? allowedMatterRoles(chosen.role) : (["lead", "partner", "member", "viewer"] as MatterRole[]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api.addMember(props.matterId, userId, role);
      setMsg({ ok: true, text: "Member added." });
      setUserId("");
      props.onDone();
    } catch (e2) {
      setMsg({ ok: false, text: errorText(e2) });
    }
  }

  return (
    <form className="form form-row card" onSubmit={submit}>
      <label className="field">
        <span>Add a member</span>
        <select
          value={userId}
          onChange={(e) => {
            setUserId(e.target.value);
            const next = props.candidates.find((u) => u.id === e.target.value);
            if (next && !allowedMatterRoles(next.role).includes(role)) setRole("member");
          }}
          required
        >
          <option value="">Choose someone in your firm</option>
          {props.candidates.map((u) => (
            <option key={u.id} value={u.id}>
              {u.name} · {roleName(u.role)}
              {u.walled ? " (walled)" : ""}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Matter role</span>
        <select value={role} onChange={(e) => setRole(e.target.value as MatterRole)}>
          {roles.map((r) => (
            <option key={r} value={r}>
              {label(r)}
            </option>
          ))}
        </select>
      </label>
      <button className="btn btn-primary">Add member</button>
      {chosen && roles.length < 4 && <p className="muted form-msg">Juniors and paralegals do not approve work, so they cannot be lead or partner.</p>}
      {msg && <p className={`note ${msg.ok ? "note-ok" : "note-error"} form-msg`}>{msg.text}</p>}
    </form>
  );
}

function RaiseWall(props: {
  matterId: string;
  people: { id: string; name: string; role: string }[];
  walled: Set<string>;
  onDone: () => void;
}) {
  const [userId, setUserId] = useState("");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState<Msg>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api.raiseWall(props.matterId, userId, reason);
      setMsg({ ok: true, text: "Wall raised. That person can no longer open this matter." });
      setUserId("");
      setReason("");
      props.onDone();
    } catch (e2) {
      setMsg({ ok: false, text: errorText(e2) });
    }
  }

  return (
    <form className="form form-row card" onSubmit={submit}>
      <label className="field">
        <span>Screen off</span>
        <select value={userId} onChange={(e) => setUserId(e.target.value)} required>
          <option value="">Choose someone</option>
          {props.people
            .filter((u) => !props.walled.has(u.id))
            .map((u) => (
              <option key={u.id} value={u.id}>
                {u.name} · {roleName(u.role)}
              </option>
            ))}
        </select>
      </label>
      <label className="field field-grow">
        <span>Reason</span>
        <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Acted for the opposite party in 2023" />
      </label>
      <button className="btn btn-danger">Raise wall</button>
      {msg && <p className={`note ${msg.ok ? "note-ok" : "note-error"} form-msg`}>{msg.text}</p>}
    </form>
  );
}
