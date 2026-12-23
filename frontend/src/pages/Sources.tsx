import { useState } from "react";
import { get, post } from "../api";
import type { ConnectorResult, ConnectorStatus, CoverageRow } from "../types";
import { ErrorBox, Loading, Page, StatusBadge, TraceLink, fmtDateTime, useAction, useLoad } from "../ui";

function ConnectorCard({ c, onRun }: { c: ConnectorStatus; onRun: () => void }) {
  const [mode, setMode] = useState<"live" | "fixtures">("live");
  const [result, setResult] = useState<ConnectorResult>();
  const action = useAction();
  async function run() {
    const r = await action.run(() => post<ConnectorResult>(`/connectors/${c.key}/run`, { mode, params: {} }));
    if (r) { setResult(r); onRun(); }
  }
  const last = c.last_run;
  return (
    <div className="card">
      <div className="row between">
        <h2>{c.title}</h2>
        <div className="row">
          <select value={mode} onChange={(e) => setMode(e.target.value as "live" | "fixtures")} aria-label={`${c.key} mode`}>
            <option value="live">live source</option>
            <option value="fixtures">recorded fixtures</option>
          </select>
          <button className="small primary" disabled={action.busy} onClick={run}>{action.busy ? "Running…" : "Run"}</button>
        </div>
      </div>
      <p className="small">{c.description}</p>
      <p className="small muted">Loads {c.loads}. Suggested cadence: every {c.cadence_days} day{c.cadence_days === 1 ? "" : "s"}.{" "}
        <a href={c.url} target="_blank" rel="noreferrer">About the source</a></p>
      <details><summary className="small">Licence and terms</summary><p className="small">{c.licence}</p></details>
      <p className="small">
        Last run: {last ? <>{fmtDateTime(last.started_at)} <StatusBadge status={last.status} /> {last.rows_accepted} of {last.rows_total} accepted
          {last.rows_quarantined > 0 && <>, <span className="badge warn">{last.rows_quarantined} quarantined</span></>}{" "}
          <TraceLink type="ingestion_run" id={last.id} /></> : <span className="muted">never</span>}
      </p>
      {result && <div className="notice small" role="status">
        {result.mode === "fixtures" ? "Replayed recorded responses" : "Fetched from the source"}: {result.rows_accepted} accepted,{" "}
        {result.rows_quarantined} quarantined, {result.rows_skipped_unchanged} unchanged rows skipped.
      </div>}
      <ErrorBox error={action.error} />
    </div>
  );
}

export function CoverageTable({ rows }: { rows: CoverageRow[] }) {
  return (
    <table className="compact">
      <thead><tr><th>Commodity</th><th>Region</th><th>Metric</th><th>Source</th><th>Cross-checked against</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={`${r.commodity}-${r.region}-${r.metric}-${r.source}`}>
          <td>{r.commodity}</td><td>{r.region ?? "—"}</td><td>{r.metric}</td><td>{r.source}</td>
          <td>{r.coverage === "single-source" ? <span className="badge muted">single-source</span> : r.other_sources.join(", ")}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

/** Live source connectors (M6) and second-source coverage (C21). */
export default function Sources() {
  const conns = useLoad(() => get<ConnectorStatus[]>("/connectors"), []);
  const cov = useLoad(() => get<{ config_version: string; series: CoverageRow[] }>("/cross-check/coverage"), []);
  const reload = () => { conns.reload(); cov.reload(); };
  return (
    <Page title="Sources">
      <p className="muted">Public data sources loaded through the normal validation pipeline. Every row links back to the exact request
        and response it came from. "Recorded fixtures" replays saved responses without touching the network.</p>
      <ErrorBox error={conns.error} />
      {conns.loading && !conns.data ? <Loading /> : conns.data?.map((c) => <ConnectorCard key={c.key} c={c} onRun={reload} />)}
      <div className="card">
        <h2>Second-source coverage <small className="muted">C21</small></h2>
        <p className="muted small">Each new price is compared with a different source (levels after FX and units, or moves when the bases differ).
          Disagreement beyond the band is quarantined for review; a series no other source covers is labelled single-source.</p>
        <ErrorBox error={cov.error} />
        {cov.data && (cov.data.series.length === 0 ? <p className="muted">No price series yet.</p> : <CoverageTable rows={cov.data.series} />)}
      </div>
    </Page>
  );
}
