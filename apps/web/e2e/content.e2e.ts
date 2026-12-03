import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { expectNoViolations, registerAgency } from "./helpers";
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
    await expectNoViolations(page, "the Content tab");

    // Open the post. The model's hostile markup is only text in the editor.
    await panel.getByRole("button", { name: STUB_POST.title }).click();
    await expect(panel.getByRole("heading", { name: STUB_POST.title })).toBeVisible();
    await expect(panel.getByLabel("Text")).toHaveValue(STUB_POST.body);
    await expectNoViolations(page, "a piece in the editor");

    // Edit and save.
    await panel.getByLabel("Title").fill("Launch day post");
    await panel.getByRole("button", { name: "Save changes" }).click();
    await expect(panel.getByRole("heading", { name: "Launch day post" })).toBeVisible();

    // The preview is the server's sanitised page in a frame that can run nothing.
    await panel.getByRole("button", { name: "Preview" }).click();
    await expect(panel.locator("iframe")).toHaveAttribute("sandbox", "");
    const inner = panel.frameLocator("iframe");
    await expect(inner.locator("body")).toContainText("Come and taste the difference");
    await expectNoViolations(page, "a piece's preview");
    await expect(inner.locator("script, [onerror]")).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as { pwned?: number }).pwned)).toBeUndefined();

    // Review: submit, approve, then publish with an address (an admin can do every step).
    await panel.getByRole("button", { name: "Submit for review" }).click();
    await expect(panel.getByText("In review")).toBeVisible();
    await expect(panel.getByLabel("Text")).toBeEditable(); // a manager can still edit it
    await panel.getByRole("button", { name: "Approve" }).click();
    await expect(panel.getByText("Approved", { exact: true })).toBeVisible();
    await panel.getByRole("button", { name: /Publish/ }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expectNoViolations(page, "the publish dialog");
    await page.getByLabel("Address (optional)").fill("not a web address");
    await page.getByRole("button", { name: "Mark as published" }).click();
    await expect(page.getByText(/starting with http/i)).toBeVisible(); // refused before the API
    await page.getByLabel("Address (optional)").fill("https://example.com/launch");
    await page.getByRole("button", { name: "Mark as published" }).click();
    await expect(panel.getByRole("link", { name: "https://example.com/launch" })).toBeVisible();
    await expect(panel.getByLabel("Text")).not.toBeEditable(); // published is final

    // Export: Markdown with front matter, and HTML with nothing dangerous in it.
    const markdown = page.waitForEvent("download");
    await panel.getByRole("button", { name: "Markdown" }).click();
    const mdFile = await markdown;
    expect(mdFile.suggestedFilename()).toBe("launch-day-post.md");
    expect(readFileSync(await mdFile.path(), "utf8")).toContain('title: "Launch day post"');
    const html = page.waitForEvent("download");
    await panel.getByRole("button", { name: "HTML" }).click();
    const htmlFile = await html;
    expect(htmlFile.suggestedFilename()).toBe("launch-day-post.html");
    const page_ = readFileSync(await htmlFile.path(), "utf8").toLowerCase();
    expect(page_).toContain("come and taste the difference");
    for (const bad of ["<script", "onerror", "window.top"]) expect(page_).not.toContain(bad);

    // Back in the list, the piece shows as published under its new title.
    await panel.getByRole("button", { name: /All content/ }).click();
    const done = panel.getByRole("listitem").filter({ hasText: "Launch day post" });
    await expect(done.getByText("Published")).toBeVisible();
  } finally {
    await stub.close();
  }
});
