// Small SVG charts for the report. Every chart is paired with the same numbers as text in
// the report view, so none of them is the only way to read a value.

const W = 560;
const H = 180;
const PAD = { left: 34, right: 10, top: 10, bottom: 24 };

export function LineChart({
  points,
  label,
}: {
  points: { label: string; value: number }[];
  label: string;
}) {
  if (points.length === 0) return null;
  const top = Math.max(100, ...points.map((p) => p.value));
  const x = (i: number) =>
    PAD.left + (points.length === 1 ? 0.5 : i / (points.length - 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={label}>
      <g className="fill-muted-foreground text-[11px]">
        <text x={PAD.left - 6} y={y(top) + 4} textAnchor="end">{top}</text>
        <text x={PAD.left - 6} y={y(0) + 4} textAnchor="end">0</text>
        {points.map((p, i) => (
          <text key={p.label} x={x(i)} y={H - 6} textAnchor="middle">{p.label.slice(5)}</text>
        ))}
      </g>
      <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} className="stroke-border" />
      <polyline
        points={points.map((p, i) => `${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(" ")}
        fill="none"
        strokeWidth="2.5"
        className="stroke-primary"
      />
      {points.map((p, i) => (
        <circle key={p.label} cx={x(i)} cy={y(p.value)} r="3.5" className="fill-primary" />
      ))}
    </svg>
  );
}

export type BarRow = { label: string; current: number | null; previous: number | null };

/** Last month against this month, one pair of bars per metric, each pair scaled to itself. */
export function BarPairs({ rows, label }: { rows: BarRow[]; label: string }) {
  const rowH = 38;
  const left = 110;
  const usable = W - left - 10;
  return (
    <svg viewBox={`0 0 ${W} ${rows.length * rowH + 22}`} className="h-auto w-full" role="img" aria-label={label}>
      {rows.map((r, i) => {
        const top = Math.max(r.current ?? 0, r.previous ?? 0, 1);
        const bar = (v: number | null, dy: number, cls: string) =>
          v === null ? null : (
            <rect x={left} y={i * rowH + dy} height="11" rx="2" width={Math.max((v / top) * usable, 2)} className={cls} />
          );
        return (
          <g key={r.label}>
            <text x="0" y={i * rowH + 20} className="fill-foreground text-[12px]">{r.label}</text>
            {bar(r.previous, 6, "fill-muted-foreground/60")}
            {bar(r.current, 20, "fill-primary")}
          </g>
        );
      })}
      <g className="text-[11px]">
        <rect x={left} y={rows.length * rowH + 6} width="10" height="10" className="fill-muted-foreground/60" />
        <text x={left + 14} y={rows.length * rowH + 15} className="fill-muted-foreground">Previous month</text>
        <rect x={left + 130} y={rows.length * rowH + 6} width="10" height="10" className="fill-primary" />
        <text x={left + 144} y={rows.length * rowH + 15} className="fill-muted-foreground">This month</text>
      </g>
    </svg>
  );
}
