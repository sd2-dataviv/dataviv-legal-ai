import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, bytes, errorText, label, setIdentity } from "./api";

function reply(status: number, body: unknown): Response {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  setIdentity(null);
});

describe("formatting helpers", () => {
  it("labels snake_case values for people", () => {
    expect(label("in_review")).toBe("In review");
    expect(label("lead")).toBe("Lead");
  });
  it("shows sizes in B, KB and MB", () => {
    expect(bytes(512)).toBe("512 B");
    expect(bytes(2048)).toBe("2.0 KB");
    expect(bytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});

describe("requests", () => {
  it("sends the current token and reads the answer", async () => {
    const fetch = vi.fn().mockResolvedValue(reply(200, [{ id: "m1", title: "Rao v Union" }]));
    vi.stubGlobal("fetch", fetch);
    setIdentity("token-123");
    const matters = await api.matters();
    expect(matters[0].title).toBe("Rao v Union");
    const [path, init] = fetch.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/v1/matters");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer token-123");
  });

  it("shows the server's own explanation when a request is refused", async () => {
    const detail = "This matter is closed. Ask the matter lead to reopen it before adding or changing work.";
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(409, { title: "Conflict", status: 409, detail })));
    const err = await api.createMatter({ title: "x", client_name: "y", matter_type: "litigation", forum: null, cnr: null, practice_area: null }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect(errorText(err)).toBe(detail);
  });

  it("turns validation errors into field: message", async () => {
    const body = { detail: [{ loc: ["body", "client_name"], msg: "Field required" }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(422, body)));
    const err = await api.matter("m1").catch((e: unknown) => e);
    expect(errorText(err)).toBe("client name: Field required");
  });

  it("says plainly when the server cannot be reached or fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    expect(errorText(await api.health().catch((e: unknown) => e))).toMatch(/Cannot reach Dataviv AI OS/);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(500, "Internal Server Error")));
    expect(errorText(await api.health().catch((e: unknown) => e))).toMatch(/Something went wrong on our side/);
  });
});
