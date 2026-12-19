// Firm administration and matter management (gaps C15, C22): typed client and the small pure helpers the
// screens use. Uses the shared request helper, so every call carries the current identity's token.

import { saveFrom, send, type Matter, type MatterRole } from "./api";

export type FirmRole = "partner" | "associate" | "junior" | "paralegal" | "admin" | "client";
export const FIRM_ROLES: FirmRole[] = ["partner", "associate", "junior", "paralegal", "admin", "client"];

export type AdminUser = {
  id: string;
  name: string;
  email: string;
  role: FirmRole;
  is_active: boolean;
  platform_linked: boolean;
  role_fixed: boolean;
  matters: number;
  leads: number;
  created_at: string;
  last_active_at: string | null;
};

export type AdminWall = { user_id: string; name: string; reason: string; created_at: string; created_by: string };
export type AdminMatter = {
  id: string;
  title: string;
  client_name: string;
  status: string;
  created_at: string;
  closed_at: string | null;
  leads: string[];
  members: number;
  walls: AdminWall[];
};

export type AIPlace = { backend: string; model: string | null; where: string; leaves_office: boolean; note: string | null };
export type Deployment = {
  env: string;
  sign_in: "platform" | "development" | "oidc";
  new_user_role: string | null;
  fixed_roles: { email: string; role: string }[];
  ai: AIPlace;
  search: AIPlace;
  esign: "off" | "test" | "docusign";
  simulated_signing: boolean;
  reminder_emails: boolean;
  mail_server_set: boolean;
};

export type AuditRow = {
  id: number;
  created_at: string;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  object_type: string;
  object_id: string | null;
  matter_id: string | null;
  matter_title: string | null;
  detail: Record<string, unknown>;
};
export type AuditPage = { events: AuditRow[]; next_before_id: number | null };
export type AuditFacets = { actions: string[]; object_types: string[] };
export type AuditCheck = { intact: boolean; checked: number; first_bad_id: number | null };
export type AuditFilters = {
  actor_id?: string;
  action?: string;
  object_type?: string;
  object_id?: string;
  matter_id?: string;
  since?: string; // YYYY-MM-DD, India time
  until?: string;
};

export type MatterEdit = {
  title?: string;
  client_name?: string;
  matter_type?: string;
  forum?: string | null;
  cnr?: string | null;
  practice_area?: string | null;
};

async function json<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await send(method, path, body);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** A query string from the set values only ("" and undefined are left out). */
export function query(params: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const adminApi = {
  users: () => json<AdminUser[]>("GET", "/v1/admin/users"),
  updateUser: (id: string, body: { role?: FirmRole; is_active?: boolean }) => json<AdminUser>("PATCH", `/v1/admin/users/${id}`, body),
  matters: () => json<AdminMatter[]>("GET", "/v1/admin/matters"),
  deployment: () => json<Deployment>("GET", "/v1/admin/deployment"),
  audit: (filters: AuditFilters, beforeId: number | null, limit = 50) =>
    json<AuditPage>("GET", `/v1/admin/audit${query({ ...filters, before_id: beforeId, limit })}`),
  auditFacets: () => json<AuditFacets>("GET", "/v1/admin/audit/facets"),
  verifyAudit: () => json<AuditCheck>("GET", "/v1/admin/audit/verify"),
  exportAudit: (filters: AuditFilters) => saveFrom(`/v1/admin/audit/export${query(filters)}`, "audit-log.csv"),

  // matters: details, closing, members and walls
  updateMatter: (id: string, body: MatterEdit) => json<Matter>("PATCH", `/v1/matters/${id}`, body),
  closeMatter: (id: string, note?: string) => json<Matter>("POST", `/v1/matters/${id}/close`, { note: note || null }),
  reopenMatter: (id: string) => json<Matter>("POST", `/v1/matters/${id}/reopen`),
  changeMember: (id: string, userId: string, matter_role: MatterRole) =>
    json<{ user_id: string; matter_role: MatterRole }>("PATCH", `/v1/matters/${id}/members/${userId}`, { matter_role }),
  removeMember: (id: string, userId: string) => json<void>("DELETE", `/v1/matters/${id}/members/${userId}`),
  raiseWall: (id: string, user_id: string, reason: string) => json<{ id: string }>("POST", `/v1/matters/${id}/walls`, { user_id, reason }),
  liftWall: (id: string, userId: string, reason: string) => json<void>("POST", `/v1/matters/${id}/walls/${userId}/lift`, { reason }),
};

// ---------------------------------------------------------------- helpers (pure, unit-tested)

/** Matter roles someone with this firm role may hold. Clients hold none; juniors and paralegals never approve. */
export function allowedMatterRoles(firmRole: string): MatterRole[] {
  if (firmRole === "client") return [];
  if (firmRole === "junior" || firmRole === "paralegal") return ["member", "viewer"];
  return ["lead", "partner", "member", "viewer"];
}

/** Only the lead or a partner on the matter manages its people and details. */
export function canManageMatter(myRole: MatterRole | null | undefined): boolean {
  return myRole === "lead" || myRole === "partner";
}

const ACTIONS: Record<string, string> = {
  "matter.create": "Opened a matter",
  "matter.update": "Changed matter details",
  "matter.close": "Closed a matter",
  "matter.reopen": "Reopened a matter",
  "matter.member_add": "Added a member",
  "matter.member_change": "Changed a member's role",
  "matter.member_remove": "Removed a member",
  "matter.wall_create": "Raised an ethical wall",
  "matter.wall_lift": "Lifted an ethical wall",
  "matter.access_denied": "Was refused a matter",
  "user.role_change": "Changed a firm role",
  "user.deactivate": "Switched an account off",
  "user.reactivate": "Switched an account on",
  "audit.view": "Opened the audit log",
  "audit.verify": "Checked the audit trail",
  "audit.export": "Exported the audit log",
};

/** A plain description of an audit action; unknown ones read as their words ("draft.approve" -> "Draft approve"). */
export function actionText(action: string): string {
  if (ACTIONS[action]) return ACTIONS[action];
  const words = action.replace(/[._]/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The audit actions grouped by their area ("matter", "draft", ...), each area once, in order of first sight. */
export function actionAreas(actions: string[]): string[] {
  const out: string[] = [];
  for (const a of actions) {
    const area = a.split(".")[0];
    if (area && !out.includes(area)) out.push(area);
  }
  return out;
}

/** A short "a: b, c: d" summary of an event's detail, for one table cell. */
export function detailText(detail: Record<string, unknown>, max = 140): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(detail)) {
    if (v === null || v === undefined || v === "") continue;
    const value = typeof v === "object" ? JSON.stringify(v) : String(v);
    parts.push(`${k.replace(/_/g, " ")}: ${value}`);
  }
  const s = parts.join(", ");
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}
