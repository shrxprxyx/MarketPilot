import { PROVIDERS, wordpressSchema } from "@/lib/integrations";

const good = { site_url: "https://example.com", username: "editor", application_password: "abcd efgh" };

describe("wordpressSchema", () => {
  it("accepts an https address, a username and a password", () => {
    expect(wordpressSchema.safeParse(good).success).toBe(true);
  });

  it("trims the address and username but never the password", () => {
    const parsed = wordpressSchema.parse({
      site_url: "  https://example.com ", username: " editor ", application_password: " pass ",
    });
    expect(parsed).toEqual({ site_url: "https://example.com", username: "editor", application_password: " pass " });
  });

  it.each(["http://example.com", "example.com", "ftp://example.com", "", "javascript:alert(1)"])(
    "refuses %j as the site address",
    (site_url) => {
      expect(wordpressSchema.safeParse({ ...good, site_url }).success).toBe(false);
    },
  );

  it("needs a username and a password, each said in words", () => {
    const result = wordpressSchema.safeParse({ ...good, username: "", application_password: "" });
    expect(result.success).toBe(false);
    const messages = result.error?.issues.map((i) => i.message);
    expect(messages).toContain("Username is required");
    expect(messages).toContain("Application password is required");
  });
});

describe("PROVIDERS", () => {
  it("describes WordPress with a write-only password field", () => {
    const wp = PROVIDERS.find((p) => p.provider === "wordpress");
    expect(wp?.fields.map((f) => [f.name, f.type ?? "text"])).toEqual([
      ["site_url", "text"], ["username", "text"], ["application_password", "password"],
    ]);
  });
});
