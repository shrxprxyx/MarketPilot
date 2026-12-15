import { expect, test, type Page } from "@playwright/test";
import { expectNoViolations, registerAgency, sql } from "./helpers";

const column = (page: Page, name: string) => page.getByRole("region", { name: new RegExp(`^${name}`) });

async function addCard(page: Page, title: string, priority?: string) {
  await page.getByRole("button", { name: "New card" }).click();
  await page.getByLabel("Title").fill(title);
  if (priority) await page.getByRole("dialog").getByLabel("Priority").selectOption(priority);
  await page.getByRole("button", { name: "Add card" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(column(page, "To do").getByText(title, { exact: true })).toBeVisible();
}

test("cards move by dragging and by the status select, and the board keeps its order", async ({
  page,
}) => {
  await registerAgency(page, "board");
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).click();
  await page.getByLabel("Name").fill("Board Co");
  await page.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: "Board Co" })).toBeVisible();

  await page.goto("/board");
  await expect(page.getByText(/No cards yet/)).toBeVisible();
  await addCard(page, "Alpha", "p1");
  await addCard(page, "Beta");
  await addCard(page, "Gamma");
  await expectNoViolations(page, "the board");

  // Drag Alpha onto the Doing column with the mouse, in steps so the drag really starts.
  const grip = page.getByRole("button", { name: "Move Alpha" });
  const doing = column(page, "Doing");
  await grip.scrollIntoViewIfNeeded();
  const from = (await grip.boundingBox())!;
  const to = (await doing.boundingBox())!;
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 15 });
  await page.mouse.up();
  await expect(doing.getByText("Alpha", { exact: true })).toBeVisible();
  await expect(column(page, "To do").getByText("Alpha", { exact: true })).toHaveCount(0);

  // The status select is the way to move a card without dragging.
  await page.getByLabel("Status of Beta").selectOption("review");
  await expect(column(page, "Review").getByText("Beta", { exact: true })).toBeVisible();

  // The grip can be picked up from the keyboard, and the screen reader is told.
  await page.getByRole("button", { name: "Move Gamma" }).focus();
  await page.keyboard.press("Space");
  await expect(page.getByText("Picked up Gamma.")).toBeAttached();
  // dnd-kit starts listening for keys a tick after the pick-up is announced, so an Escape sent
  // straight away can be missed on a slow runner; press it again until the drag is cancelled.
  await expect(async () => {
    await page.keyboard.press("Escape");
    await expect(page.getByText("Moving Gamma was cancelled.")).toBeAttached({ timeout: 1_000 });
  }).toPass({ timeout: 20_000 });

  // The moves were saved, not just drawn.
  await page.reload();
  await expect(column(page, "Doing").getByText("Alpha", { exact: true })).toBeVisible();
  await expect(column(page, "Review").getByText("Beta", { exact: true })).toBeVisible();
  await expect(column(page, "To do").getByText("Gamma", { exact: true })).toBeVisible();

  // Filters live in the address and survive a reload.
  await page.locator("#filter-priority").selectOption("p1");
  await expect(page).toHaveURL(/priority=p1/);
  await expect(page.getByText("Gamma", { exact: true })).toHaveCount(0);
  await expect(column(page, "Doing").getByText("Alpha", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.locator("#filter-priority")).toHaveValue("p1");
  await expect(page.getByText("Beta", { exact: true })).toHaveCount(0);

  // An opened card shows its details and saves a change.
  await column(page, "Doing").getByRole("button", { name: "Alpha", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expectNoViolations(page, "the card dialog");
  await page.getByLabel("Due date").fill("2020-01-01");
  await page.getByRole("button", { name: "Save card" }).click();
  await expect(page.getByText("Overdue · 2020-01-01")).toBeVisible();

  // A card has a conversation: typing @ offers the team, and the comment is kept as text.
  await column(page, "Doing").getByRole("button", { name: "Alpha", exact: true }).click();
  const box = page.getByLabel("Add a comment");
  await box.fill("<b>Looks good</b> @");
  const people = page.getByRole("listbox", { name: "People to mention" });
  await expect(people).toBeVisible();
  await expectNoViolations(page, "the card dialog with the mention list open");
  await page.keyboard.press("Enter");
  await expect(box).toHaveValue(/@e2e-board-.+@.+ $/);
  await page.getByRole("button", { name: "Post comment" }).click();
  const thread = page.getByRole("dialog").getByRole("list").last();
  await expect(thread.getByText("<b>Looks good</b>", { exact: false })).toBeVisible();
  await expect(thread.locator("strong")).toHaveCount(1);
  await expect(box).toHaveValue("");
  await page.reload();
  await column(page, "Doing").getByRole("button", { name: "Alpha", exact: true }).click();
  await expect(page.getByRole("dialog").getByText("<b>Looks good</b>", { exact: false })).toBeVisible();
  await expectNoViolations(page, "the card dialog with a comment");
});

test("the board fits a phone: the page does not scroll sideways, the columns do", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await registerAgency(page, "board-phone");
  await page.goto("/board");
  await expect(page.getByRole("heading", { name: "Board" })).toBeVisible();
  await page.getByRole("button", { name: "Filters" }).click();
  await expect(page.getByText("Filter the board")).toBeVisible();
  await expectNoViolations(page, "the filter sheet on a phone");
  await page.keyboard.press("Escape");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});

test("the bell shows what is unread and leads to the card", async ({ page }) => {
  const { email } = await registerAgency(page, "bell");
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).click();
  await page.getByLabel("Name").fill("Bell Co");
  await page.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: "Bell Co" })).toBeVisible();
  await page.goto("/board");
  await addCard(page, "Bell card");

  // A notice from a teammate (there is only one user here, so it is written directly).
  const task = sql("SELECT id FROM tasks WHERE title = 'Bell card' ORDER BY created_at DESC LIMIT 1");
  sql(
    `INSERT INTO notifications (id, tenant_id, user_id, type, body, task_id)
     SELECT gen_random_uuid(), m.tenant_id, u.id, 'mentioned', 'Sam mentioned you on Bell card', '${task}'
     FROM users u JOIN memberships m ON m.user_id = u.id WHERE u.email = '${email}'`,
  );
  await page.reload();
  const bell = page.getByRole("button", { name: "Notifications, 1 unread" });
  await expect(bell).toBeVisible();
  await bell.click();
  await expect(page.getByText("Sam mentioned you on Bell card")).toBeVisible();
  await expectNoViolations(page, "the notification list");

  // Following it opens that card on the board and marks the notice read.
  await page.getByRole("link", { name: /Sam mentioned you on Bell card/ }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByLabel("Title")).toHaveValue("Bell card");
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page).not.toHaveURL(/card=/);
  await expect(page.getByRole("button", { name: "Notifications", exact: true })).toBeVisible();
});
