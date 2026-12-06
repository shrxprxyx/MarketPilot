// Period presets and number formats for the analytics page. The API judges days in UTC, so the
// presets are worked out in UTC too.

export type Period = { from: string; to: string };
export type PeriodPreset = "this-month" | "last-month" | "last-90" | "custom";

const iso = (d: Date) => d.toISOString().slice(0, 10);

/** The from and to dates (inclusive, YYYY-MM-DD) a preset covers on `today`. */
export function presetPeriod(preset: Exclude<PeriodPreset, "custom">, today: Date): Period {
  const year = today.getUTCFullYear();
  const month = today.getUTCMonth();
  if (preset === "this-month") return { from: iso(new Date(Date.UTC(year, month, 1))), to: iso(today) };
  if (preset === "last-month") {
    return {
      from: iso(new Date(Date.UTC(year, month - 1, 1))),
      to: iso(new Date(Date.UTC(year, month, 0))),
    };
  }
  return { from: iso(new Date(today.getTime() - 89 * 86_400_000)), to: iso(today) };
}

/** The API refuses a period longer than this many days (inclusive of both ends). */
export const MAX_PERIOD_DAYS = 366;

/** Why a custom period cannot be asked for, or null when it can. */
export function periodProblem({ from, to }: Period): string | null {
  if (!from || !to) return "Pick both dates.";
  if (to < from) return "The end date is before the start date.";
  const days = (Date.parse(to) - Date.parse(from)) / 86_400_000 + 1;
  return days > MAX_PERIOD_DAYS ? `Pick at most ${MAX_PERIOD_DAYS} days.` : null;
}

/** A share as a whole percent; "No data" (not 0%) when there was nothing to measure. */
export function percent(value: number | null): string {
  return value === null ? "No data" : `${Math.round(value * 100)}%`;
}

export function hours(value: number | null): string {
  if (value === null) return "No data";
  return `${Number.isInteger(value) ? value : value.toFixed(1)} h`;
}
