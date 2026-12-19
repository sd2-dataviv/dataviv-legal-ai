import { describe, expect, it } from "vitest";
import { actionAreas, actionText, allowedMatterRoles, canManageMatter, detailText, query } from "./admin-api";

describe("who may hold which matter role", () => {
  it("never lets a client onto a matter", () => {
    expect(allowedMatterRoles("client")).toEqual([]);
  });
  it("never lets juniors or paralegals lead or approve", () => {
    for (const role of ["junior", "paralegal"]) {
      expect(allowedMatterRoles(role)).toEqual(["member", "viewer"]);
    }
  });
  it("lets lawyers and admins hold every role", () => {
    for (const role of ["partner", "associate", "admin"]) {
      expect(allowedMatterRoles(role)).toEqual(["lead", "partner", "member", "viewer"]);
    }
  });
  it("lets only the lead or a partner manage the matter", () => {
    expect(canManageMatter("lead")).toBe(true);
    expect(canManageMatter("partner")).toBe(true);
    expect(canManageMatter("member")).toBe(false);
    expect(canManageMatter(null)).toBe(false);
  });
});

describe("audit log helpers", () => {
  it("builds a query string from the set values only", () => {
    expect(query({ action: "matter.", actor_id: "", before_id: null, limit: 50 })).toBe("?action=matter.&limit=50");
    expect(query({})).toBe("");
  });
  it("describes known actions in plain words and others by their words", () => {
    expect(actionText("matter.wall_lift")).toBe("Lifted an ethical wall");
    expect(actionText("draft.review_request")).toBe("Draft review request");
  });
  it("groups actions by area, each once, in order", () => {
    expect(actionAreas(["matter.create", "draft.create", "matter.close", "user.role_change"])).toEqual(["matter", "draft", "user"]);
  });
  it("summarises the detail of an event in one short line", () => {
    expect(detailText({ from: "associate", to: "partner", note: null })).toBe("from: associate, to: partner");
    expect(detailText({ changes: { forum: { from: null, to: "Delhi" } } })).toBe('changes: {"forum":{"from":null,"to":"Delhi"}}');
    const long = detailText({ reason: "x".repeat(300) }, 40);
    expect(long).toHaveLength(40);
    expect(long.endsWith("…")).toBe(true);
  });
});
