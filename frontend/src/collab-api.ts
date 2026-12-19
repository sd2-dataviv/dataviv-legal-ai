// Drafting and collaboration (gaps A1, C2–C6): contract drafts, Word import and export with tracked changes,
// several approvers and the firm's approval rules, guest links, and notifications. Uses the shared request
// helper, so every call carries the current identity's token and shows in the request log.

import { ApiError, saveFrom, send, type DraftDetail, type DraftKind2, type DraftVersionInfo, type Person } from "./api";

export type DraftKind = DraftKind2 | "contract";
export type ApprovalMode = "any" | "all";

export type ContractTemplate = { key: string; name: string; contract_type: string; description: string };

export type ApproverStatus = "pending" | "approved" | "changes_requested" | "not_needed" | "withdrawn";
export type Approver = { user: Person; status: ApproverStatus; note: string | null; decided_at: string | null; groups: string[] };
export type ApprovalGroup = { key: string; label: string; mode: ApprovalMode; satisfied: boolean };

export type Review = {
  id: string;
  version_no: number;
  status: "pending" | "approved" | "changes_requested" | "withdrawn";
  requested_by: Person;
  reviewer: Person;
  message: string | null;
  decision_note: string | null;
  decided_at: string | null;
  created_at: string;
  mode: ApprovalMode;
  approvers: Approver[];
  groups: ApprovalGroup[];
  decided_by: Person | null;
};

export type Comment = {
  id: string;
  version_no: number;
  author: Person | null;
  body: string;
  quote: string | null;
  resolved_by: Person | null;
  resolved_at: string | null;
  created_at: string;
  parent_id: string | null;
  external: boolean;
  guest_name: string | null;
  guest_link_label: string | null;
  mentions: Person[];
};

export type GuestLink = {
  id: string;
  label: string;
  version_no: number;
  can_comment: boolean;
  expires_at: string;
  revoked_at: string | null;
  revoked_by: Person | null;
  created_by: Person;
  created_at: string;
  views: number;
  last_seen_at: string | null;
  active: boolean;
};

export type GuestLinkCreated = { link: GuestLink; token: string; path: string };

/** A draft as the drafting-and-collaboration screens see it. */
export type Draft = Omit<DraftDetail, "kind" | "reviews" | "comments"> & {
  kind: DraftKind;
  reviews: Review[];
  comments: Comment[];
  template: string | null;
  origin: { type?: "studio" | "word"; filename?: string; title?: string; tracked_changes?: number; comments?: number } & Record<
    string,
    unknown
  >;
  guest_links: GuestLink[];
  contract_type: string | null;
  contract_value: number | null;
  approvers: Person[];
};

export type RequiredApprovers = { groups: ApprovalGroup[]; people: Record<string, Person[]>; problems: string[] };

export type Rule = {
  id: string;
  name: string;
  contract_type: string | null;
  min_value: string | number | null;
  approver_roles: ("lead" | "partner")[];
  approver_ids: string[];
  mode: ApprovalMode;
  active: boolean;
  approvers: Person[];
  updated_by: Person;
  updated_at: string;
};
export type RuleInput = Omit<Rule, "id" | "approvers" | "updated_by" | "updated_at">;

export type Notification = {
  id: string;
  kind: string;
  title: string;
  body: string | null;
  link: string | null;
  read_at: string | null;
  created_at: string;
};

export type WaitingApproval = {
  subject: "draft" | "workflow" | "agent";
  id: string;
  matter_id: string;
  matter_title: string;
  title: string;
  message: string | null;
  requested_by: Person;
  requested_at: string;
  version_no: number | null;
  link: string;
};

export type GuestComment = {
  id: string;
  parent_id: string | null;
  author_name: string;
  from_firm: boolean;
  body: string;
  quote: string | null;
  created_at: string;
};
export type GuestPage = {
  title: string;
  firm_name: string;
  label: string;
  version_no: number;
  content: string;
  can_comment: boolean;
  expires_at: string;
  comments: GuestComment[];
};

async function json<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await send(method, path, body);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function wordForm(file: File | null, documentId: string | null, extra: Record<string, string> = {}): FormData {
  const form = new FormData();
  if (file) form.append("file", file, file.name);
  if (documentId) form.append("document_id", documentId);
  for (const [k, v] of Object.entries(extra)) if (v) form.append(k, v);
  return form;
}

export const collab = {
  draft: (id: string) => json<Draft>("GET", `/v1/drafts/${id}`),
  templates: () => json<ContractTemplate[]>("GET", "/v1/drafts/templates"),
  createDraft: (
    matterId: string,
    body: { title?: string; kind?: DraftKind; content?: string; template?: string; contract_type?: string; contract_value?: string },
  ) => json<Draft>("POST", `/v1/matters/${matterId}/drafts`, body),
  fromStudio: (matterId: string, body: { studio_document_id: string; title?: string; kind?: DraftKind }) =>
    json<Draft>("POST", `/v1/matters/${matterId}/drafts/from-studio`, body),
  importWord: (matterId: string, file: File | null, documentId: string | null, kind: DraftKind, title?: string) =>
    json<Draft>("POST", `/v1/matters/${matterId}/drafts/import`, wordForm(file, documentId, { kind, title: title ?? "" })),
  importVersion: (draftId: string, file: File | null, documentId: string | null) =>
    json<DraftVersionInfo>("POST", `/v1/drafts/${draftId}/import`, wordForm(file, documentId)),
  updateDraft: (id: string, body: { title?: string; kind?: DraftKind; contract_type?: string | null; contract_value?: string | null }) =>
    json<Draft>("PATCH", `/v1/drafts/${id}`, body),
  exportWord: (id: string, version?: number, changesSince?: number) => {
    const q = new URLSearchParams();
    if (version) q.set("version", String(version));
    if (changesSince) q.set("changes_since", String(changesSince));
    const qs = q.toString();
    return saveFrom(`/v1/drafts/${id}/export${qs ? `?${qs}` : ""}`, "draft.docx");
  },

  required: (id: string) => json<RequiredApprovers>("GET", `/v1/drafts/${id}/review/required`),
  requestReview: (id: string, body: { reviewer_ids: string[]; mode: ApprovalMode; message?: string }) =>
    json<Draft>("POST", `/v1/drafts/${id}/review`, body),
  decide: (id: string, decision: "approve" | "request_changes", note?: string) =>
    json<Draft>("POST", `/v1/drafts/${id}/review/decision`, { decision, note }),
  withdraw: (id: string) => json<Draft>("POST", `/v1/drafts/${id}/review/withdraw`),

  rules: () => json<Rule[]>("GET", "/v1/approval-rules"),
  createRule: (body: RuleInput) => json<Rule>("POST", "/v1/approval-rules", body),
  updateRule: (id: string, body: RuleInput) => json<Rule>("PUT", `/v1/approval-rules/${id}`, body),
  deleteRule: (id: string) => json<void>("DELETE", `/v1/approval-rules/${id}`),

  comment: (id: string, body: string, quote: string | null, parentId: string | null) =>
    json<Draft>("POST", `/v1/drafts/${id}/comments`, { body, quote, parent_id: parentId }),
  resolveComment: (id: string, commentId: string) => json<Draft>("POST", `/v1/drafts/${id}/comments/${commentId}/resolve`),

  createGuestLink: (id: string, body: { label: string; expires_on: string; can_comment: boolean }) =>
    json<GuestLinkCreated>("POST", `/v1/drafts/${id}/guest-links`, body),
  revokeGuestLink: (id: string, linkId: string) => json<Draft>("POST", `/v1/drafts/${id}/guest-links/${linkId}/revoke`),
  shareLatest: (id: string, linkId: string) => json<Draft>("POST", `/v1/drafts/${id}/guest-links/${linkId}/share-latest`),

  notifications: (limit = 50) => json<{ unread: number; items: Notification[] }>("GET", `/v1/notifications?limit=${limit}`),
  unreadCount: () => json<{ unread: number }>("GET", "/v1/notifications/unread-count"),
  markRead: (id: string) => json<Notification>("POST", `/v1/notifications/${id}/read`),
  markAllRead: () => json<{ unread: number }>("POST", "/v1/notifications/read-all"),
  waiting: () => json<WaitingApproval[]>("GET", "/v1/notifications/approvals"),
};

/** The guest page talks to the server without any sign-in: the link's token goes in a header. */
async function guestCall<T>(token: string, method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: { "X-Guest-Token": token, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Unreachable", "");
  }
  if (!res.ok) {
    let detail = "";
    try {
      const b = (await res.json()) as { detail?: unknown };
      detail = typeof b.detail === "string" ? b.detail : "";
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, "Request failed", detail);
  }
  return (await res.json()) as T;
}

export const guestApi = {
  view: (token: string) => guestCall<GuestPage>(token, "GET", "/v1/guest"),
  comment: (token: string, body: { name: string; body: string; quote?: string | null; parent_id?: string | null }) =>
    guestCall<GuestPage>(token, "POST", "/v1/guest/comments", body),
};

/** "1234567.5" → "₹12,34,567.50" (Indian grouping). */
export function rupees(v: number | string | null | undefined): string {
  if (v === null || v === undefined || v === "") return "";
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return String(v);
  return "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
}

/** A console path such as /matters/…/drafts/… opened from anywhere (the app listens to the hash). */
export function openLink(path: string): void {
  if (window.location.hash === "#" + path) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else window.location.hash = "#" + path;
}
