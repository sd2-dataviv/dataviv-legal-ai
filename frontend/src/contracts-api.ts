// Contract register and deadlines (Step 7): typed client. Uses the shared request helper, so every call
// shows in the request log with the current identity's token.

import { saveFrom, send, type Person } from "./api";

export type ContractState = "active" | "expiring" | "expired" | "check_renewal" | "terminated" | "no_end_date";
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

export type ContractDetail = Contract & { deadlines: Deadline[] };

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
