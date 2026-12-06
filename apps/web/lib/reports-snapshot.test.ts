import { describeChange, formatValue, type Delta } from "@/lib/reports-snapshot";

const d = (current: number | null, previous: number | null, delta: number | null, pct: number | null): Delta => ({
  current, previous, delta, delta_pct: pct,
});

describe("describeChange", () => {
  it("writes a rise as a signed percent with the old value", () => {
    expect(describeChange(d(1820, 1620, 200, 12.3), "count")).toEqual({
      text: "+12.3% (was 1,620)", direction: "up", good: true,
    });
  });

  it("writes a fall with a minus sign and calls it bad, unless lower is better", () => {
    expect(describeChange(d(50, 100, -50, -50), "count")).toMatchObject({
      text: "−50% (was 100)", direction: "down", good: false,
    });
    expect(describeChange(d(10, 14, -4, -28.6), "count", true)).toMatchObject({
      direction: "down", good: true,
    });
  });

  it("falls back to the plain difference when the previous month was 0", () => {
    expect(describeChange(d(3, 0, 3, null), "count").text).toBe("+3 (was 0)");
  });

  it("measures a rate or a share in points, not in percent of a percent", () => {
    expect(describeChange(d(7.5, 5, 2.5, 50), "rate").text).toBe("+2.5 pts (was 5%)");
    expect(describeChange(d(0.5, 0.25, 0.25, 100), "share").text).toBe("+25 pts (was 25%)");
  });

  it("says No change and No data instead of inventing a direction", () => {
    expect(describeChange(d(4, 4, 0, 0), "count")).toEqual({
      text: "No change (was 4)", direction: "flat", good: null,
    });
    expect(describeChange(d(4, null, null, null), "count")).toEqual({
      text: "No data", direction: "none", good: null,
    });
  });
});

describe("formatValue", () => {
  it("formats each kind and never turns a missing value into 0", () => {
    expect(formatValue(null, "count")).toBe("No data");
    expect(formatValue(1820, "count")).toBe("1,820");
    expect(formatValue(7.5, "rate")).toBe("7.5%");
    expect(formatValue(0.5, "share")).toBe("50%");
    expect(formatValue(24, "hours")).toBe("24 h");
  });
});
