"use client";

import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { percent } from "@/lib/analytics";
import { useProgress, type BurndownPoint } from "@/lib/queries/analytics";

const RING_RADIUS = 40;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

/** A share as a ring with the number printed inside it, so colour is never the only signal. */
function Ring({ value }: { value: number | null }) {
  return (
    <svg viewBox="0 0 100 100" className="size-28 shrink-0" role="img" aria-label={`Completion ${percent(value)}`}>
      <circle cx="50" cy="50" r={RING_RADIUS} fill="none" strokeWidth="10" className="stroke-muted" />
      {value !== null && (
        <circle
          cx="50"
          cy="50"
          r={RING_RADIUS}
          fill="none"
          strokeWidth="10"
          strokeLinecap="round"
          strokeDasharray={`${value * RING_LENGTH} ${RING_LENGTH}`}
          transform="rotate(-90 50 50)"
          className="stroke-primary"
        />
      )}
      <text x="50" y="55" textAnchor="middle" className="fill-foreground text-[15px] font-semibold">
        {percent(value)}
      </text>
    </svg>
  );
}

const W = 600;
const H = 200;
const PAD = { left: 32, right: 8, top: 8, bottom: 22 };

function Burndown({ points }: { points: BurndownPoint[] }) {
  const top = Math.max(1, ...points.map((p) => Math.max(p.remaining_cards, p.ideal_cards)));
  const x = (i: number) => PAD.left + (i / Math.max(points.length - 1, 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);
  const line = (pick: (p: BurndownPoint) => number) =>
    points.map((p, i) => `${x(i).toFixed(1)},${y(pick(p)).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-auto w-full"
      role="img"
      aria-label={`Burndown: ${last.remaining_cards} cards remaining on ${last.day}`}
    >
      <g className="fill-muted-foreground text-[11px]">
        <text x={PAD.left - 6} y={y(top) + 4} textAnchor="end">{Math.round(top)}</text>
        <text x={PAD.left - 6} y={y(0) + 4} textAnchor="end">0</text>
        <text x={x(0)} y={H - 4}>{points[0].day.slice(8)}</text>
        <text x={x(points.length - 1)} y={H - 4} textAnchor="end">{last.day.slice(8)}</text>
      </g>
      <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} className="stroke-border" />
      <polyline points={line((p) => p.ideal_cards)} fill="none" strokeWidth="2" strokeDasharray="6 5" className="stroke-muted-foreground" />
      <polyline points={line((p) => p.remaining_cards)} fill="none" strokeWidth="2.5" className="stroke-primary" />
    </svg>
  );
}

export function ProgressCard({ clientId, month }: { clientId: string; month: string }) {
  const progress = useProgress(clientId, month);

  if (progress.isLoading) return <Skeleton data-testid="progress-skeleton" className="h-56 w-full" />;
  if (progress.error instanceof ApiError && progress.error.status === 404) {
    return (
      <p className="border-y py-6 text-sm text-muted-foreground">
        No strategy with cards for this client in {month}. Approve a strategy and push its tasks to the board.
      </p>
    );
  }
  if (progress.isError || !progress.data) {
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the progress.</p>;
  }

  const p = progress.data;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center gap-6">
        <Ring value={p.completion_percent} />
        <dl className="grid grid-cols-2 gap-x-8 gap-y-1 text-sm">
          <dt className="text-muted-foreground">Cards done</dt>
          <dd>{p.by_status.done} of {p.cards}</dd>
          <dt className="text-muted-foreground">Hours done</dt>
          <dd>{percent(p.completion_hours_percent)}</dd>
          <dt className="text-muted-foreground">To do, doing, review</dt>
          <dd>{p.by_status.todo}, {p.by_status.doing}, {p.by_status.review}</dd>
          <dt className="text-muted-foreground">Strategy</dt>
          <dd className="capitalize">{p.strategy_status}</dd>
        </dl>
      </div>
      <div>
        <h3 className="mb-2 text-sm font-medium">Burndown</h3>
        <Burndown points={p.burndown} />
        <p className="mt-1 text-xs text-muted-foreground">
          Solid line: cards still open each day. Dashed line: the even pace to finish by month end.
        </p>
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer">Show the numbers</summary>
          <div className="mt-2 max-h-64 overflow-auto" role="region" aria-label="Burndown numbers" tabIndex={0}>
            <table className="w-full border-collapse text-left tabular-nums">
              <caption className="sr-only">Cards remaining each day of {p.month}</caption>
              <thead>
                <tr className="border-b text-xs text-muted-foreground">
                  <th scope="col" className="px-2 py-1 font-normal">Day</th>
                  <th scope="col" className="px-2 py-1 font-normal">Open cards</th>
                  <th scope="col" className="px-2 py-1 font-normal">Open hours</th>
                  <th scope="col" className="px-2 py-1 font-normal">Even pace</th>
                </tr>
              </thead>
              <tbody>
                {p.burndown.map((d) => (
                  <tr key={d.day} className="border-b">
                    <th scope="row" className="px-2 py-1 font-normal">{d.day}</th>
                    <td className="px-2 py-1">{d.remaining_cards}</td>
                    <td className="px-2 py-1">{d.remaining_hours}</td>
                    <td className="px-2 py-1">{d.ideal_cards}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    </div>
  );
}
