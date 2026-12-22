import { useState } from "react";

export interface Point { x: Date; y: number; id: string; label?: string }
export interface Series { name: string; points: Point[] }

// Distinguishable, colour-blind-friendly palette (Okabe–Ito).
export const PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"];

interface Props {
  series: Series[];
  width?: number;
  height?: number;
  yLabel?: string;
  onPointClick?: (p: Point, s: Series) => void;
}

function niceTicks(min: number, max: number, count = 5): number[] {
  if (min === max) return [min];
  const step0 = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) ?? step0;
  const out: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(Number(v.toFixed(6)));
  return out;
}

/** Small dependency-free SVG line chart. Each point is clickable (to trace its provenance). */
export default function LineChart({ series, width = 960, height = 260, yLabel, onPointClick }: Props) {
  const [hover, setHover] = useState<{ p: Point; s: Series } | null>(null);
  const all = series.flatMap((s) => s.points);
  if (all.length === 0) return <p className="muted">No accepted observations yet.</p>;
  const pad = { l: 56, r: 12, t: 12, b: 28 };
  const xs = all.map((p) => p.x.getTime());
  const ys = all.map((p) => p.y);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  let [y0, y1] = [Math.min(...ys), Math.max(...ys)];
  const span = y1 - y0 || Math.abs(y1) * 0.1 || 1;
  y0 -= span * 0.1; y1 += span * 0.1;
  const sx = (t: number) => pad.l + (x1 === x0 ? (width - pad.l - pad.r) / 2 : ((t - x0) / (x1 - x0)) * (width - pad.l - pad.r));
  const sy = (v: number) => pad.t + (1 - (v - y0) / (y1 - y0)) * (height - pad.t - pad.b);
  const yt = niceTicks(y0, y1);
  const xt = x1 === x0 ? [x0] : [0, 0.25, 0.5, 0.75, 1].map((f) => x0 + f * (x1 - x0));

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Line chart${yLabel ? ` of ${yLabel}` : ""}`}>
        {yt.map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={width - pad.r} y1={sy(v)} y2={sy(v)} className="grid" />
            <text x={pad.l - 6} y={sy(v)} className="tick" textAnchor="end" dominantBaseline="middle">{v.toLocaleString()}</text>
          </g>
        ))}
        {xt.map((t, i) => (
          <text key={t} x={sx(t)} y={height - 8} className="tick" textAnchor={xt.length > 1 && i === 0 ? "start" : xt.length > 1 && i === xt.length - 1 ? "end" : "middle"}>{new Date(t).toISOString().slice(0, 10)}</text>
        ))}
        {series.map((s, i) => {
          const pts = [...s.points].sort((a, b) => a.x.getTime() - b.x.getTime());
          const color = PALETTE[i % PALETTE.length];
          return (
            <g key={s.name}>
              <polyline fill="none" stroke={color} strokeWidth={2} points={pts.map((p) => `${sx(p.x.getTime())},${sy(p.y)}`).join(" ")} />
              {pts.map((p) => (
                <circle key={p.id} cx={sx(p.x.getTime())} cy={sy(p.y)} r={hover?.p.id === p.id ? 5 : 3} fill={color}
                  className="pt" onMouseEnter={() => setHover({ p, s })} onMouseLeave={() => setHover(null)}
                  onClick={() => onPointClick?.(p, s)}>
                  <title>{`${s.name} ${p.x.toISOString().slice(0, 10)}: ${p.y.toLocaleString()}${p.label ? ` ${p.label}` : ""}`}</title>
                </circle>
              ))}
            </g>
          );
        })}
      </svg>
      <div className="legend">
        {series.map((s, i) => (
          <span key={s.name}><i style={{ background: PALETTE[i % PALETTE.length] }} />{s.name} ({s.points.length})</span>
        ))}
        {hover && (
          <span className="hover">
            {hover.s.name} · {hover.p.x.toISOString().slice(0, 10)} · <strong>{hover.p.y.toLocaleString()}</strong> {hover.p.label}
          </span>
        )}
      </div>
    </div>
  );
}
