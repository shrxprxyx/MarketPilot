import { expect, test } from "@playwright/test";
import { registerAgency } from "./helpers";
import { startStubLlm, STUB_BLOG, STUB_POST } from "./stub-llm";

test("content: a social post and a blog post are written on the tenant's own model", async ({
  page,
}) => {
  const stub = await startStubLlm();
  try {
    await registerAgency(page, "content");

    // Connect the stub model and route the content task to it.
    await page.goto("/settings/ai");
    const main = page.locator("main");
    await main.getByRole("button", { name: "Add connection" }).click();
    await page.getByLabel("Provider").selectOption("openai_compatible");
    await page.getByLabel("Name").fill("Stub model");
    await page.getByLabel("Base URL").fill(stub.baseUrl);
    await page.getByLabel("API key").fill("sk-stub-key-1234");
    await page.getByRole("button", { name: "Save connection" }).click();
    await expect(main.locator("li p", { hasText: "Stub model" })).toBeVisible();
    await page.getByLabel("content connection").selectOption({ label: "Stub model" });
    await page.getByLabel("content model").fill("stub-model");
    await page.getByRole("button", { name: "Save routing" }).click();
    await expect(page.getByRole("button", { name: "Save routing" })).toBeDisabled();

    await page.goto("/clients");
    await page.getByRole("button", { name: "New client" }).click();
    await page.getByLabel("Name").fill("Brew Co");
    await page.getByRole("button", { name: "Create client" }).click();
    await expect(page.getByRole("heading", { name: "Brew Co" })).toBeVisible();
    await page.getByRole("tab", { name: "Content" }).click();
    const panel = page.getByRole("tabpanel");
    await expect(panel.getByText("No content yet")).toBeVisible();

    // The form refuses an empty request without calling the model.
    await panel.getByRole("button", { name: "Write it" }).click();
    await expect(panel.getByText("Say what it is about")).toBeVisible();
    expect(stub.requests).toHaveLength(0);

    // A LinkedIn post: one model call, and it appears in the list as a draft.
    await panel.getByLabel("Topic").fill("Launch day");
    await panel.getByLabel("Target keyword").fill("coffee");
    await panel.getByRole("button", { name: "Write it" }).click();
    const first = panel.getByRole("listitem").filter({ hasText: STUB_POST.title });
    await expect(first).toBeVisible();
    await expect(first.getByText("LinkedIn post")).toBeVisible();
    await expect(first.getByText("Draft")).toBeVisible();
    await expect(first.getByText("keyword: coffee")).toBeVisible();
    expect(stub.requests).toHaveLength(1);
    await expect(panel.getByLabel("Topic")).toHaveValue(""); // ready for the next one

    // A blog post: two model calls, an outline and then the draft.
    await panel.getByLabel("Type", { exact: true }).selectOption("blog");
    await expect(panel.getByLabel("Platform")).toHaveCount(0);
    await panel.getByLabel("Topic").fill("Cold brew at home");
    await panel.getByLabel("Target keyword").fill("cold brew");
    await panel.getByRole("button", { name: "Write it" }).click();
    const blog = panel.getByRole("listitem").filter({ hasText: STUB_BLOG.title });
    await expect(blog.getByText("Blog post")).toBeVisible();
    expect(stub.requests).toHaveLength(3);
    const prompts = stub.requests.map((r) => r.messages.map((m) => m.content).join("\n"));
    expect(prompts[1]).toContain("Write an outline for a blog post");
    expect(prompts[2]).toContain("Write the blog post from the outline");

    // The list can be filtered, and a reload keeps what was written.
    await panel.getByLabel("Filter by type").selectOption("blog");
    await expect(panel.getByRole("listitem")).toHaveCount(1);
    await panel.getByLabel("Filter by status").selectOption("approved");
    await expect(panel.getByText("Nothing matches those filters")).toBeVisible();
    await page.reload();
    await page.getByRole("tab", { name: "Content" }).click();
    await expect(panel.getByRole("listitem")).toHaveCount(2);
  } finally {
    await stub.close();
  }
});
