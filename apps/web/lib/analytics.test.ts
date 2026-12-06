import { hours, percent, periodProblem, presetPeriod } from "@/lib/analytics";

const today = new Date("2026-03-15T10:00:00Z");

describe("presetPeriod", () => {
  it("this month runs from the 1st to today", () => {
    expect(presetPeriod("this-month", today)).toEqual({ from: "2026-03-01", to: "2026-03-15" });
  });

  it("last month is the whole previous month, also across a year end", () => {
    expect(presetPeriod("last-month", today)).toEqual({ from: "2026-02-01", to: "2026-02-28" });
    expect(presetPeriod("last-month", new Date("2026-01-10T00:00:00Z"))).toEqual({
      from: "2025-12-01",
      to: "2025-12-31",
    });
  });

  it("last 90 days is 90 days counting today", () => {
    expect(presetPeriod("last-90", today)).toEqual({ from: "2025-12-16", to: "2026-03-15" });
  });
});

describe("periodProblem", () => {
  it("accepts one year and refuses a day more, a reversed or an empty period", () => {
    expect(periodProblem({ from: "2025-01-01", to: "2026-01-01" })).toBeNull();
    expect(periodProblem({ from: "2025-01-01", to: "2026-01-02" })).toMatch(/at most 366/);
    expect(periodProblem({ from: "2026-02-02", to: "2026-02-01" })).toMatch(/before/);
    expect(periodProblem({ from: "", to: "2026-02-01" })).toMatch(/both/);
  });
});

describe("formats", () => {
  it("prints No data, never 0, when there was nothing to measure", () => {
    expect(percent(null)).toBe("No data");
    expect(hours(null)).toBe("No data");
    expect(percent(0)).toBe("0%");
  });

  it("rounds a share and trims whole hours", () => {
    expect(percent(0.666)).toBe("67%");
    expect(hours(24)).toBe("24 h");
    expect(hours(7.64)).toBe("7.6 h");
  });
});
