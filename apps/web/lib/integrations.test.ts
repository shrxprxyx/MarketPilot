import { PROVIDERS, asanaSchema, trelloSchema, wordpressSchema } from "@/lib/integrations";

const good = { site_url: "https://example.com", username: "editor", application_password: "abcd efgh" };

describe("wordpressSchema", () => {
  it("accepts a web address, a username and a password", () => {
    expect(wordpressSchema.safeParse(good).success).toBe(true);
    // Plain http is for the API to refuse or allow, by how it is set up.
    expect(wordpressSchema.safeParse({ ...good, site_url: "http://localhost:8080" }).success).toBe(true);
  });

  it("trims the address and username but never the password", () => {
    const parsed = wordpressSchema.parse({
      site_url: "  https://example.com ", username: " editor ", application_password: " pass ",
    });
    expect(parsed).toEqual({ site_url: "https://example.com", username: "editor", application_password: " pass " });
  });

  it.each(["example.com", "ftp://example.com", "", "javascript:alert(1)", "//example.com"])(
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

describe("trelloSchema and asanaSchema", () => {
  it("trim a pasted key, token and personal access token", () => {
    expect(trelloSchema.parse({ api_key: " k3y ", token: " t0k " })).toEqual({ api_key: "k3y", token: "t0k" });
    expect(asanaSchema.parse({ personal_access_token: " 1/1203:abc " })).toEqual({
      personal_access_token: "1/1203:abc",
    });
  });

  it.each(["a b", "a&token=x", "a/b", ""])("refuse %j as a Trello key", (api_key) => {
    expect(trelloSchema.safeParse({ api_key, token: "t0k" }).success).toBe(false);
  });

  it.each(["a b", "a&b", ""])("refuse %j as an Asana token", (personal_access_token) => {
    expect(asanaSchema.safeParse({ personal_access_token }).success).toBe(false);
  });

  it("describe Trello and Asana with their secret fields hidden", () => {
    const fields = (p: string) => PROVIDERS.find((x) => x.provider === p)?.fields.map((f) => [f.name, f.type ?? "text"]);
    expect(fields("trello")).toEqual([["api_key", "text"], ["token", "password"]]);
    expect(fields("asana")).toEqual([["personal_access_token", "password"]]);
  });
});
