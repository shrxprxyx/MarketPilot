import { expect, test, type Page } from "@playwright/test";
import { expectNoViolations, registerAgency } from "./helpers";
import { startStubLlm, STUB_BLOG, STUB_SUGGESTIONS, STUB_VARIANT } from "./stub-llm";

/**
 * What makes the page scroll sideways: the elements that reach past the right edge of the screen
 * and are not inside a box that scrolls on its own. Empty when the page fits.
 */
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

test("content: scores with reasons, SEO suggestions and variations, also on a phone", async ({
  page,
}) => {
  const stub = await startStubLlm();
  try {
    await registerAgency(page, "scores");

    // The stub model answers the content task (writing) and the analysis task (SEO proposals).
    await page.goto("/settings/ai");
    const main = page.locator("main");
    await main.getByRole("button", { name: "Add connection" }).click();
    await page.getByLabel("Provider").selectOption("openai_compatible");
    await page.getByLabel("Name").fill("Stub model");
    await page.getByLabel("Base URL").fill(stub.baseUrl);
    await page.getByLabel("API key").fill("sk-stub-key-1234");
    await page.getByRole("button", { name: "Save connection" }).click();
    await expect(main.locator("li p", { hasText: "Stub model" })).toBeVisible();
    for (const task of ["content", "analysis"]) {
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
    await page.getByRole("tab", { name: "Content" }).click();
    const panel = page.getByRole("tabpanel");

    // A blog post, then open it.
    await panel.getByLabel("Type", { exact: true }).selectOption("blog");
    await panel.getByLabel("Topic").fill("Cold brew at home");
    await panel.getByLabel("Target keyword").fill("cold brew");
    await panel.getByRole("button", { name: "Write it" }).click();
    await panel.getByRole("button", { name: STUB_BLOG.title }).click();

    // Not scored yet: the panel says so instead of showing a bare number.
    const scores = panel.getByRole("region", { name: "Scores" });
    await expect(scores.getByText("This piece has not been checked yet.")).toBeVisible();

    // Checking gives the score with a reason for every check, and the proposals.
    await scores.getByRole("button", { name: "Check SEO" }).click();
    await expect(scores.getByText("Keyword in the title")).toBeVisible();
    await expect(scores.getByText("The keyword is in the title.")).toBeVisible();
    await expect(scores.getByText(/The title is 17 characters/)).toBeVisible();
    await expect(scores.getByText(/\d+ \/ 100/).first()).toBeVisible();
    const suggestions = panel.getByRole("region", { name: "SEO suggestions" });
    await expect(suggestions.getByText(STUB_SUGGESTIONS.titles[0])).toBeVisible();
    await expectNoViolations(page, "the scores and SEO suggestions");

    // One click applies a title, and the score is worked out again for it.
    await suggestions.getByRole("button", { name: "Use this title" }).click();
    await expect(panel.getByRole("heading", { name: STUB_SUGGESTIONS.titles[0] })).toBeVisible();
    await expect(scores.getByText(/The title is 32 characters/)).toBeVisible();

    // Variations: two more are written, one is chosen as the winner, results are typed in.
    const variations = panel.getByRole("region", { name: "Variations" });
    await variations.getByLabel("How many more").selectOption("2");
    await variations.getByRole("button", { name: "Write variations" }).click();
    await expect(variations.getByRole("heading", { name: "Variation C" })).toBeVisible();
    await expect(variations.getByText("Differs in its hook")).toBeVisible();
    await expect(variations.getByText(STUB_VARIANT.title).first()).toBeVisible();
    const cardC = variations.getByRole("listitem").filter({
      has: page.getByRole("heading", { name: "Variation C" }),
    });
    await cardC.getByRole("button", { name: "Mark winner" }).click();
    await expect(cardC.getByText("Current text", { exact: true })).toBeVisible();
    await expect(variations.getByText("Current text", { exact: true })).toHaveCount(1);
    await variations.getByLabel("Results for B").fill("12 clicks");
    await variations.getByRole("button", { name: "Save results" }).nth(1).click();
    await expect(page.getByText("Results for B saved.")).toBeVisible();
    await expectNoViolations(page, "the variations");

    // It all holds after a reload, and the layout fits a 360 px phone without sideways scroll.
    await page.reload();
    await page.getByRole("tab", { name: "Content" }).click();
    await panel.getByRole("button", { name: STUB_SUGGESTIONS.titles[0] }).click();
    await expect(variations.getByLabel("Results for B")).toHaveValue("12 clicks");
    await page.setViewportSize({ width: 360, height: 800 });
    await expect(variations.getByRole("heading", { name: "Variation C" })).toBeVisible();
    expect(await overflowing(page), "these reach past the edge at 360 px").toEqual([]);
    await expectNoViolations(page, "the piece at 360 px");
  } finally {
    await stub.close();
  }
});
