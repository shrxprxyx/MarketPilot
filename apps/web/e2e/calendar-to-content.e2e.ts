import { expect, test } from "@playwright/test";
import { expectNoViolations, registerAgency } from "./helpers";
import { startStubLlm, STUB_POST } from "./stub-llm";

test("a calendar item is written as content in one click and the draft opens", async ({ page }) => {
  const stub = await startStubLlm();
  try {
    await registerAgency(page, "calendar-content");

    // The stub model handles both the strategy and the content tasks.
    await page.goto("/settings/ai");
    const main = page.locator("main");
    await main.getByRole("button", { name: "Add connection" }).click();
    await page.getByLabel("Provider").selectOption("openai_compatible");
    await page.getByLabel("Name").fill("Stub model");
    await page.getByLabel("Base URL").fill(stub.baseUrl);
    await page.getByLabel("API key").fill("sk-stub-key-1234");
    await page.getByRole("button", { name: "Save connection" }).click();
    await expect(main.locator("li p", { hasText: "Stub model" })).toBeVisible();
    for (const task of ["strategy", "content"]) {
      await page.getByLabel(`${task} connection`).selectOption({ label: "Stub model" });
      await page.getByLabel(`${task} model`).fill("stub-model");
    }
    await page.getByRole("button", { name: "Save routing" }).click();
    await expect(page.getByRole("button", { name: "Save routing" })).toBeDisabled();

    await page.goto("/clients");
    await page.getByRole("button", { name: "New client" }).click();
    await page.getByLabel("Name").fill("Brew Co");
    await page.getByRole("button", { name: "Create client" }).click();
    await expect(page.getByRole("heading", { name: "Brew Co" })).toBeVisible();
    const panel = page.getByRole("tabpanel");

    // A strategy with its calendar.
    await page.getByRole("tab", { name: "Strategy" }).click();
    await panel.getByRole("button", { name: "Generate strategy" }).click();
    const item = panel.getByRole("button", { name: "linkedin Roastery open day" });
    await expect(item).toBeVisible();

    // Write the LinkedIn item. Email items cannot be written yet.
    await panel.getByRole("button", { name: "email Launch week" }).click();
    await expect(page.getByText("Email items can't be written here yet.")).toBeVisible();
    await page.keyboard.press("Escape");
    await item.click();
    await expect(page.getByRole("button", { name: "Write this LinkedIn post" })).toBeVisible();
    await expectNoViolations(page, "the calendar item dialog with Write this");
    await page.getByRole("button", { name: "Write this LinkedIn post" }).click();
    await expect(page.getByText(/draft ready/i)).toBeVisible();
    // The model was given the item's brief: its topic, call to action and funnel stage.
    const prompt = stub.requests.at(-1)!.messages.map((m) => m.content).join("\n");
    expect(prompt).toContain("Roastery open day");
    expect(prompt).toContain("Book a visit");
    expect(prompt).toContain("consideration");
    expect(prompt).toContain("LinkedIn: Where buyers read.");

    // The draft opens in the Content tab.
    await page.getByRole("button", { name: "Open the draft" }).click();
    await expect(page.getByRole("tab", { name: "Content" })).toHaveAttribute("aria-selected", "true");
    await expect(panel.getByRole("heading", { name: STUB_POST.title })).toBeVisible();
    await expect(panel.getByText("LinkedIn post")).toBeVisible();

    // Back on the Strategy tab the item is marked as drafted.
    await panel.getByRole("button", { name: /All content/ }).click();
    await page.getByRole("tab", { name: "Strategy" }).click();
    await expect(
      panel.getByRole("button", { name: /linkedin Roastery open day/ }),
    ).toContainText("drafted");
  } finally {
    await stub.close();
  }
});
