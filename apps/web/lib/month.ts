// "YYYY-MM" helpers for a strategy's month.

/** The first and last day of the month as YYYY-MM-DD, for date fields' min and max. */
export function monthBounds(month: string) {
  const [year, number] = month.split("-").map(Number);
  const last = new Date(year, number, 0).getDate();
  return { min: `${month}-01`, max: `${month}-${String(last).padStart(2, "0")}` };
}

/**
 * The month as calendar weeks starting on Monday: each entry is a day of the month (1 to
 * its length) or null for a blank cell before the 1st or after the last day.
 */
export function monthWeeks(month: string): (number | null)[][] {
  const [year, number] = month.split("-").map(Number);
  const length = new Date(year, number, 0).getDate();
  const lead = (new Date(year, number - 1, 1).getDay() + 6) % 7; // Monday = 0
  const cells: (number | null)[] = [
    ...Array<null>(lead).fill(null),
    ...Array.from({ length }, (_, i) => i + 1),
  ];
  while (cells.length % 7 !== 0) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, w) => cells.slice(w * 7, w * 7 + 7));
}
