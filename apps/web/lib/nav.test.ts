import { isActive, navFor, pageLabel } from "@/lib/nav";

const labels = (role: Parameters<typeof navFor>[0]) =>
  navFor(role).flatMap((s) => s.items.map((i) => i.label));

describe("navFor", () => {
  it("shows a member only Dashboard, Clients, Board and Analytics", () => {
    expect(labels("member")).toEqual(["Dashboard", "Clients", "Board", "Analytics"]);
  });

  it("omits the AI section entirely for a member", () => {
    expect(navFor("member").map((s) => s.label)).toEqual(["A · WORKSPACE"]);
  });

  it("adds AI models, Usage and Integrations for a manager, but not Team", () => {
    expect(labels("manager")).toEqual([
      "Dashboard",
      "Clients",
      "Board",
      "Analytics",
      "AI models",
      "Usage",
      "Integrations",
    ]);
  });

  it("shows an admin everything", () => {
    expect(labels("admin")).toEqual([
      "Dashboard",
      "Clients",
      "Board",
      "Analytics",
      "Team",
      "AI models",
      "Usage",
      "Agency",
      "Integrations",
      "Audit log",
    ]);
    expect(navFor("admin").map((s) => s.label)).toEqual([
      "A · WORKSPACE",
      "B · AI",
      "C · SETTINGS",
    ]);
  });

  it("numbers items continuously across sections", () => {
    const numbers = navFor("admin").flatMap((s) => s.items.map((i) => i.number));
    expect(numbers).toEqual(["01", "02", "03", "04", "05", "06", "07", "08", "09", "10"]);
  });

  it("numbers a manager's items 01 to 07 with no gap", () => {
    const numbers = navFor("manager").flatMap((s) => s.items.map((i) => i.number));
    expect(numbers).toEqual(["01", "02", "03", "04", "05", "06", "07"]);
  });
});

describe("isActive", () => {
  it("matches the dashboard only on the exact root path", () => {
    expect(isActive("/", "/")).toBe(true);
    expect(isActive("/", "/clients")).toBe(false);
  });

  it("matches nested routes under an item", () => {
    expect(isActive("/clients", "/clients")).toBe(true);
    expect(isActive("/clients", "/clients/123")).toBe(true);
  });

  it("does not match a sibling that merely shares a prefix", () => {
    expect(isActive("/clients", "/clients-archive")).toBe(false);
  });
});

describe("pageLabel", () => {
  it("names the page for a path, regardless of role", () => {
    expect(pageLabel("/")).toBe("Dashboard");
    expect(pageLabel("/team")).toBe("Team");
    expect(pageLabel("/settings/ai")).toBe("AI models");
    expect(pageLabel("/settings/audit-log")).toBe("Audit log");
    expect(pageLabel("/settings/integrations")).toBe("Integrations");
  });

  it("uses the parent item for nested routes", () => {
    expect(pageLabel("/clients/123")).toBe("Clients");
  });

  it("returns null for an unknown path", () => {
    expect(pageLabel("/nope")).toBeNull();
  });
});
