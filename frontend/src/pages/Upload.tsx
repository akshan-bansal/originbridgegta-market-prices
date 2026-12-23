import { useState } from "react";
import { Link } from "react-router-dom";
import { get, post, postForm } from "../api";
import type { IngestionRun, Source } from "../types";
import { ErrorBox, Page, StatusBadge, useAction, useLoad } from "../ui";

export default function Upload() {
  const sources = useLoad(() => get<Source[]>("/sources"), []);
  const [sourceId, setSourceId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [newSource, setNewSource] = useState({ name: "", kind: "file", reliability_tier: "B" });
  const [run, setRun] = useState<IngestionRun>();
  const action = useAction();

  async function createSource(e: React.FormEvent) {
    e.preventDefault();
    const s = await action.run(() => post<Source>("/sources", newSource));
    if (s) { sources.reload(); setSourceId(s.id); setNewSource({ ...newSource, name: "" }); }
  }

  async function upload(e: React.FormEvent) {
    e.preventDefault();
    if (!file || !sourceId) return;
    const form = new FormData();
    form.append("source_id", sourceId);
    form.append("file", file);
    const r = await action.run(() => postForm<IngestionRun>("/ingest/file", form));
    if (r) setRun(r);
  }

  return (
    <Page title="Upload price / volume data">
      <div className="grid2">
        <form className="card stack" onSubmit={upload}>
          <h2>Upload a CSV or Excel file</h2>
          <label className="field">
            <span>Source</span>
            <select value={sourceId} onChange={(e) => setSourceId(e.target.value)} required>
              <option value="">Choose a source…</option>
              {sources.data?.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.kind}, tier {s.reliability_tier})</option>)}
            </select>
          </label>
          <label className="field">
            <span>File (.csv, .xlsx)</span>
            <input type="file" accept=".csv,.xlsx,.xlsm,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required />
          </label>
          <p className="muted small">Expected columns: commodity, province/region, price/value, unit, currency, date. Rows that fail validation are quarantined for review, never dropped.</p>
          <ErrorBox error={action.error} />
          <button className="primary" disabled={action.busy || !file || !sourceId}>{action.busy ? "Uploading…" : "Upload and validate"}</button>
        </form>

        <form className="card stack" onSubmit={createSource}>
          <h2>New source</h2>
          <label className="field"><span>Name</span><input value={newSource.name} onChange={(e) => setNewSource({ ...newSource, name: e.target.value })} required /></label>
          <div className="row">
            <label className="field"><span>Kind</span>
              <select value={newSource.kind} onChange={(e) => setNewSource({ ...newSource, kind: e.target.value })}>
                <option>file</option><option>api</option><option>manual</option>
              </select>
            </label>
            <label className="field"><span>Reliability tier</span>
              <select value={newSource.reliability_tier} onChange={(e) => setNewSource({ ...newSource, reliability_tier: e.target.value })}>
                <option>A</option><option>B</option><option>C</option>
              </select>
            </label>
          </div>
          <button disabled={action.busy || !newSource.name.trim()}>Add source</button>
        </form>
      </div>

      {run && (
        <div className="card" role="status">
          <h2>Run result <StatusBadge status={run.status} /></h2>
          <div className="stats">
            <div><strong>{run.rows_total}</strong><span>rows read</span></div>
            <div><strong>{run.rows_accepted}</strong><span>accepted</span></div>
            <div className={run.rows_quarantined ? "attention" : ""}><strong>{run.rows_quarantined}</strong><span>quarantined</span></div>
          </div>
          {run.error && <ErrorBox error={run.error} />}
          <p>
            {run.rows_quarantined > 0 && <><Link to="/quarantine">Review quarantined rows</Link> · </>}
            <Link to={`/provenance/ingestion_run/${run.id}`}>Run provenance</Link> · <Link to="/">Dashboard</Link>
          </p>
          <p className="muted small">SHA-256 of file: <code>{run.input_sha256}</code></p>
        </div>
      )}
    </Page>
  );
}
