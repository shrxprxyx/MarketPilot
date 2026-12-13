import { expect, test, type Page } from "@playwright/test";
import { PASSWORD, registerAgency } from "./helpers";

const column = (page: Page, name: string) => page.getByRole("region", { name: new RegExp(`^${name}`) });
// Well under the 30 seconds the board would take to catch up by polling, so it can only pass
// when the change arrives over the socket.
const LIVE = { timeout: 3_000 };

test("a card changed in one window appears in the other as it happens (demo step 7)", async ({
  page: first,
  browser,
}) => {
  const { email } = await registerAgency(first, "live");
  await first.goto("/clients");
  await first.getByRole("button", { name: "New client" }).click();
  await first.getByLabel("Name").fill("Live Co");
  await first.getByRole("button", { name: "Create client" }).click();
  await expect(first.getByRole("heading", { name: "Live Co" })).toBeVisible();
  await first.goto("/board");
  await first.getByRole("button", { name: "New card" }).click();
  await first.getByLabel("Title").fill("Shared card");
  await first.getByRole("button", { name: "Add card" }).click();
  await expect(column(first, "To do").getByText("Shared card", { exact: true })).toBeVisible();

  // The second window: the same person, another browser, so nothing is shared with the first.
  const context = await browser.newContext();
  const second = await context.newPage();
  await second.goto("/login");
  await second.getByLabel("Email").fill(email);
  await second.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await second.getByRole("button", { name: "Sign in" }).click();
  await expect(second.getByText("Agency overview")).toBeVisible();
  await second.goto("/board");
  await expect(column(second, "To do").getByText("Shared card", { exact: true })).toBeVisible();
  await expect(first.getByText("Live", { exact: true })).toBeVisible();
  await expect(second.getByText("Live", { exact: true })).toBeVisible();

  // A move in the first window shows in the second without a reload.
  await first.getByLabel("Status of Shared card").selectOption("doing");
  await expect(column(second, "Doing").getByText("Shared card", { exact: true })).toBeVisible(LIVE);
  await expect(column(second, "To do").getByText("Shared card", { exact: true })).toHaveCount(0);

  // A new card, then the other way round.
  await first.getByRole("button", { name: "New card" }).click();
  await first.getByLabel("Title").fill("Second card");
  await first.getByRole("button", { name: "Add card" }).click();
  await expect(column(second, "To do").getByText("Second card", { exact: true })).toBeVisible(LIVE);
  await second.getByLabel("Status of Second card").selectOption("review");
  await expect(column(first, "Review").getByText("Second card", { exact: true })).toBeVisible(LIVE);

  await context.close();
});
