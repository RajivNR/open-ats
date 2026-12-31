/**
 * Small, dependency-free charts for the analytics dashboard.
 *
 * They follow one set of rules, so every chart reads the same way:
 * - Thin marks (bars at most 24px, 4px rounded at the data end, square at the
 *   baseline), a 2px gap between neighbours, and hairline solid gridlines.
 * - One colour per series from a validated palette (blue, then orange), set as
 *   CSS variables with their own dark-mode steps. Emphasis charts colour the
 *   bars that matter and grey the rest.
 * - Text is never in a series colour. Values sit at the bar end, a legend
 *   appears when there are two series, and every chart has a table view, so a
 *   hover readout adds detail but never hides a number.
 */

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

/** Width of an element, kept current as it resizes, so SVG text never scales. */
function useWidth<T extends HTMLElement>(): [React.RefObject<T>, number] {
  const ref = useRef<T>(null) as React.RefObject<T>;
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry!.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

export const formatNumber = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 1 });

/** Round an axis maximum up to a clean number: 7 → 8, 43 → 50, 180 → 200. */
export function niceMax(value: number): number {
  if (value <= 0) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find((m) => m * magnitude >= value)! * magnitude;
  return step;
}

// ---------------------------------------------------------------------------
// A headline number
// ---------------------------------------------------------------------------

export function StatTile({ label, value, detail, change, trend }: {
  label: string;
  value: string;
  detail?: ReactNode;
  /** Against the previous period. `good` says whether this direction is good news. */
  change?: { text: string; direction: "up" | "down" | "flat"; good: boolean | null };
  trend?: number[];
}) {
  const tone = change?.good === null || change?.direction === "flat" ? "neutral" : change?.good ? "good" : "bad";
  return (
    <div className="stat-tile" role="group" aria-label={label}>
      <span className="stat-tile-label">{label}</span>
      <strong className="stat-tile-value">{value}</strong>
      {change && (
        <span className={`stat-tile-change ${tone}`}>
          <span aria-hidden="true">{change.direction === "up" ? "▲" : change.direction === "down" ? "▼" : "●"}</span> {change.text}
        </span>
      )}
      {detail && <span className="stat-tile-detail">{detail}</span>}
      {trend && trend.length > 1 && <Sparkline values={trend} label={`${label} by week`} />}
    </div>
  );
}

function Sparkline({ values, label }: { values: number[]; label: string }) {
  const width = 120;
  const height = 28;
  const top = Math.max(...values, 1);
  const x = (index: number) => 3 + (index * (width - 6)) / (values.length - 1);
  const y = (value: number) => height - 3 - (value / top) * (height - 6);
  const points = values.map((value, index) => `${x(index)},${y(value)}`).join(" ");
  const last = values.length - 1;
  return (
    <svg className="sparkline" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
      <polyline points={points} fill="none" className="sparkline-line" />
      <circle cx={x(last)} cy={y(values[last]!)} r={3.5} className="sparkline-dot" />
    </svg>
  );
}

// ---------------------------------------------------------------------------
// A card around a chart, with its table view
// ---------------------------------------------------------------------------

export type TableView = { columns: string[]; rows: (string | number)[][] };

export function ChartCard({ title, subtitle, table, children, wide }: {
  title: string;
  subtitle?: string;
  table: TableView;
  children: ReactNode;
  wide?: boolean;
}) {
  const [showTable, setShowTable] = useState(false);
  const headingId = useId();
  return (
    <section className={`chart-card${wide ? " wide" : ""}`} aria-labelledby={headingId}>
      <header className="chart-card-head">
        <div>
          <h3 id={headingId}>{title}</h3>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button type="button" className="link" aria-pressed={showTable} onClick={() => setShowTable((value) => !value)}>
          {showTable ? "Show chart" : "Show table"}
        </button>
      </header>
      {showTable ? (
        <div className="table-scroll">
          <table className="chart-table">
            <thead><tr>{table.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
            <tbody>{table.rows.map((row, index) => <tr key={index}>{row.map((cell, i) => <td key={i}>{typeof cell === "number" ? formatNumber(cell) : cell}</td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : children}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Horizontal bars: magnitude by category, with the value at the bar end
// ---------------------------------------------------------------------------

export type Bar = {
  label: string;
  value: number;
  /** Shown after the value, e.g. "38% of applied". */
  note?: string;
  /** Extra lines for the hover readout. */
  details?: string[];
  /** Emphasis charts: this bar is the point; others are drawn in grey. */
  emphasis?: boolean;
};

export function BarList({ bars, unit, emphasisMode = false, empty = "Nothing to show for this period." }: {
  bars: Bar[];
  unit?: (value: number) => string;
  emphasisMode?: boolean;
  empty?: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  if (!bars.length) return <p className="chart-empty">{empty}</p>;
  const top = Math.max(...bars.map((bar) => bar.value), 0) || 1;
  const show = (value: number) => (unit ? unit(value) : formatNumber(value));
  return (
    <ul className="bar-list">
      {bars.map((bar, index) => {
        const tone = !emphasisMode || bar.emphasis ? "series-1" : "muted";
        // A share of the track after room is kept for the value label, so every
        // bar stays to scale, the longest included.
        const ratio = bar.value > 0 ? Math.max(bar.value / top, 0.015) : 0;
        return (
          <li key={`${index}-${bar.label}`} className={active === index ? "active" : undefined}
            onPointerEnter={() => setActive(index)} onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(index)} onBlur={() => setActive(null)} tabIndex={0}
            aria-label={`${bar.label}: ${show(bar.value)}${bar.note ? `, ${bar.note}` : ""}`}>
            <span className="bar-label">{bar.label}</span>
            <span className="bar-track">
              <span className={`bar-fill ${tone}`} style={{ width: `calc((100% - 120px) * ${ratio})` }} />
              <span className="bar-value">{show(bar.value)}{bar.note && <span className="bar-note"> · {bar.note}</span>}</span>
            </span>
            {active === index && bar.details?.length ? (
              <span className="chart-tooltip" role="status">
                <strong>{show(bar.value)}</strong> <span>{bar.label}</span>
                {bar.details.map((line, i) => <span key={i} className="chart-tooltip-line">{line}</span>)}
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// Columns over time, one or two series on one count axis
// ---------------------------------------------------------------------------

export type Series = { name: string; values: number[] };

export function ColumnChart({ categories, series, formatCategory }: {
  categories: string[];
  series: Series[];
  formatCategory: (category: string) => string;
}) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null);
  const height = 220;
  const margin = { top: 12, right: 8, bottom: 26, left: 34 };
  const plotWidth = Math.max(width - margin.left - margin.right, 0);
  const plotHeight = height - margin.top - margin.bottom;
  const top = niceMax(Math.max(...series.flatMap((s) => s.values), 0));
  // Counts: a middle line at 2.5 would read as half a person, so it goes.
  const ticks = Number.isInteger(top / 2) ? [0, top / 2, top] : [0, top];
  const band = categories.length ? plotWidth / categories.length : 0;
  const gap = 2;
  // Bars share the band, never wider than 24px each, with air left over.
  const barWidth = Math.max(Math.min(24, (band * 0.7 - gap * (series.length - 1)) / series.length), 2);
  const groupWidth = barWidth * series.length + gap * (series.length - 1);
  const y = (value: number) => margin.top + plotHeight - (value / top) * plotHeight;
  // Label roughly every other week when it gets crowded.
  const labelEvery = Math.max(1, Math.ceil(categories.length / Math.max(Math.floor(plotWidth / 56), 1)));

  return (
    <div className="column-chart" ref={box}>
      {series.length > 1 && (
        <ul className="chart-legend">
          {/* Each series is named with its total, so no value relies on colour alone. */}
          {series.map((s, index) => (
            <li key={s.name}><span className={`legend-swatch series-${index + 1}`} />{s.name}
              <strong>{formatNumber(s.values.reduce((sum, value) => sum + value, 0))}</strong></li>
          ))}
        </ul>
      )}
      {width > 0 && (
        <svg width={width} height={height} role="group" aria-label={`${series.map((s) => s.name).join(" and ")} by week`}
          onPointerLeave={() => setActive(null)}>
          {ticks.map((tick) => (
            <g key={tick}>
              <line x1={margin.left} x2={width - margin.right} y1={y(tick)} y2={y(tick)} className={tick === 0 ? "chart-baseline" : "chart-grid"} />
              <text x={margin.left - 6} y={y(tick)} dy="0.32em" textAnchor="end" className="chart-axis">{formatNumber(tick)}</text>
            </g>
          ))}
          {categories.map((category, index) => {
            const left = margin.left + index * band + (band - groupWidth) / 2;
            return (
              <g key={category} className={active === index ? "column-group active" : "column-group"}>
                {series.map((s, si) => {
                  const value = s.values[index] ?? 0;
                  const barHeight = (value / top) * plotHeight;
                  const x = left + si * (barWidth + gap);
                  const r = Math.min(4, barWidth / 2, barHeight);
                  // Rounded at the data end, square at the baseline.
                  const path = barHeight <= 0 ? "" :
                    `M${x},${y(0)} V${y(value) + r} Q${x},${y(value)} ${x + r},${y(value)} H${x + barWidth - r} Q${x + barWidth},${y(value)} ${x + barWidth},${y(value) + r} V${y(0)} Z`;
                  return path ? <path key={s.name} d={path} className={`column series-${si + 1}`} /> : null;
                })}
                {index % labelEvery === 0 && (
                  <text x={margin.left + index * band + band / 2} y={height - 8} textAnchor="middle" className="chart-axis">
                    {formatCategory(category)}
                  </text>
                )}
                {/* The whole band is the hover target, not just the painted bar. */}
                <rect x={margin.left + index * band} y={margin.top} width={band} height={plotHeight} fill="transparent"
                  tabIndex={0} role="img" aria-label={`${formatCategory(category)}: ${series.map((s) => `${s.name} ${s.values[index] ?? 0}`).join(", ")}`}
                  onPointerEnter={() => setActive(index)} onFocus={() => setActive(index)} onBlur={() => setActive(null)} />
              </g>
            );
          })}
        </svg>
      )}
      {active !== null && width > 0 && (
        <div className="chart-tooltip floating" role="status"
          style={{ left: Math.min(Math.max(margin.left + active * band + band / 2, 70), width - 70) }}>
          <span className="chart-tooltip-title">Week of {formatCategory(categories[active]!)}</span>
          {series.map((s, index) => (
            <span key={s.name} className="chart-tooltip-line">
              <span className={`tooltip-key series-${index + 1}`} /><strong>{formatNumber(s.values[active] ?? 0)}</strong> {s.name}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
