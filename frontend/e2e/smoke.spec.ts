// Smoke test: sign in as a development user, open a matter, open its contracts, then the firm-wide register.
import { expect, test } from "@playwright/test";

type DevIdentity = { user_id: string; role: string; name: string; firm_name: string };

test("a partner opens a matter and its contracts", async ({ page, request, baseURL }) => {
  // The development server lists its test users; pick the seeded partner (any partner if the seed changed).
  const root = new URL("/", baseURL).toString();
  const res = await request.get(new URL("v1/dev/identities", root).toString());
  expect(res.ok(), "the server must run with development identities (DATAVIV_ENV=dev, no platform sign-in)").toBeTruthy();
  const people = (await res.json()) as DevIdentity[];
  const partner = people.find((p) => p.role === "partner" && p.firm_name === "Sharma & Associates") ?? people.find((p) => p.role === "partner");
  expect(partner, "a partner among the development users (run scripts/seed_dev.py)").toBeTruthy();

  // The console remembers who was signed in: start as the partner, with no matter open.
  await page.addInitScript((id) => {
    localStorage.setItem("dv.user", id);
    localStorage.removeItem("dv.matter");
    localStorage.setItem("dv.view", "matters");
  }, partner!.user_id);
  await page.goto("");

  await expect(page.getByRole("navigation", { name: "Area" })).toBeVisible();
  const rail = page.getByRole("complementary", { name: "Matters" });
  const first = rail.locator(".matter-list button").first();
  await expect(first).toBeVisible();
  const title = (await first.locator(".matter-title").textContent())?.trim() ?? "";
  await first.click();
  await expect(page.locator(".work-title")).toHaveText(title);

  await page.getByRole("tab", { name: /Contracts & dates/ }).click();
  await expect(page.getByRole("tab", { name: /Contracts & dates/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(".work-body")).not.toContainText("Something went wrong");

  await page.getByRole("navigation", { name: "Area" }).getByRole("button", { name: /Contracts & deadlines/ }).click();
  await expect(page.locator(".work-title")).toHaveText("Contracts & deadlines");
});

test("a firm admin opens the Admin screen and the audit log", async ({ page, request, baseURL }) => {
  const root = new URL("/", baseURL).toString();
  const people = (await (await request.get(new URL("v1/dev/identities", root).toString())).json()) as DevIdentity[];
  const admin = people.find((p) => p.role === "admin" && p.firm_name === "Sharma & Associates") ?? people.find((p) => p.role === "admin");
  expect(admin, "an admin among the development users (run scripts/seed_dev.py)").toBeTruthy();
  await page.addInitScript((id) => {
    localStorage.setItem("dv.user", id);
    localStorage.setItem("dv.view", "matters");
  }, admin!.user_id);
  await page.goto("");

  await page.getByRole("navigation", { name: "Area" }).getByRole("button", { name: "Admin" }).click();
  await expect(page.locator(".work-title")).toHaveText("Admin");
  await expect(page.getByRole("cell", { name: new RegExp(admin!.name) })).toBeVisible();
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByRole("table")).toContainText("Opened the audit log");
  await page.getByRole("button", { name: "Check the trail" }).click();
  await expect(page.getByRole("status")).toContainText("check out");
  await page.getByRole("tab", { name: "How this server is set up" }).click();
  await expect(page.locator(".admin-setup")).toContainText("AI answers");
});
