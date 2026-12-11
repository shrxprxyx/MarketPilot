import { expect, test } from "@playwright/test";
import { expectNoViolations, registerAgency, sql } from "./helpers";
import { startStubWordPress } from "./stub-wordpress";

test("integrations: the cards, a refused address, and nothing saved", async ({ page }) => {
  await registerAgency(page, "integrations");
  await page.getByRole("link", { name: "Integrations" }).click();
  await expect(page).toHaveURL(/\/settings\/integrations$/);
  await expect(page.getByRole("heading", { name: "Integrations" })).toBeVisible();

  const wordpress = page.getByRole("listitem", { name: "WordPress" });
  await expect(wordpress.getByText("Not connected")).toBeVisible();
  await expect(page.getByRole("listitem", { name: "Google" })).toBeVisible();
  await expectNoViolations(page, "the integrations page");

  // A link-local address (cloud metadata) is refused by the real API whatever the local setup
  // allows, before anything is sent or saved.
  await wordpress.getByRole("button", { name: "Connect WordPress" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Application password")).toHaveAttribute("type", "password");
  await expectNoViolations(page, "the connect dialog");
  await dialog.getByLabel("Site address").fill("https://169.254.169.254");
  await dialog.getByLabel("Username").fill("editor");
  await dialog.getByLabel("Application password").fill("abcd efgh ijkl");
  await dialog.getByRole("button", { name: "Connect WordPress" }).click();
  await expect(dialog.getByText(/That address is not allowed/)).toBeVisible();
  await expect(dialog.getByText("abcd efgh ijkl")).toHaveCount(0); // the secret is never echoed

  // Closing clears the form, and the card still says not connected.
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(wordpress.getByText("Not connected")).toBeVisible();
  await wordpress.getByRole("button", { name: "Connect WordPress" }).click();
  await expect(page.getByRole("dialog").getByLabel("Application password")).toHaveValue("");
  await page.keyboard.press("Escape");

  // On a phone the page does not scroll sideways.
  await page.setViewportSize({ width: 360, height: 800 });
  await page.reload();
  await expect(page.getByRole("heading", { name: "Integrations" })).toBeVisible();
  const sideways = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(sideways, "the page scrolls sideways at 360 px").toBe(false);
  await expectNoViolations(page, "the integrations page at 360 px");
});

test("wordpress: connect, send an approved post as a draft, then live, and disconnect", async ({
  page,
}) => {
  const stub = await startStubWordPress("editor", "abcd efgh ijkl");
  try {
    await registerAgency(page, "wordpress");
    await page.goto("/settings/integrations");
    const wordpress = page.getByRole("listitem", { name: "WordPress" });
    await wordpress.getByRole("button", { name: "Connect WordPress" }).click();
    const connect = page.getByRole("dialog");
    await connect.getByLabel("Site address").fill(stub.origin);
    await connect.getByLabel("Username").fill("editor");
    await connect.getByLabel("Application password").fill("abcd efgh ijkl");
    await connect.getByRole("button", { name: "Connect WordPress" }).click();
    await expect(wordpress.getByText("Connected", { exact: true })).toBeVisible();
    await expect(wordpress.getByText(stub.origin.replace("http://", ""))).toBeVisible();
    await wordpress.getByRole("button", { name: "Test WordPress" }).click();
    await expect(page.getByText("WordPress is working")).toBeVisible();

    // A client with an approved blog post, as the review steps would have left it.
    await page.goto("/clients");
    await page.getByRole("button", { name: "New client" }).click();
    await page.getByLabel("Name").fill("WP Co");
    await page.getByRole("button", { name: "Create client" }).click();
    await expect(page.getByRole("heading", { name: "WP Co" })).toBeVisible();
    sql(`
      WITH piece AS (
        INSERT INTO content_pieces (id, tenant_id, client_id, type, title, status, target_keyword,
                                    sources, provider, model_used, tokens_in, tokens_out)
        SELECT gen_random_uuid(), tenant_id, id, 'blog', 'Cold brew at home', 'approved',
               'cold brew', '[]'::jsonb, 'openai', 'gpt-4o-mini', 1, 1
        FROM clients WHERE name = 'WP Co' ORDER BY created_at DESC LIMIT 1
        RETURNING id, tenant_id)
      INSERT INTO content_variations (id, tenant_id, content_piece_id, label, body, meta, is_selected)
      SELECT gen_random_uuid(), tenant_id, id, 'A',
             E'## Steep it\\n\\nTwelve hours <script>alert(1)</script> in the fridge.',
             '{"meta_description": "Steep it twelve hours."}'::jsonb, true
      FROM piece`);
    await page.reload();
    await page.getByRole("tab", { name: "Content" }).click();
    const panel = page.getByRole("tabpanel");
    await panel.getByRole("button", { name: "Cold brew at home" }).click();

    // First a draft, in the News category.
    await panel.getByRole("button", { name: /Publish/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("radio", { name: "WordPress", exact: true })).toBeChecked();
    await dialog.getByRole("checkbox", { name: "News" }).check();
    await expectNoViolations(page, "the publish dialog");
    await dialog.getByRole("button", { name: "Save draft in WordPress" }).click();
    await expect(dialog.getByText("Draft saved in WordPress")).toBeVisible();
    await expect(dialog.getByRole("link", { name: "Open it in WordPress" })).toBeVisible();
    await dialog.getByRole("button", { name: "Done" }).click();
    await expect(panel.getByText(/Saved as a draft in WordPress/)).toBeVisible();
    expect(stub.posts).toHaveLength(1);
    expect(stub.posts[0]).toMatchObject({
      status: "draft", categories: [1], excerpt: "Steep it twelve hours.",
      slug: expect.stringMatching(/^cold-brew-at-home-[0-9a-f]{8}$/),
    });
    expect(stub.posts[0].content).toContain("<h2>Steep it</h2>");
    expect(stub.posts[0].content).not.toContain("<script");

    // Then live: the same post is rewritten, not duplicated.
    await panel.getByRole("button", { name: /Publish/ }).click();
    await dialog.getByRole("radio", { name: "Publish now" }).check();
    await dialog.getByRole("button", { name: "Publish to WordPress" }).click();
    await expect(dialog.getByText("Published to WordPress")).toBeVisible();
    await dialog.getByRole("button", { name: "Done" }).click();
    await expect(panel.getByRole("link", { name: new RegExp(stub.origin) })).toBeVisible();
    expect(stub.posts).toHaveLength(1);
    expect(stub.posts[0].status).toBe("publish");
    await expectNoViolations(page, "the published piece");

    // Disconnecting removes the connection.
    await page.goto("/settings/integrations");
    await wordpress.getByRole("button", { name: "Disconnect WordPress" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Disconnect WordPress" }).click();
    await expect(wordpress.getByText("Not connected")).toBeVisible();
  } finally {
    await stub.stop();
  }
});
