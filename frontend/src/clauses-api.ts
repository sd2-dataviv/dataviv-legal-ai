// Clause library and checking a draft against a playbook (Step 10).
import { send, type Person } from "./api";

export type LibraryClause = {
  id: string;
  title: string;
  category: string;
  body: string;
  guidance: string | null;
  updated_by: Person;
  updated_at: string;
  can_edit: boolean;
};
export type ClauseInput = { title: string; category: string; body: string; guidance: string | null };

export type Position = "preferred" | "fallback" | "unacceptable" | "missing";
export type CheckRow = {
  key: string;
  title: string;
  position: Position;
  quote: string | null;
  quote_found: boolean | null;
  reason: string;
  preferred: string;
  suggested_wording: string;
};
export type ClauseCheck = {
  draft_id: string | null;
  studio_document_id: string | null;
  playbook_id: string;
  playbook_name: string;
  playbook_version: number;
  side: string;
  clauses: CheckRow[];
  counts: Record<Position, number>;
  model: string;
  checked_chars: number;
  truncated: boolean;
};

/** A playbook to check against (GET /v1/clauses/playbooks; a new firm gets the starter set). */
export type PlaybookBrief = {
  id: string;
  name: string;
  contract_type: string;
  description: string | null;
  clauses: number;
  version: number;
};

async function json<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await send(method, path, body);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const clausesApi = {
  list: (q: string) => json<LibraryClause[]>("GET", `/v1/clauses${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`),
  create: (body: ClauseInput) => json<LibraryClause>("POST", "/v1/clauses", body),
  update: (id: string, body: Partial<ClauseInput>) => json<LibraryClause>("PATCH", `/v1/clauses/${id}`, body),
  remove: (id: string) => json<void>("DELETE", `/v1/clauses/${id}`),
  starter: () => json<LibraryClause[]>("POST", "/v1/clauses/starter"),
  check: (draftId: string, playbook_id: string, side: string) =>
    json<ClauseCheck>("POST", `/v1/drafts/${draftId}/clause-check`, { playbook_id, side }),
  /** Any text: the studio's editor, a contract, pasted wording. */
  checkText: (body: { text: string; playbook_id: string; side: string; studio_document_id?: string | null; label?: string }) =>
    json<ClauseCheck>("POST", "/v1/clauses/check", body),
  playbooks: () => json<PlaybookBrief[]>("GET", "/v1/clauses/playbooks"),
  addStarterPlaybooks: () => json<PlaybookBrief[]>("POST", "/v1/clauses/starter-playbooks"),
};
