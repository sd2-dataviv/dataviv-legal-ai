import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { Highlighted, Snippet, StatusChip } from "./ui";
import { AdminPanel } from "./AdminPanel";
import type { Identity } from "../api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("small building blocks", () => {
  it("marks search hits without injecting HTML", () => {
    const { container } = render(<Snippet text="the «bail» bond <b>x</b>" />);
    expect(container.querySelectorAll("mark")).toHaveLength(1);
    expect(container.querySelector("mark")?.textContent).toBe("bail");
    expect(container.querySelector("b")).toBeNull(); // shown as text, never as markup
  });

  it("highlights a quote across line breaks and dash styles", () => {
    const { container } = render(<Highlighted text={"thirty days\nwritten notice – in full"} terms={["thirty days written notice - in"]} />);
    expect(container.querySelector("mark")?.textContent).toBe("thirty days\nwritten notice – in");
  });

  it("names document states in plain words", () => {
    render(<StatusChip status="partial" pending={[2, 3]} />);
    expect(screen.getByText(/Partly indexed/)).toBeTruthy();
    expect(screen.getByText(/OCR p\. 2, 3/)).toBeTruthy();
  });
});

describe("Admin screen", () => {
  const admin: Identity = {
    firm_id: "f1",
    firm_name: "Sharma & Associates",
    user_id: "u-admin",
    name: "Priya Admin",
    email: "it@sharma.in",
    role: "admin",
    access_token: "t",
  };
  const users = [
    { id: "u-admin", name: "Priya Admin", email: "it@sharma.in", role: "admin", is_active: true, platform_linked: true, role_fixed: true, matters: 0, leads: 0, created_at: "2026-12-01T10:00:00Z", last_active_at: null },
    { id: "u-2", name: "Rohan Mehta", email: "rohan@sharma.in", role: "associate", is_active: false, platform_linked: true, role_fixed: false, matters: 3, leads: 1, created_at: "2026-12-01T10:00:00Z", last_active_at: "2026-12-18T10:00:00Z" },
  ];
  const deployment = {
    env: "prod",
    sign_in: "platform",
    new_user_role: "associate",
    fixed_roles: [{ email: "it@sharma.in", role: "admin" }],
    ai: { backend: "instaviv", model: "gpt-oss:20b", where: "INSTAVIV API (llm.instavivai.com), over the internet", leaves_office: true, note: "14 of 18" },
    search: { backend: "ollama", model: "bge-m3", where: "192.168.0.84 in the office", leaves_office: false, note: null },
    esign: "off",
    simulated_signing: false,
    reminder_emails: false,
    mail_server_set: false,
  };

  it("lists people with their roles and says where the AI runs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        const body = path.startsWith("/v1/admin/users") ? users : path.startsWith("/v1/admin/deployment") ? deployment : [];
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    render(<AdminPanel who={admin} />);
    const rohan = (await screen.findByText("Rohan Mehta")).closest("tr")!;
    expect(within(rohan).getByText("Switched off")).toBeTruthy();
    expect(within(rohan).getByRole("button", { name: "Switch on" })).toBeTruthy();
    const me = screen.getByText("Priya Admin").closest("tr")!;
    expect(within(me).getByText("set by the server")).toBeTruthy();
    expect(within(me).queryByRole("button")).toBeNull(); // no switching yourself off
    expect(await screen.findByText(/passages from matter documents leave the office/)).toBeTruthy();
  });
});
