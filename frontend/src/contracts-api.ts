// Contract register and deadlines (Step 7): typed client. Uses the shared request helper, so every call
// shows in the request log with the current identity's token.

import { saveFrom, send, type Person } from "./api";

export type ContractState =
  | "pending"
  | "active"
  | "expiring"
  | "expired"
  | "check_renewal"
  | "terminated"
  | "no_end_date";
export const STATE_LABEL: Record<ContractState, string> = {
  pending: "Not signed yet",
  active: "Active",
  expiring: "Ending soon",
  expired: "Expired",
  check_renewal: "Renewed? Check",
  terminated: "Terminated",
  no_end_date: "No end date",
};
export type Renewal = "auto" | "option" | "none";
/** Between first draft and signature. Once signed, `state` (from its dates) says where it stands. */
export type Stage = "drafting" | "in_review" | "approved" | "out_for_signature" | "signed";
export const STAGE_LABEL: Record<Stage, string> = {
  drafting: "Drafting",
  in_review: "In review",
  approved: "Approved",
  out_for_signature: "Out for signature",
  signed: "Signed",
};
export type ContractType =
  | "nda"
  | "services"
  | "employment"
  | "lease"
  | "supply"
  | "licence"
  | "purchase"
  | "loan"
  | "partnership"
  | "other";
export const TYPE_LABEL: Record<ContractType, string> = {
  nda: "NDA",
  services: "Services",
  employment: "Employment",
  lease: "Lease",
  supply: "Supply",
  licence: "Licence",
  purchase: "Purchase",
  loan: "Loan",
  partnership: "Partnership",
  other: "Other",
};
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
  contract_type: ContractType | null;
  owner_id?: string | null;
  department: string | null;
  counterparty: string | null;
  amount: string | null;
  currency: string | null;
  signed_on: string | null;
};

export type Contract = Omit<ContractFields, "owner_id"> & {
  id: string;
  matter_id: string;
  matter_title: string;
  document_id: string | null;
  document_title: string | null;
  notice_deadline: string | null;
  state: ContractState;
  stage: Stage;
  draft_id: string | null;
  owner: Person | null;
  client: string;
  /** its end date, or an earlier termination */
  ends_on: string | null;
  days_left: number | null;
  evidence: Record<string, Evidence>;
  confirmed_by: Person | null;
  confirmed_at: string | null;
  updated_at: string;
  can_edit: boolean;
  /** edit/read: on the matter; firm_admin: an administrator off the matter; shared: shared with you alone */
  access: "edit" | "read" | "firm_admin" | "shared";
  shared_until: string | null;
  can_open_document: boolean;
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
  expires_on: string | null;
  can_open_document: boolean;
  expired: boolean;
};

export type ContractEvent = {
  kind: "registered" | "stage" | "signed" | "renewed" | "terminated";
  on_date: string;
  detail: Record<string, unknown>;
  by: Person | null;
  created_at: string;
};

export type ContractDetail = Contract & { deadlines: Deadline[]; shares: ContractShare[]; events: ContractEvent[] };

export type ClauseItem = { number: string | null; heading: string; page: number | null; chunk_id: string | null };

/** Every filter the Contracts list (and a saved view of it) can hold. */
export type ContractFilter = {
  q?: string;
  state?: ContractState | "";
  stage?: Stage | "";
  contract_type?: ContractType | "";
  owner_id?: string;
  mine?: boolean;
  client?: string;
  department?: string;
  ends_from?: string;
  ends_to?: string;
  shared?: boolean;
  min_amount?: string;
  max_amount?: string;
  unchecked?: boolean;
  /** ending soon, or past an automatic renewal: what the "end soon" tile counts */
  ending?: boolean;
};

export type ImportResult = {
  added: number;
  skipped: number;
  errors: number;
  rows: { row: number; title: string | null; status: "added" | "skipped" | "error"; message: string | null; contract_id: string | null }[];
};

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
  contracts_pending: number;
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
  kind?: DeadlineKind;
  assigned_to?: string;
  due_from?: string;
  due_to?: string;
  contracts_only?: boolean;
  shared?: boolean;
};

export type PersonStats = {
  user_id: string;
  name: string;
  firm_role: string;
  open_assigned: number;
  overdue_assigned: number;
  contracts_closed: number;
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
  by_stage: Record<Stage, number>;
  by_type: Bucket[];
  by_owner: Bucket[];
  by_client: Bucket[];
  amounts: Record<string, number>;
  shared_contracts: number;
  endings: { month: string; contracts_ending: number; notice_days: number }[];
  open_deadlines: number;
  overdue: number;
  next_7: number;
  next_30: number;
  to_check: number;
  overdue_unassigned: number;
  contracts_signed: number;
  contracts_renewed: number;
  contracts_ended: number;
  contracts_closed: number;
  closed: number;
  closed_on_time: number;
  late: number;
  on_time_rate: number | null;
  dismissed: number;
  approvals_decided: number;
  decision_hours: number | null;
  weeks: { start: string; added: number; closed: number; on_time: number; contracts_closed: number }[];
  people: PersonStats[];
  people_limited: boolean;
};

export type Bucket = { key: string; label: string; contracts: number; ending_soon: number; amounts: Record<string, number> };

export type AskSource = {
  ref: string;
  contract_id: string;
  title: string;
  matter_id: string;
  matter_title: string;
  state: ContractState;
  expiry_date: string | null;
  notice_deadline: string | null;
  quotes: { text: string; page: number | null; chunk_id: string | null }[];
};

export type AskAnswer = {
  answer: string;
  sources: AskSource[];
  considered: number;
  total: number;
  model: string | null;
  note: string | null;
  odd_dates: string[];
  thread_id: string;
  documents_read: number;
};

export type AskThread = {
  thread_id: string;
  matter_id: string | null;
  contract_id: string | null;
  started_at: string;
  first_question: string;
  turns: number;
};
export type AskTurn = { id: string; question: string; answer: string; sources: AskSource[]; created_at: string };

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
  contracts: (matter_id: string | null, filter: ContractFilter) =>
    json<Contract[]>("GET", `/v1/contracts${query({ matter_id, ...filter })}`),
  contract: (id: string) => json<ContractDetail>("GET", `/v1/contracts/${id}`),
  create: (matterId: string, body: Partial<ContractFields> & { title: string; stage?: Stage }) =>
    json<ContractDetail>("POST", `/v1/matters/${matterId}/contracts`, body),
  update: (id: string, body: Partial<ContractFields> & { stage?: Stage }) =>
    json<ContractDetail>("PATCH", `/v1/contracts/${id}`, body),
  renew: (id: string, expiry_date: string, note: string | null) =>
    json<ContractDetail>("POST", `/v1/contracts/${id}/renew`, { expiry_date, note }),
  end: (id: string, terminated_on: string, note: string | null) =>
    json<ContractDetail>("POST", `/v1/contracts/${id}/end`, { terminated_on, note }),
  clauses: (id: string) => json<ClauseItem[]>("GET", `/v1/contracts/${id}/clauses`),
  text: (id: string) => json<{ text: string; truncated: boolean }>("GET", `/v1/contracts/${id}/text`),
  openDocument: (id: string, fallbackName: string) => saveFrom(`/v1/contracts/${id}/document`, fallbackName),
  importRegister: (matterId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return json<ImportResult>("POST", `/v1/matters/${matterId}/contracts/import`, form);
  },
  scanEverything: () => json<{ matters: number; documents: number; busy: number }>("POST", "/v1/deadline-scan"),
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
  share: (
    id: string,
    body: { user_ids: string[]; note: string | null; expires_on: string | null; can_open_document: boolean },
  ) => json<ContractDetail>("POST", `/v1/contracts/${id}/shares`, body),
  unshare: (id: string, user_id: string) => json<ContractDetail>("DELETE", `/v1/contracts/${id}/shares/${user_id}`),

  views: (page: ViewPage) => json<SavedView[]>("GET", `/v1/views${query({ page })}`),
  saveView: (body: { name: string; page: ViewPage; filters: SavedView["filters"]; shared: boolean }) =>
    json<SavedView>("POST", "/v1/views", body),
  updateView: (id: string, body: Partial<Pick<SavedView, "name" | "filters" | "shared">>) =>
    json<SavedView>("PATCH", `/v1/views/${id}`, body),
  deleteView: (id: string) => json<void>("DELETE", `/v1/views/${id}`),

  insights: (matter_id: string | null, days: number) => json<Insights>("GET", `/v1/insights${query({ matter_id, days })}`),
  firmInsights: (days: number) => json<Insights>("GET", `/v1/admin/insights${query({ days })}`),
  ask: (question: string, scope: { matter_id?: string | null; contract_id?: string | null; thread_id?: string | null }) =>
    json<AskAnswer>("POST", "/v1/contracts/ask", { question, ...scope }),
  askThreads: (contract_id: string | null) =>
    json<AskThread[]>("GET", `/v1/contracts/ask/threads${query({ contract_id })}`),
  askThread: (id: string) => json<AskTurn[]>("GET", `/v1/contracts/ask/threads/${id}`),
  forgetThread: (id: string) => json<void>("DELETE", `/v1/contracts/ask/threads/${id}`),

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
