import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { get } from "../api";
import LineChart, { type Series } from "../components/LineChart";
import type { Client, Commodity, CoverageRow, IngestionRun, Observation, Source, Supplier } from "../types";
import { ErrorBox, Loading, Page, StatusBadge, TraceLink, fmtDateTime, fmtNum, useLoad } from "../ui";

/** Group accepted price observations of one commodity into one series per region. */
export function seriesByRegion(obs: Observation[], metric = "price"): Series[] {
  const by = new Map<string, Series>();
  for (const o of obs) {
    if (o.status !== "accepted" || o.metric !== metric || o.value === null || !o.observed_at) continue;
    const key = o.region ?? "(no region)";
    if (!by.has(key)) by.set(key, { name: key, points: [] });
    by.get(key)!.points.push({ x: new Date(o.observed_at), y: o.value, id: o.id, label: `${o.currency ?? ""}/${o.unit ?? ""}` });
  }
  return [...by.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** Regions that are benchmarks on another basis (e.g. World Bank international prices), never plotted with provincial prices. */
export const BENCHMARK_REGIONS = new Set(["INTL"]);

export interface SeriesGroup { key: string; title: string | null; benchmark: boolean; series: Series[] }

/**
 * Split series so that one chart never mixes currencies, units or bases: provincial prices in the main chart,
 * international benchmarks (USD/t) and any other currency/unit in their own, labelled charts.
 */
export function groupSeries(series: Series[]): SeriesGroup[] {
  const groups = new Map<string, SeriesGroup>();
  for (const s of series) {
    const label = s.points[0]?.label ?? "";
    const benchmark = BENCHMARK_REGIONS.has(s.name);
    const key = `${benchmark ? "benchmark" : "local"}|${label}`;
    if (!groups.has(key)) groups.set(key, { key, title: null, benchmark, series: [] });
    groups.get(key)!.series.push(s);
  }
  const out = [...groups.values()].sort((a, b) =>
    Number(a.benchmark) - Number(b.benchmark) || b.series.length - a.series.length);
  out.forEach((g, i) => {
    const unit = g.key.split("|")[1].replace(/^\//, "");
    if (g.benchmark) g.title = `International benchmark (${unit}), not comparable to provincial delivered prices`;
    else if (i > 0) g.title = `Series in ${unit}`;
  });
  return out;
}

/** Regions whose series (for this metric) no second source covers. */
export function singleSourceRegions(rows: CoverageRow[], metric: string): Set<string> {
  const by = new Map<string, boolean>();
  for (const r of rows) {
    if (r.metric !== metric) continue;
    const key = r.region ?? "(no region)";
    by.set(key, (by.get(key) ?? true) && r.coverage === "single-source");
  }
  return new Set([...by].filter(([, single]) => single).map(([k]) => k));
}

function CommodityChart({ c }: { c: Commodity }) {
  const nav = useNavigate();
  const [metric, setMetric] = useState("price");
  const { data, error, loading } = useLoad(() => get<Observation[]>("/observations", { commodity: c.code, limit: 5000 }), [c.code]);
  const series = useMemo(() => seriesByRegion(data ?? [], metric), [data, metric]);
  const groups = useMemo(() => groupSeries(series), [series]);
  const cov = useLoad(() => get<{ series: CoverageRow[] }>("/cross-check/coverage", { commodity: c.code }), [c.code]);
  const single = useMemo(() => singleSourceRegions(cov.data?.series ?? [], metric), [cov.data, metric]);
  const latest = useMemo(() => series.map((s) => {
    const pts = [...s.points].sort((a, b) => b.x.getTime() - a.x.getTime());
    const [last, prev] = pts;
    const change = last && prev ? ((last.y - prev.y) / prev.y) * 100 : null;
    return { region: s.name, last, change };
  }), [series]);

  return (
    <div className="card">
      <div className="row between">
        <h2>{c.name} <small className="muted">{c.code} · per {c.unit}{c.hs_code ? ` · HS ${c.hs_code}` : ""}</small></h2>
        <select value={metric} onChange={(e) => setMetric(e.target.value)} aria-label="metric">
          <option value="price">price</option><option value="volume">volume</option><option value="index">index</option>
        </select>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : (
        <>
          {groups.length === 0 && <LineChart series={[]} yLabel={`${c.code} ${metric}`} />}
          {groups.map((g) => (
            <div key={g.key} className={g.benchmark ? "benchmark-chart" : undefined}>
              {g.title && <h3 className="chart-title">{g.title}</h3>}
              <LineChart series={g.series} yLabel={`${c.code} ${metric}${g.title ? "" : ` (${g.series[0]?.points[0]?.label?.replace(/^\//, "") ?? ""})`}`}
                onPointClick={(p) => nav(`/provenance/observation/${p.id}`)} />
            </div>
          ))}
          {latest.length > 0 && (
            <table className="compact">
              <thead><tr><th>Region</th><th>Latest</th><th>Date</th><th>vs previous</th><th /></tr></thead>
              <tbody>
                {latest.map(({ region, last, change }) => last && (
                  <tr key={region}>
                    <td>{region}{BENCHMARK_REGIONS.has(region) && <span className="badge info" title="International benchmark price, on a different basis from provincial delivered prices">intl benchmark</span>}
                      {single.has(region) && <> <span className="badge muted" title="No second source covers this series (C21)">single-source</span></>}</td>
                    <td>{fmtNum(last.y)} {last.label}</td><td>{last.x.toISOString().slice(0, 10)}</td>
                    <td className={change === null ? "" : change >= 0 ? "up" : "down"}>{change === null ? "—" : `${change >= 0 ? "+" : ""}${change.toFixed(1)}%`}</td>
                    <td><TraceLink type="observation" id={last.id} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="muted small">Click a point to see where the number came from.</p>
        </>
      )}
    </div>
  );
}

/** A file name as is; a URL as host + last path segment (the full URL is in the tooltip and the run's provenance). */
export function shortRef(ref: string | null): string | null {
  if (!ref || !/^https?:\/\//.test(ref)) return ref;
  try {
    const u = new URL(ref);
    const last = u.pathname.split("/").filter(Boolean).at(-1) ?? "";
    return `${u.host} · ${decodeURIComponent(last)}`;
  } catch {
    return ref;
  }
}

export default function Dashboard() {
  const commodities = useLoad(() => get<Commodity[]>("/commodities"), []);
  const suppliers = useLoad(() => get<Supplier[]>("/suppliers"), []);
  const clients = useLoad(() => get<Client[]>("/clients"), []);
  const runs = useLoad(() => get<IngestionRun[]>("/ingestion-runs", { limit: 10 }), []);
  const sources = useLoad(() => get<Source[]>("/sources"), []);
  const quarantine = useLoad(() => get<Observation[]>("/quarantine"), []);
  const srcName = (id: string) => sources.data?.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  return (
    <Page title="Dashboard" actions={<Link className="button primary" to="/upload">Upload prices</Link>}>
      <div className="stats">
        <div><strong>{clients.data?.length ?? "…"}</strong><span><Link to="/clients">clients</Link></span></div>
        <div><strong>{commodities.data?.length ?? "…"}</strong><span>commodities</span></div>
        <div><strong>{suppliers.data?.length ?? "…"}</strong><span>suppliers</span></div>
        <div className={quarantine.data?.length ? "attention" : ""}><strong>{quarantine.data?.length ?? "…"}</strong><span><Link to="/quarantine">rows in quarantine</Link></span></div>
      </div>

      <ErrorBox error={commodities.error} />
      {commodities.data?.length === 0 && (
        <div className="empty"><p>No commodities yet. Approve a client deployment to provision them, then upload prices.</p></div>
      )}
      {commodities.data?.map((c) => <CommodityChart key={c.id} c={c} />)}

      <div className="grid2">
        <div className="card">
          <h2>Suppliers</h2>
          <ErrorBox error={suppliers.error} />
          {suppliers.data?.length === 0 ? <p className="muted">No suppliers registered.</p> : (
            <table className="compact">
              <thead><tr><th>Name</th><th>Country</th><th>Commodities</th><th>Certifications</th><th>Status</th></tr></thead>
              <tbody>
                {suppliers.data?.map((s) => (
                  <tr key={s.id}>
                    <td>{s.legal_name}{s.risk_flags.length > 0 && <span className="badge bad" title={s.risk_flags.join(", ")}>risk</span>}</td>
                    <td>{s.country ?? "—"}{s.province ? `/${s.province}` : ""}</td>
                    <td>{s.commodity_codes.join(", ") || "—"}</td><td>{s.certifications.join(", ") || "—"}</td>
                    <td><StatusBadge status={s.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <div className="card">
          <h2>Recent ingestion runs</h2>
          {runs.data?.length === 0 ? <p className="muted">No runs yet.</p> : (
            <table className="compact">
              <thead><tr><th>When</th><th>Source</th><th>File</th><th>Rows</th><th>Accepted</th><th>Quarantined</th></tr></thead>
              <tbody>
                {runs.data?.map((r) => (
                  <tr key={r.id}>
                    <td>{fmtDateTime(r.started_at)}</td><td>{srcName(r.source_id)}</td>
                    <td className="ref" title={r.input_ref ?? undefined}>{shortRef(r.input_ref) ?? r.adapter}</td>
                    <td>{r.rows_total}</td><td>{r.rows_accepted}</td>
                    <td>{r.rows_quarantined > 0 ? <Link to="/quarantine">{r.rows_quarantined}</Link> : 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </Page>
  );
}
