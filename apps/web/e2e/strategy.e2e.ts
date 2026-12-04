import { expect, test } from "@playwright/test";
import { expectNoViolations, registerAgency } from "./helpers";
import { startStubLlm, STUB_PLAN, STUB_TASKS } from "./stub-llm";

test("strategy runs on the tenant's own model with sources and cost", async ({ page }) => {
  const stub = await startStubLlm();
  try {
    await registerAgency(page, "strategy");

    // 1. Connect a model (an OpenAI-compatible stub) and route the strategy task to it.
    await page.goto("/settings/ai");
    const main = page.locator("main");
    await main.getByRole("button", { name: "Add connection" }).click();
    await page.getByLabel("Provider").selectOption("openai_compatible");
    await page.getByLabel("Name").fill("Stub model");
    await page.getByLabel("Base URL").fill(stub.baseUrl);
    await page.getByLabel("API key").fill("sk-stub-key-1234");
    await page.getByRole("button", { name: "Save connection" }).click();
    await expect(main.locator("li p", { hasText: "Stub model" })).toBeVisible();
    await page.getByLabel("strategy connection").selectOption({ label: "Stub model" });
    await page.getByLabel("strategy model").fill("stub-model");
    await page.getByRole("button", { name: "Save routing" }).click();
    await expect(page.getByRole("button", { name: "Save routing" })).toBeDisabled();

    // 2. A client with an indexed knowledge document.
    await page.goto("/clients");
    await page.getByRole("button", { name: "New client" }).click();
    await page.getByLabel("Name").fill("Brew Co");
    await page.getByLabel("Industry (optional)").fill("Specialty coffee");
    await page.getByRole("button", { name: "Create client" }).click();
    await expect(page.getByRole("heading", { name: "Brew Co" })).toBeVisible();
    const panel = page.getByRole("tabpanel");

    // Strategy with no knowledge yet: still generates, and says no documents were used.
    await page.getByRole("tab", { name: "Strategy" }).click();
    await expect(panel.getByText("No strategies yet")).toBeVisible();
    await panel.getByRole("button", { name: "Generate strategy" }).click();
    await expect(panel.getByText(STUB_PLAN.summary)).toBeVisible();
    await expect(panel.getByText("No knowledge documents were used")).toBeVisible();
    // The second stage's tasks come with the version.
    await expect(panel.getByText(STUB_TASKS.tasks[0].title)).toBeVisible();
    await expectNoViolations(page, "the Strategy tab with its tasks and calendar");
    // The third stage's calendar comes with it. Move its item with the date field, which is
    // also the keyboard way to do it.
    const calendarMonth = await page.getByLabel("Month").inputValue();
    await panel.getByRole("button", { name: "email Launch week" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expectNoViolations(page, "the calendar item dialog");
    await page.getByLabel("Publish date").fill(`${calendarMonth}-10`);
    await page.getByRole("button", { name: "Save item" }).click();
    await expect(
      panel
        .getByRole("listitem", { name: /^\w+ 10, 1 item$/ })
        .getByRole("button", { name: "email Launch week" }),
    ).toBeVisible();
    // Then drag it to another day with the mouse, in steps so the drag really starts.
    const chip = panel
      .getByRole("listitem", { name: /^\w+ 10, 1 item$/ })
      .getByRole("button", { name: "email Launch week" });
    const targetDay = panel.getByRole("listitem", { name: /^\w+ 12, 0 items$/ });
    await chip.scrollIntoViewIfNeeded();
    const from = (await chip.boundingBox())!;
    const to = (await targetDay.boundingBox())!;
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 15 });
    await page.mouse.up();
    await expect(
      panel
        .getByRole("listitem", { name: /^\w+ 12, 1 item$/ })
        .getByRole("button", { name: "email Launch week" }),
    ).toBeVisible();
    await expect(panel.getByRole("listitem", { name: /^\w+ 10, 0 items$/ })).toBeVisible();
    // The move was saved, not just drawn: it is still there after a reload.
    await page.reload();
    await page.getByRole("tab", { name: "Strategy" }).click();
    await expect(
      panel
        .getByRole("listitem", { name: /^\w+ 12, 1 item$/ })
        .getByRole("button", { name: "email Launch week" }),
    ).toBeVisible();

    // Add knowledge and wait for the worker to index it.
    await page.getByRole("tab", { name: "Knowledge" }).click();
    await page.getByLabel("Title").fill("Roasting notes");
    await page.getByLabel("Text", { exact: true }).fill(
      "Brew Co roasts specialty coffee in small batches and ships fresh beans within two days.",
    );
    await page.getByRole("button", { name: "Add text" }).click();
    await expect(panel.getByText("Ready")).toHaveCount(1, { timeout: 30_000 });

    // 3. Regenerate: a new version, with the document as a source and tokens from the model.
    await page.getByRole("tab", { name: "Strategy" }).click();
    await panel.getByRole("button", { name: "Regenerate" }).click();
    const month = await page.getByLabel("Month").inputValue();
    await expect(page.getByRole("button", { name: `${month} · v2` })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    const sources = panel.getByRole("region", { name: "Sources used" });
    await expect(sources.getByText("Roasting notes")).toBeVisible();
    await expect(sources.getByText(/ships fresh beans/)).toBeVisible();
    await expect(panel.getByText("stub-model", { exact: true })).toBeVisible();
    // The stored tokens are the whole run: three calls of 321 in and 123 out each.
    await expect(panel.getByText(/963 in/)).toBeVisible();
    await expect(panel.getByText(/369 out/)).toBeVisible();
    await expect(panel.getByText("Cost unknown", { exact: true })).toBeVisible(); // unpriced, not $0
    // The pre-flight estimate line is also shown, and says the same for an unpriced model.
    await expect(panel.getByText(/^Cost unknown for this model · about [\d,]+ tokens in$/)).toBeVisible();
    await page.screenshot({ path: "test-results/shots/strategy.png", fullPage: true });

    // The model really received the brand's knowledge and the client facts in its prompt.
    const planRequests = stub.requests.filter((r) =>
      r.messages.some((m) => m.content.includes("Write the strategy as JSON")),
    );
    const prompt = planRequests.at(-1)!.messages.map((m) => m.content).join("\n");
    expect(prompt).toContain("Specialty coffee");
    expect(prompt).toContain("ships fresh beans within two days");
    expect(prompt).toContain(month);

    // The earlier version is still there and switchable.
    await page.getByRole("button", { name: `${month} · v1` }).click();
    await expect(panel.getByText("No knowledge documents were used")).toBeVisible();

    // A reload keeps both versions (stored, not just in memory).
    await page.reload();
    await page.getByRole("tab", { name: "Strategy" }).click();
    await expect(page.getByRole("button", { name: `${month} · v2` })).toBeVisible();

    // The version's tasks go to the board in one click, and a second click adds nothing.
    await panel.getByRole("button", { name: "Push tasks to board" }).click();
    await expect(panel.getByText("1 card added to the board.")).toBeVisible();
    await panel.getByRole("button", { name: "Push tasks to board" }).click();
    await expect(panel.getByText("Every task is already on the board.")).toBeVisible();
    await panel.getByRole("link", { name: "Open the board" }).click();
    await expect(page.getByRole("heading", { name: "Board" })).toBeVisible();
    await expect(
      page.getByRole("region", { name: /^To do/ }).getByText(STUB_TASKS.tasks[0].title),
    ).toBeVisible();

    // 4. Usage recorded the calls under the strategy task.
    await page.goto("/usage");
    await expect(page.getByRole("rowheader", { name: "strategy" }).first()).toBeVisible();
    await expect(page.getByRole("rowheader", { name: "stub-model" }).first()).toBeVisible();
  } finally {
    await stub.close();
  }
});
