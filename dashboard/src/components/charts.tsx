"use client";

// Small SVG/HTML charts that follow the dataviz rules: one axis, thin marks, legend plus
// direct labels, a hover tooltip on every mark, and a table view for screen readers.
import { useEffect, useMemo, useRef, useState } from "react";
import { money } from "@/lib/format";
import { useFx } from "./fx";

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

function niceMax(value: number): number {
  if (value <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(value)));
  const f = value / exp;
  const step = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return step * exp;
}

export type Series = { key: string; label: string; color: string; dashed?: boolean; values: number[] };

/**
 * Line chart of USD values shown in AUD, with a crosshair tooltip that gives both currencies.
 * `labels` are the x positions (e.g. dates); `series` values are USD.
 */
export function LineChart({
  labels,
  series,
  formatLabel,
  height = 240,
  extraTooltip,
}: {
  labels: string[];
  series: Series[];
  formatLabel: (label: string) => string;
  height?: number;
  extraTooltip?: (index: number) => React.ReactNode;
}) {
  const { rate } = useFx();
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);

  const pad = { top: 12, right: 110, bottom: 26, left: 64 };
  const innerW = Math.max(10, width - pad.left - pad.right);
  const innerH = height - pad.top - pad.bottom;
  const maxAud = niceMax(Math.max(0, ...series.flatMap((s) => s.values)) * rate);
  const n = labels.length;
  const x = (i: number) => pad.left + (n <= 1 ? innerW / 2 : (i / (n - 1)) * innerW);
  const y = (usd: number) => pad.top + innerH - (usd * rate * innerH) / maxAud;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => t * maxAud);
  const xTickEvery = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(innerW / 80))));

  // Direct labels at the line ends, nudged apart when they'd overlap.
  const endLabels = useMemo(() => {
    const items = series.map((s) => ({ s, y: y(s.values[n - 1] ?? 0) }));
    items.sort((a, b) => a.y - b.y);
    for (let i = 1; i < items.length; i++) {
      if (items[i].y - items[i - 1].y < 14) items[i].y = items[i - 1].y + 14;
    }
    return items;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series, n, rate, maxAud, height]);

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - box.left;
    const i = n <= 1 ? 0 : Math.round((px / box.width) * (n - 1));
    setHover(Math.min(n - 1, Math.max(0, i)));
  }

  const path = (values: number[]) => values.map((v, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <ul className="flex flex-wrap gap-4 text-xs text-ink-2" aria-label="Legend">
          {series.map((s) => (
            <li key={s.key} className="flex items-center gap-2">
              <svg width="18" height="6" aria-hidden>
                <line x1="1" x2="17" y1="3" y2="3" stroke={s.color} strokeWidth="2" strokeLinecap="round" strokeDasharray={s.dashed ? "4 3" : undefined} />
              </svg>
              {s.label}
            </li>
          ))}
        </ul>
        <button onClick={() => setShowTable((v) => !v)} className="text-xs text-ink-3 underline-offset-2 hover:text-ink hover:underline">
          {showTable ? "Show chart" : "Show as table"}
        </button>
      </div>

      {showTable ? (
        <DataTable
          headers={["Period", ...series.map((s) => s.label)]}
          rows={labels.map((l, i) => [formatLabel(l), ...series.map((s) => `${money(s.values[i] * rate, "AUD")} (${money(s.values[i], "USD")})`)])}
        />
      ) : (
        <div ref={ref} className="relative">
          <svg width={width} height={height} role="img" aria-label={`Line chart: ${series.map((s) => s.label).join(" and ")}`}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={pad.left} x2={pad.left + innerW} y1={pad.top + innerH - (t * innerH) / maxAud} y2={pad.top + innerH - (t * innerH) / maxAud} stroke="var(--border)" strokeWidth="1" />
                <text x={pad.left - 8} y={pad.top + innerH - (t * innerH) / maxAud} dy="0.32em" textAnchor="end" className="fill-ink-3 text-[10px] tabular">
                  {money(t, "AUD")}
                </text>
              </g>
            ))}
            {labels.map((l, i) =>
              i % xTickEvery === 0 || i === n - 1 ? (
                <text key={l} x={x(i)} y={height - 6} textAnchor="middle" className="fill-ink-3 text-[10px]">
                  {formatLabel(l)}
                </text>
              ) : null,
            )}
            {series.map((s) => (
              <path key={s.key} d={path(s.values)} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s.dashed ? "5 4" : undefined} />
            ))}
            {endLabels.map(({ s, y: ly }) => (
              <text key={s.key} x={x(n - 1) + 8} y={ly} dy="0.32em" className="fill-ink-2 text-[11px]">
                {s.label}
              </text>
            ))}
            {hover !== null && (
              <g pointerEvents="none">
                <line x1={x(hover)} x2={x(hover)} y1={pad.top} y2={pad.top + innerH} stroke="var(--text-3)" strokeWidth="1" />
                {series.map((s) => (
                  <circle key={s.key} cx={x(hover)} cy={y(s.values[hover])} r="4.5" fill={s.color} stroke="var(--surface)" strokeWidth="2" />
                ))}
              </g>
            )}
            <rect x={pad.left} y={pad.top} width={innerW} height={innerH} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
          </svg>
          {hover !== null && (
            <div
              className="pointer-events-none absolute z-10 min-w-48 rounded-xl border border-line bg-surface-2 px-3 py-2 text-xs shadow-xl"
              style={{ left: Math.min(x(hover) + 12, width - 210), top: 8 }}
            >
              <div className="mb-1 font-medium text-ink">{formatLabel(labels[hover])}</div>
              {series.map((s) => (
                <div key={s.key} className="flex items-center justify-between gap-4 text-ink-2">
                  <span className="flex items-center gap-1.5">
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
                    {s.label}
                  </span>
                  <span className="tabular text-ink">
                    {money(s.values[hover] * rate, "AUD")} <span className="text-ink-3">({money(s.values[hover], "USD")})</span>
                  </span>
                </div>
              ))}
              {extraTooltip?.(hover)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export type BarRow = { key: string; label: React.ReactNode; usd: number; color?: string; detail?: React.ReactNode };

/** Horizontal bars of USD values shown in AUD (USD in brackets), largest first. */
export function BarList({ rows, emptyText = "No data yet." }: { rows: BarRow[]; emptyText?: string }) {
  const { rate } = useFx();
  const [hover, setHover] = useState<string | null>(null);
  if (rows.length === 0) return <div className="py-6 text-center text-sm text-ink-3">{emptyText}</div>;
  const max = Math.max(...rows.map((r) => r.usd), 0) || 1;
  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li
          key={r.key}
          className="relative grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 rounded-lg px-1 py-0.5 hover:bg-surface-2 sm:grid-cols-[minmax(6rem,11rem)_1fr_auto]"
          onMouseEnter={() => setHover(r.key)}
          onMouseLeave={() => setHover(null)}
        >
          <span className="truncate text-sm text-ink">{r.label}</span>
          <span className="order-last col-span-2 h-3 w-full sm:order-none sm:col-span-1">
            <span
              className="block h-3 rounded-r-[4px]"
              style={{ width: `${Math.max(0.5, (r.usd / max) * 100)}%`, background: r.color ?? "var(--accent)" }}
            />
          </span>
          <span className="text-right text-sm tabular text-ink">
            {money(r.usd * rate, "AUD")} <span className="text-xs text-ink-3">({money(r.usd, "USD")})</span>
          </span>
          {hover === r.key && r.detail && (
            <div className="pointer-events-none absolute top-full left-1/3 z-10 mt-1 min-w-56 rounded-xl border border-line bg-surface-2 px-3 py-2 text-xs text-ink-2 shadow-xl">
              {r.detail}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function DataTable({ headers, rows, align }: { headers: string[]; rows: React.ReactNode[][]; align?: ("left" | "right")[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line text-left text-xs text-ink-3">
            {headers.map((h, i) => (
              <th key={h} className={`px-2 py-2 font-medium ${(align?.[i] ?? (i === 0 ? "left" : "right")) === "right" ? "text-right" : ""}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, ri) => (
            <tr key={ri} className="border-b border-line/50 last:border-0 hover:bg-surface-2">
              {row.map((cell, ci) => (
                <td key={ci} className={`px-2 py-2 tabular ${(align?.[ci] ?? (ci === 0 ? "left" : "right")) === "right" ? "text-right" : ""}`}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
