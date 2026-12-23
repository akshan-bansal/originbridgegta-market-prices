import { useState } from "react";
import { get, postForm } from "../api";
import type { DemandOutlookResponse, TradeCheck, UploadResult } from "../types";
import { ErrorBox, Loading, TraceLink, fmtNum, useAction, useLoad } from "../ui";

const DIR_CLASS: Record<string, string> = { up: "ok", flat: "muted", down: "warn", unknown: "muted" };
const SIGNAL_NAME: Record<string, string> = {
  official_trend: "StatCan shipments", wholesale_signal: "Provincial price", client_sales: "Your sales",
};

function UploadButton({ path, label, onDone }: { path: string; label: string; onDone: (r: UploadResult) => void }) {
  const action = useAction();
  const [result, setResult] = useState<UploadResult>();
  async function upload(file: File) {
    const form = new FormData();
    form.append("file", file);
    const r = await action.run(() => postForm<UploadResult>(path, form));
    if (r) { setResult(r); onDone(r); }
  }
  return (
    <div className="small">
      <label className="button small">{action.busy ? "Uploading…" : label}
        <input type="file" accept=".csv,text/csv" hidden aria-label={label}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ""; }} />
      </label>
      {result && <span className="muted"> {result.loaded} of {result.rows} rows loaded{result.errors.length > 0 &&
        `; skipped ${result.errors.map((e) => `row ${e.row} (${e.error})`).join(", ")}`}</span>}
      <ErrorBox error={action.error} />
    </div>
  );
}

function cite(id: string) {
  const [type, entityId] = id.split(":");
  return type === "observation" ? <TraceLink key={id} type={type} id={entityId} /> : null;
}

/** Demand outlook per commodity and province (C19). */
export function DemandOutlookCard({ clientId }: { clientId: string }) {
  const out = useLoad(() => get<DemandOutlookResponse>(`/clients/${clientId}/demand-outlook`), [clientId]);
  return (
    <div className="card">
      <div className="row between">
        <h2>Demand outlook <small className="muted">C19</small></h2>
        <UploadButton path={`/clients/${clientId}/sales`} label="Upload sales CSV" onDone={out.reload} />
      </div>
      <p className="muted small">Combines Statistics Canada fertilizer shipments (nutrient totals by fertilizer year), the provincial price move and
        your own sales (sku, commodity, region, period, quantity, unit). Your sales are used only for your outlook.</p>
      <ErrorBox error={out.error} />
      {out.loading && !out.data ? <Loading /> : out.data?.outlooks.map((o) => (
        <table className="compact" key={o.commodity}>
          <thead><tr><th>{o.commodity}</th><th>Outlook</th><th>Signals</th><th /></tr></thead>
          <tbody>{Object.entries(o.regions).map(([region, v]) => (
            <tr key={region}>
              <td>{region}</td>
              <td><span className={`badge ${DIR_CLASS[v.direction]}`}>{v.direction}</span>{" "}
                {v.direction !== "unknown" && <span className="muted small">{Math.round(v.confidence * 100)}% conf.</span>}</td>
              <td className="small">{v.signals.length === 0 ? <span className="muted">{v.note}</span> :
                v.signals.map((s) => `${SIGNAL_NAME[s.signal]} ${s.pct === null ? "n/a" : `${s.pct >= 0 ? "+" : ""}${s.pct}%`}`).join(" · ")}
                {v.signals_agree === false && <span className="muted"> (signals disagree)</span>}</td>
              <td>{(v.citations ?? []).slice(0, 2).map(cite)}</td>
            </tr>
          ))}</tbody>
        </table>
      ))}
    </div>
  );
}

/** HS checks, customs duty and freight from the client's rate sheets (C20). */
export function TradeCheckCard({ clientId }: { clientId: string }) {
  const tc = useLoad(() => get<TradeCheck>(`/clients/${clientId}/trade-check`), [clientId]);
  return (
    <div className="card">
      <div className="row between">
        <h2>Trade and logistics <small className="muted">C20</small></h2>
        <UploadButton path={`/clients/${clientId}/freight-rates`} label="Upload freight rates CSV" onDone={tc.reload} />
      </div>
      <ErrorBox error={tc.error} />
      {tc.loading && !tc.data ? <Loading /> : tc.data && (
        <>
          <p className="muted small">Duty from the <a href={tc.data.tariff.url} target="_blank" rel="noreferrer">{tc.data.tariff.dataset}</a>{" "}
            (as of {tc.data.tariff.as_of}). Landed-cost scenarios use these rates and your freight quotes, each cited.</p>
          <table className="compact">
            <thead><tr><th>Line</th><th>HS check</th><th>Duty by origin</th></tr></thead>
            <tbody>{tc.data.lines.map((l) => (
              <tr key={l.commodity}>
                <td>{l.commodity}</td>
                <td className="small"><span className={`badge ${l.hs.status === "ok" ? "ok" : "warn"}`}>{l.hs.status}</span> {l.hs.message}</td>
                <td className="small">{l.duty.map((d) => `${d.origin}: ${d.rate_pct === null ? "no tariff entry" : `${d.rate_pct}%`}`).join(" · ")}</td>
              </tr>
            ))}</tbody>
          </table>
          <table className="compact">
            <thead><tr><th>Lane</th><th>Your best valid quote</th></tr></thead>
            <tbody>{tc.data.lanes.map((l) => (
              <tr key={`${l.origin}-${l.destination}`}>
                <td>{l.origin} → {l.destination}</td>
                <td className="small">{l.rate ? <>{fmtNum(l.rate.freight_per_t)} {l.rate.currency}/t {l.rate.mode}
                  {l.rate.carrier && <span className="muted"> · {l.rate.carrier}</span>}
                  {l.rate.valid_until && <span className="muted"> · until {l.rate.valid_until}</span>}</> :
                  <span className="badge warn">no quote: {l.fallback}</span>}</td>
              </tr>
            ))}</tbody>
          </table>
        </>
      )}
    </div>
  );
}
