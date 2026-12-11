import { expect, test } from "@playwright/test";
import { expectNoViolations, registerAgency } from "./helpers";

test("integrations: the cards, a refused address, and nothing saved", async ({ page }) => {
  await registerAgency(page, "integrations");
  await page.getByRole("link", { name: "Integrations" }).click();
  await expect(page).toHaveURL(/\/settings\/integrations$/);
  await expect(page.getByRole("heading", { name: "Integrations" })).toBeVisible();

  const wordpress = page.getByRole("listitem", { name: "WordPress" });
  await expect(wordpress.getByText("Not connected")).toBeVisible();
  await expect(page.getByRole("listitem", { name: "Google" })).toBeVisible();
  await expectNoViolations(page, "the integrations page");

  // An internal address is refused by the real API before anything is sent or saved.
  await wordpress.getByRole("button", { name: "Connect WordPress" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Application password")).toHaveAttribute("type", "password");
  await expectNoViolations(page, "the connect dialog");
  await dialog.getByLabel("Site address").fill("https://127.0.0.1");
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
