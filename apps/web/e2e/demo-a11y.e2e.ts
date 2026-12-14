import { expect, test, type Page } from "@playwright/test";
import { expectNoViolations } from "./helpers";

// Phase 6: the screens the demo walks through, scanned with the seeded demo agency
// (`scripts/demo.sh`). CI does not seed it, so the test skips itself when the login is refused.
const EMAIL = "admin.demo@example.com";
const PASSWORD = "DemoPass-2026!";
const TABS = [
  "overview", "brand", "knowledge", "strategy", "content", "audits", "social", "competitors",
  "analytics", "reports",
];
const APP_PAGES = ["/clients", "/board", "/analytics", "/team", "/usage", "/settings/agency",
  "/settings/ai", "/settings/audit-log", "/settings/integrations"];

async function signIn(page: Page): Promise<boolean> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  const agency = page.getByText("Agency overview");
  return agency.waitFor({ timeout: 15_000 }).then(() => true, () => false);
}

test("the seeded demo screens have no accessibility violations and fit a phone", async ({ page }) => {
  test.setTimeout(300_000);
  test.skip(!(await signIn(page)), "the demo agency is not seeded (run scripts/demo.sh)");

  for (const path of APP_PAGES) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await expectNoViolations(page, path);
  }

  await page.goto("/clients");
  await page.getByRole("link", { name: /Juniper Coffee Roasters/ }).first().click();
  await expect(page.getByRole("heading", { name: "Juniper Coffee Roasters" })).toBeVisible();
  const client = page.url().split("?")[0];

  for (const tab of TABS) {
    await page.goto(`${client}?tab=${tab}`);
    await page.waitForLoadState("networkidle");
    await expectNoViolations(page, `client tab ${tab}`);
  }

  await page.setViewportSize({ width: 360, height: 740 });
  for (const url of ["/board", ...TABS.map((t) => `${client}?tab=${t}`)]) {
    await page.goto(url);
    await page.waitForLoadState("networkidle");
    const sideways = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(sideways, `${url} scrolls sideways on a 360 px screen`).toBeLessThanOrEqual(0);
    await expectNoViolations(page, `${url} at 360 px`);
  }
});
