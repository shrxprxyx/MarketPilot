import { monthBounds, monthWeeks } from "@/lib/month";

describe("monthBounds", () => {
  it.each([
    ["2026-12", "2026-12-31"],
    ["2026-04", "2026-04-30"],
    ["2026-02", "2026-02-28"],
    ["2028-02", "2028-02-29"], // leap year
  ])("%s ends on %s", (month, last) => {
    expect(monthBounds(month)).toEqual({ min: `${month}-01`, max: last });
  });
});

describe("monthWeeks", () => {
  it("starts weeks on Monday, with blanks before the 1st and after the last day", () => {
    const weeks = monthWeeks("2026-12"); // 1 December 2026 is a Tuesday
    expect(weeks).toHaveLength(5);
    expect(weeks[0]).toEqual([null, 1, 2, 3, 4, 5, 6]);
    expect(weeks[4]).toEqual([28, 29, 30, 31, null, null, null]);
  });

  it("has no blanks when the month fills whole weeks", () => {
    const weeks = monthWeeks("2027-02"); // starts on a Monday and has 28 days
    expect(weeks).toHaveLength(4);
    expect(weeks.flat().every((d) => d !== null)).toBe(true);
  });

  it("holds every day of the month exactly once, in order", () => {
    for (const month of ["2026-02", "2028-02", "2026-04", "2026-12"]) {
      const days = monthWeeks(month).flat().filter((d) => d !== null);
      const [year, number] = month.split("-").map(Number);
      expect(days).toEqual(
        Array.from({ length: new Date(year, number, 0).getDate() }, (_, i) => i + 1),
      );
    }
  });
});
