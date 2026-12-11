import type { Insight, ReportInsights } from "@/lib/reports-snapshot";

const GROUPS = [
  ["wins", "Wins"],
  ["concerns", "Concerns"],
  ["next_steps", "Next steps"],
] as const;

function Flags({ warnings }: { warnings?: string[] }) {
  if (!warnings?.length) return null;
  return (
    <span className="mt-1 block text-xs text-destructive">
      Check before sharing: {warnings.join(" ")} It is left out of the PDF and the share link.
    </span>
  );
}

function Item({ insight }: { insight: Insight }) {
  return (
    <li className="py-2 text-sm leading-6">
      {insight.text}
      <Flags warnings={insight.warnings} />
    </li>
  );
}

/** The model's written take on the month. Staff see all of it with the flags on figures that are
 * not in the report's data; a share link carries only what passed, so no flag is ever drawn there. */
export function Insights({ insights }: { insights: ReportInsights }) {
  const groups = GROUPS.filter(([key]) => insights[key].length > 0);
  if (!insights.summary && groups.length === 0) return null;
  return (
    <section aria-labelledby="report-insights" className="flex flex-col gap-4">
      <h2 id="report-insights" className="font-heading text-xl font-semibold">
        Insights
      </h2>
      {insights.summary && (
        <p className="text-sm leading-6">
          {insights.summary}
          <Flags warnings={insights.summary_warnings} />
        </p>
      )}
      {groups.map(([key, title]) => (
        <div key={key}>
          <h3 className="mb-1 text-sm font-medium">{title}</h3>
          <ul className="divide-y border-y">
            {insights[key].map((i) => <Item key={i.text} insight={i} />)}
          </ul>
        </div>
      ))}
    </section>
  );
}
