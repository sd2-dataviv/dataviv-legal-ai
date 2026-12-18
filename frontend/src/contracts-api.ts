// Contract register and deadlines (Step 7): typed client. Uses the shared request helper, so every call
// shows in the request log with the current identity's token.

import { saveFrom, send, type Person } from "./api";

export type ContractState = "active" | "expiring" | "expired" | "check_renewal" | "terminated" | "no_end_date";
export const STATE_LABEL: Record<ContractState, string> = {
  active: "Active",
  expiring: "Ending soon",
  expired: "Expired",
  check_renewal: "Renewed? Check",
  terminated: "Terminated",
  no_end_date: "No end date",
};
export type Renewal = "auto" | "option" | "none";
export type DeadlineKind =
  | "expiry"
  | "renewal_notice"
  | "payment"
  | "obligation"
  | "hearing"
  | "filing"
  | "reply"
  | "limitation"
  | "other";
export type DeadlineStatus = "open" | "done" | "dismissed";

export type Evidence = {
  quote: string | null;
  chunk_id: string | null;
  page_from: number | null;
  page_to: number | null;
  verified: boolean | null;
  flag: string | null;
  edited: boolean;
  conflict: string | null;
};

export type ContractFields = {
  title: string;
  parties: string | null;
  value: string | null;
  effective_date: string | null;
  expiry_date: string | null;
  term: string | null;
  renewal: Renewal | null;
  notice_count: number | null;
  notice_unit: "days" | "months" | null;
  terminated_on: string | null;
  notes: string | null;
};

export type Contract = ContractFields & {
  id: string;
  matter_id: string;
  matter_title: string;
  document_id: string | null;
  document_title: string | null;
  notice_deadline: string | null;
  state: ContractState;
  days_left: number | null;
  evidence: Record<string, Evidence>;
  confirmed_by: Person | null;
  confirmed_at: string | null;
  updated_at: string;
  can_edit: boolean;
  /** edit/read: on the matter; firm_admin: an administrator off the matter; shared: shared with you alone */
  access: "edit" | "read" | "firm_admin" | "shared";
};

export type Deadline = {
  id: string;
  matter_id: string;
  matter_title: string;
  contract_id: string | null;
  contract_title: string | null;
  document_id: string | null;
  document_title: string | null;
  kind: DeadlineKind;
  title: string;
  due_date: string;
  days_left: number;
  urgency: "overdue" | "soon" | "later" | "closed";
  remind_days: number;
  notes: string | null;
  source: "person" | "document" | "contract";
  status: DeadlineStatus;
  assigned_to: Person | null;
  quote: string | null;
  chunk_id: string | null;
  page_from: number | null;
  page_to: number | null;
  verified: boolean | null;
  flag: string | null;
  confirmed_by: Person | null;
  closed_by: Person | null;
  closed_at: string | null;
  can_edit: boolean;
};

export type ContractShare = {
  user: Person;
  email: string;
  note: string | null;
  shared_by: Person;
  created_at: string;
};

export type ContractDetail = Contract & { deadlines: Deadline[]; shares: ContractShare[] };

export type ViewPage = "deadlines" | "contracts";
export type SavedView = {
  id: string;
  name: string;
  page: ViewPage;
  filters: Record<string, string | number | boolean | null>;
  shared: boolean;
  owner: Person;
  mine: boolean;
  updated_at: string;
};

export type DeadlineInput = {
  title: string;
  kind: DeadlineKind;
  due_date: string;
  remind_days: number | null;
  notes: string | null;
  assigned_to: string | null;
};

export type DeadlineSummary = {
  today: string;
  overdue: number;
  next_7: number;
  next_30: number;
  to_check: number;
  mine: number;
  contracts: number;
  contracts_expiring: number;
};

export type ScanStatus = {
  unread: number;
  read: number;
  job: {
    id: string;
    status: string;
    done: number;
    total: number;
    progress: number;
    current_step: string | null;
    error: string | null;
  } | null;
  problems: { document_id: string; title: string; status: string; note: string }[];
  can_edit: boolean;
};

export type DeadlineFilter = {
  status?: DeadlineStatus | "all";
  within_days?: number;
  overdue?: boolean;
  to_check?: boolean;
  mine?: boolean;
};

export type PersonStats = {
  user_id: string;
  name: string;
  firm_role: string;
  open_assigned: number;
  overdue_assigned: number;
  closed: number;
  closed_on_time: number;
  checked: number;
  decided: number;
  decision_hours: number | null;
  waiting_on_them: number;
};

export type Insights = {
  scope: "matter" | "matters" | "firm";
  days: number;
  today: string;
  generated_at: string;
  matters: number;
  contracts: number;
  by_state: Record<ContractState, number>;
  endings: { month: string; contracts_ending: number; notice_days: number }[];
  open_deadlines: number;
  overdue: number;
  next_7: number;
  next_30: number;
  to_check: number;
  overdue_unassigned: number;
  closed: number;
  closed_on_time: number;
  on_time_rate: number | null;
  dismissed: number;
  approvals_decided: number;
  decision_hours: number | null;
  weeks: { start: string; added: number; closed: number; on_time: number }[];
  people: PersonStats[];
  people_limited: boolean;
};

export type AskAnswer = {
  answer: string;
  sources: {
    ref: string;
    contract_id: string;
    title: string;
    matter_id: string;
    matter_title: string;
    state: ContractState;
    expiry_date: string | null;
    notice_deadline: string | null;
  }[];
  considered: number;
  total: number;
  model: string | null;
  note: string | null;
  odd_dates: string[];
};

async function json<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await send(method, path, body);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "" && v !== false) q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const contractsApi = {
  contracts: (matter_id: string | null, q: string, state: ContractState | "") =>
    json<Contract[]>("GET", `/v1/contracts${query({ matter_id, q, state })}`),
  contract: (id: string) => json<ContractDetail>("GET", `/v1/contracts/${id}`),
  create: (matterId: string, body: Partial<ContractFields> & { title: string }) =>
    json<ContractDetail>("POST", `/v1/matters/${matterId}/contracts`, body),
  update: (id: string, body: Partial<ContractFields>) => json<ContractDetail>("PATCH", `/v1/contracts/${id}`, body),
  confirm: (id: string) => json<ContractDetail>("POST", `/v1/contracts/${id}/confirm`),
  remove: (id: string) => json<void>("DELETE", `/v1/contracts/${id}`),
  exportRegister: (matter_id: string | null) => saveFrom(`/v1/contracts/export${query({ matter_id })}`, "contracts.xlsx"),

  deadlines: (matter_id: string | null, filter: DeadlineFilter) =>
    json<Deadline[]>("GET", `/v1/deadlines${query({ matter_id, ...filter })}`),
  summary: (matter_id: string | null) => json<DeadlineSummary>("GET", `/v1/deadlines/summary${query({ matter_id })}`),
  addDeadline: (matterId: string, body: DeadlineInput) => json<Deadline>("POST", `/v1/matters/${matterId}/deadlines`, body),
  updateDeadline: (id: string, body: Partial<DeadlineInput> & { status?: DeadlineStatus; confirmed?: true }) =>
    json<Deadline>("PATCH", `/v1/deadlines/${id}`, body),
  exportCalendar: (matter_id: string | null) => saveFrom(`/v1/deadlines/calendar.ics${query({ matter_id })}`, "deadlines.ics"),

  summaryDocx: (id: string) => saveFrom(`/v1/contracts/${id}/summary.docx`, "terms summary.docx"),
  share: (id: string, user_id: string, note: string | null) =>
    json<ContractDetail>("POST", `/v1/contracts/${id}/shares`, { user_id, note }),
  unshare: (id: string, user_id: string) => json<ContractDetail>("DELETE", `/v1/contracts/${id}/shares/${user_id}`),

  views: (page: ViewPage) => json<SavedView[]>("GET", `/v1/views${query({ page })}`),
  saveView: (body: { name: string; page: ViewPage; filters: SavedView["filters"]; shared: boolean }) =>
    json<SavedView>("POST", "/v1/views", body),
  updateView: (id: string, body: Partial<Pick<SavedView, "name" | "filters" | "shared">>) =>
    json<SavedView>("PATCH", `/v1/views/${id}`, body),
  deleteView: (id: string) => json<void>("DELETE", `/v1/views/${id}`),

  insights: (matter_id: string | null, days: number) => json<Insights>("GET", `/v1/insights${query({ matter_id, days })}`),
  firmInsights: (days: number) => json<Insights>("GET", `/v1/admin/insights${query({ days })}`),
  ask: (question: string, matter_id: string | null) =>
    json<AskAnswer>("POST", "/v1/contracts/ask", { question, matter_id }),

  scan: (matterId: string) => json<ScanStatus>("GET", `/v1/matters/${matterId}/deadline-scan`),
  startScan: (matterId: string, body: { document_ids?: string[]; as_contracts?: boolean } = {}) =>
    json<ScanStatus>("POST", `/v1/matters/${matterId}/deadline-scan`, body),
};

/** A calendar date (no time zone), e.g. 31 Mar 2027. */
export function day(iso: string | null): string {
  if (!iso) return "–";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function inDays(n: number): string {
  if (n === 0) return "today";
  if (n === 1) return "tomorrow";
  if (n === -1) return "yesterday";
  return n > 0 ? `in ${n} days` : `${-n} days ago`;
}
