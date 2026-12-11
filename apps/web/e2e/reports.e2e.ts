import { expect, test, type Page } from "@playwright/test";
import { expectNoViolations, registerAgency, sql } from "./helpers";

// Elements that reach past the screen's edge and are not inside something that scrolls.
const overflowing = (page: Page) =>
  page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const scrolls = (el: Element | null): boolean =>
      !!el && (/(auto|scroll)/.test(getComputedStyle(el).overflowX) || scrolls(el.parentElement));
    return [...document.querySelectorAll("body *")]
      .filter((el) => el.getBoundingClientRect().right > width + 1 && !scrolls(el.parentElement))
      .slice(0, 8)
      .map((el) => `${el.tagName.toLowerCase()}.${String(el.className).split(" ").slice(0, 3).join(".")}`);
  });

const delta = (current: number, previous: number, pct: number | null) => ({
  current, previous, delta: current - previous, delta_pct: pct,
});

// What the build job stores, written by hand so the page can be checked without a worker.
const SNAPSHOT = {
  client: { name: "Report Co", website: null },
  period: { start: "2026-03-01", end: "2026-03-31", previous_start: "2026-02-01", previous_end: "2026-02-28" },
  generated_at: "2026-04-02T10:00:00+00:00",
  sections: ["summary", "audit", "traffic", "tasks", "next_month"],
  warnings: ["Google is not linked to this client: the search section is omitted."],
  summary: { sentences: ["Sessions up 12.3% to 1,820 (was 1,620).", "Tasks completed down 50% to 2 (was 4)."] },
  audit: {
    trend: [{ month: "2026-01", score: 70 }, { month: "2026-02", score: 80 }, { month: "2026-03", score: 90 }],
    latest: 90, previous: 80, delta: delta(90, 80, 12.5),
  },
  traffic: {
    deltas: { sessions: delta(1820, 1620, 12.3), users: delta(900, 800, 12.5), conversions: delta(40, 0, null as never) },
    channels: [{ channel: "Organic", sessions: 900 }], top_pages: [], partial: false,
  },
  tasks: {
    completed: delta(2, 4, -50),
    on_time_rate: { current: 0.5, previous: null, delta: null, delta_pct: null },
    median_cycle_hours: delta(24, 30, -20),
    by_priority: { p1: 1, p2: 1, p3: 0, p4: 0 },
  },
  next_month: {
    month: "2026-04", strategy_status: "approved", summary: "Grow reach", objectives: ["More leads"],
    upcoming_calendar_items: [{ date: "2026-04-02", channel: "blog", topic: "Topic 2" }],
  },
};

test("reports: the tab, a stored report with deltas and charts, accessible and on a phone", async ({
  page,
}) => {
  await registerAgency(page, "reports");
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).click();
  await page.getByLabel("Name").fill("Report Co");
  await page.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: "Report Co" })).toBeVisible();
  const clientUrl = page.url();

  await page.goto(`${clientUrl}?tab=reports`);
  await expect(page.getByRole("button", { name: "Generate report" })).toBeVisible();
  await expect(page.getByText(/No reports yet/)).toBeVisible();
  await expectNoViolations(page, "the reports tab, empty");

  // A finished report, as the build job would have left it.
  const json = JSON.stringify(SNAPSHOT).replace(/'/g, "''");
  sql(`
    INSERT INTO reports (id, tenant_id, client_id, period_start, period_end, status, sections, data)
    SELECT gen_random_uuid(), tenant_id, id, '2026-03-01', '2026-03-31', 'ready',
           ARRAY['summary','audit','traffic','tasks','next_month'], '${json}'::jsonb
    FROM clients WHERE id = (SELECT id FROM clients WHERE name = 'Report Co'
                             ORDER BY created_at DESC LIMIT 1)`);
  await page.reload();
  await expect(page.getByText("2026-03", { exact: true })).toBeVisible();
  await expect(page.getByText("Ready", { exact: true })).toBeVisible();
  await expectNoViolations(page, "the reports tab with a report");

  await page.getByRole("button", { name: "Open the 2026-03 report" }).click();
  await expect(page.getByRole("heading", { name: "Report Co · 2026-03" })).toBeVisible();
  await expect(page.getByText("+12.3% (was 1,620)").first()).toBeVisible();
  await expect(page.getByText("−50% (was 4)")).toBeVisible();
  await expect(page.getByText("+40 (was 0)")).toBeVisible();
  await expect(page.getByRole("img", { name: "Audit score by month, latest 90" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Traffic this month against last month/ })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Left out of this report" })).toContainText(
    "search section is omitted",
  );
  await expectNoViolations(page, "the report");

  // On a phone the page does not scroll sideways and the rows become cards.
  await page.setViewportSize({ width: 360, height: 800 });
  await page.reload();
  await page.getByRole("button", { name: "Open the 2026-03 report" }).click();
  await expect(page.getByRole("heading", { name: "Report Co · 2026-03" })).toBeVisible();
  expect(await overflowing(page), "these reach past the edge at 360 px").toEqual([]);
  await expectNoViolations(page, "the report at 360 px");

  await page.getByRole("button", { name: "Back to reports" }).click();
  await page.getByRole("button", { name: "Delete the 2026-03 report" }).click();
  await page.getByRole("button", { name: "Confirm delete" }).click();
  await expect(page.getByText(/No reports yet/)).toBeVisible();
});

test("reports: download the PDF, share a link, read it with no login, and stop sharing", async ({
  page,
  browser,
}) => {
  await registerAgency(page, "share");
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).click();
  await page.getByLabel("Name").fill("Share Co");
  await page.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: "Share Co" })).toBeVisible();
  const clientUrl = page.url();

  // A finished report with insights (one quotes a figure that is not in the data) and a PDF.
  const data = JSON.stringify({
    ...SNAPSHOT, client: { name: "Share Co", website: null }, warnings: ["Google 403 internal detail"],
  }).replace(/'/g, "''");
  const insights = JSON.stringify({
    summary: "A steady month for Share Co.", summary_warnings: [], model: "internal-model",
    wins: [{ text: "Sessions rose.", metric: "traffic.sessions", warnings: [] }],
    concerns: [{ text: "Revenue fell 47%.", metric: "x", warnings: ["The figure 47% is not in this report's data."] }],
    next_steps: [],
  }).replace(/'/g, "''");
  sql(`
    UPDATE tenants SET primary_color = '#c2410c', report_footer = 'Share Agency, hello@share.example'
    WHERE id = (SELECT tenant_id FROM clients WHERE name = 'Share Co' ORDER BY created_at DESC LIMIT 1);
    INSERT INTO reports (id, tenant_id, client_id, period_start, period_end, status, sections, data,
                         insights, pdf, pdf_size)
    SELECT gen_random_uuid(), tenant_id, id, '2026-03-01', '2026-03-31', 'ready',
           ARRAY['summary','audit','traffic','tasks','next_month'], '${data}'::jsonb,
           '${insights}'::jsonb, decode('255044462d312e340a', 'hex'), 9
    FROM clients WHERE name = 'Share Co' ORDER BY created_at DESC LIMIT 1`);

  await page.goto(`${clientUrl}?tab=reports`);
  await page.getByRole("button", { name: "Open the 2026-03 report" }).click();
  await expect(page.getByRole("heading", { name: "Share Co · 2026-03" })).toBeVisible();

  // Staff see every insight, with the flag on the one whose figure is not in the data.
  await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();
  await expect(page.getByText("Revenue fell 47%.")).toBeVisible();
  await expect(page.getByText(/Check before sharing/)).toBeVisible();

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download PDF" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("report-2026-03.pdf");

  await expectNoViolations(page, "the report with its share panel");
  await page.getByLabel("Link works for").selectOption("30");
  await page.getByRole("button", { name: "Create a link" }).click();
  const link = await page.getByLabel("Link", { exact: true }).inputValue();
  expect(link).toMatch(/\/r\/[\w-]{40,}$/);
  await expect(page.getByText(/shown once/)).toBeVisible();
  await expect(page.getByText(/Anyone with the link can read this report until/)).toBeVisible();

  // A visitor with no session, in a fresh browser context.
  const visitor = await browser.newContext();
  const shared = await visitor.newPage();
  const response = await shared.goto(link);
  expect(response?.status()).toBe(200);
  await expect(shared.getByRole("heading", { level: 1, name: "Share Co · 2026-03" })).toBeVisible();
  await expect(shared).toHaveTitle("Monthly report");
  await expect(shared.getByText("Sessions rose.")).toBeVisible();
  await expect(shared.getByText("A steady month for Share Co.")).toBeVisible();
  await expect(shared.getByRole("contentinfo")).toContainText("Share Agency, hello@share.example");
  const text = (await shared.locator("body").innerText()).toLowerCase();
  for (const hidden of ["revenue fell", "check before sharing", "internal detail", "marketpilot", "internal-model"]) {
    expect(text, `the public page must not show "${hidden}"`).not.toContain(hidden);
  }
  await expect(shared.locator('meta[name="robots"]')).toHaveAttribute("content", /noindex/);
  await expectNoViolations(shared, "the shared report");
  await shared.setViewportSize({ width: 360, height: 800 });
  await shared.reload();
  expect(await overflowing(shared), "these reach past the edge at 360 px").toEqual([]);

  const token = link.split("/r/")[1];
  const pdf = await shared.request.get(`/api/public/reports/${token}/pdf`);
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()["content-type"]).toBe("application/pdf");
  expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF");

  // Stopping makes the same address a plain not found.
  await page.getByRole("button", { name: "Stop sharing" }).click();
  await page.getByRole("button", { name: "Confirm stop sharing" }).click();
  await expect(page.getByText("Nobody has a link to this report.")).toBeVisible();
  // The page streams, so its HTTP status is sent before the API answers; what matters is that it
  // shows the same plain not-found page for every bad link and none of the report.
  await shared.goto(link);
  await expect(shared.getByText("This page could not be found.")).toBeVisible();
  await expect(shared.getByText("Share Co")).toHaveCount(0);
  await shared.goto(link.replace(token, "not-a-real-token"));
  await expect(shared.getByText("This page could not be found.")).toBeVisible();
  expect((await shared.request.get(`/api/public/reports/${token}/pdf`)).status()).toBe(404);
  await visitor.close();
});
