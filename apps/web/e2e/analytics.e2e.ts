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

test("analytics: team numbers and strategy progress, accessible and on a phone", async ({
  page,
}) => {
  await registerAgency(page, "analytics");
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).click();
  await page.getByLabel("Name").fill("Stats Co");
  await page.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: "Stats Co" })).toBeVisible();

  // Two cards; one finished, so the numbers have something to show.
  await page.goto("/board");
  for (const title of ["Finished", "Waiting"]) {
    await page.getByRole("button", { name: "New card" }).click();
    await page.getByLabel("Title").fill(title);
    await page.getByRole("button", { name: "Add card" }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(title, { exact: true })).toBeVisible();
  }
  await page.getByLabel("Status of Finished").selectOption("done");
  await expect(page.getByRole("region", { name: /^Done/ }).getByText("Finished")).toBeVisible();

  await page.goto("/analytics");
  await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible();
  const row = page.getByRole("row", { name: /Unassigned/ });
  await expect(row).toContainText("1"); // completed
  await expect(row).toContainText("No data"); // no due date, so no on-time share
  await expect(page.getByText("1 card · 0 h")).toBeVisible(); // the open card, as text
  await expectNoViolations(page, "analytics");

  // A custom period over a year is explained, not sent.
  await page.getByLabel("Period").selectOption("custom");
  await page.getByLabel("From").fill("2020-01-01");
  await expect(page.getByText("Pick at most 366 days.")).toBeVisible();
  await expectNoViolations(page, "analytics with a period error");
  await page.getByLabel("Period").selectOption("this-month");

  // Progress: with a client picked, a month without a strategy says so.
  await page.getByLabel("Client", { exact: true }).selectOption({ label: "Stats Co" });
  await expect(page.getByText(/No strategy with cards for this client/)).toBeVisible();
  await expectNoViolations(page, "analytics with a client");

  // Progress with a strategy: an approved one with the finished card pushed to it.
  const month = new Date().toISOString().slice(0, 7);
  sql(`
    WITH s AS (
      INSERT INTO strategies (id, tenant_id, client_id, month, version, status, plan, provider,
                              model_used, sources, tokens_in, tokens_out, created_at, updated_at)
      SELECT gen_random_uuid(), tenant_id, id, '${month}', 1, 'approved', '{}', 'stub',
             'stub', '[]', 0, 0, now(), now()
      FROM clients WHERE id = (SELECT id FROM clients WHERE name = 'Stats Co'
                               ORDER BY created_at DESC LIMIT 1)
      RETURNING id, client_id
    )
    UPDATE tasks SET strategy_id = (SELECT id FROM s) WHERE client_id = (SELECT client_id FROM s)`);
  await page.reload();
  await page.getByLabel("Client", { exact: true }).selectOption({ label: "Stats Co" });
  await expect(page.getByRole("img", { name: "Completion 50%" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Burndown: 1 cards remaining/ })).toBeVisible();
  await page.getByText("Show the numbers").click();
  await expect(page.getByRole("table", { name: /Cards remaining each day/ })).toBeVisible();
  await expectNoViolations(page, "analytics with a progress card");

  // On a phone the page does not scroll sideways; only the tables may.
  await page.setViewportSize({ width: 360, height: 800 });
  await page.reload();
  await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible();
  await expect(page.getByRole("row", { name: /Unassigned/ })).toBeVisible();
  await page.getByLabel("Client", { exact: true }).selectOption({ label: "Stats Co" });
  await expect(page.getByRole("img", { name: "Completion 50%" })).toBeVisible();
  expect(await overflowing(page), "these reach past the edge at 360 px").toEqual([]);
  await expectNoViolations(page, "analytics at 360 px");
});
