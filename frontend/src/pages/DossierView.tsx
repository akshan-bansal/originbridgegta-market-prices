import { Link, useParams } from "react-router-dom";
import { get } from "../api";
import type { Dossier } from "../types";
import { Confidence, ErrorBox, Loading, Page, fmtDate, fmtDateTime, fmtNum, useLoad } from "../ui";
import { DocumentChecklist } from "./Operations";
import { RecBadge } from "./Procurement";

export default function DossierView() {
  const { dossierId = "" } = useParams();
  const { data: d, error, loading } = useLoad(() => get<Dossier>(`/dossiers/${dossierId}`), [dossierId]);
  if (loading && !d) return <Loading />;
  if (!d) return <ErrorBox error={error} />;
  const c = d.content;
  const s = c.supplier;
  return (
    <Page title={<>{s.legal_name} <RecBadge rec={d.recommendation} /></>} actions={<>
      <Link className="button" to={`/clients/${d.client_id}/procurement`}>Procurement</Link>
      <Link className="button" to={`/provenance/supplier_dossier/${d.id}`}>Provenance</Link>
    </>}>
      <p className="muted">Dossier v{d.version} · built by {d.created_by} {fmtDateTime(d.created_at)} · {s.country}{s.province && `/${s.province}`} · status {s.status} · supplies {s.commodities.join(", ")}</p>
      <div className={d.recommendation === "do_not_source" ? "error" : d.recommendation === "ready" ? "okbox" : "warning"}>
        <strong>{c.recommendation.decision.replace(/_/g, " ")}:</strong> {c.recommendation.why}
      </div>
      <div className="grid2">
        <div className="card">
          <h2>Risk: {c.risk.level}</h2>
          {c.risk.reasons.length ? <ul>{c.risk.reasons.map((r: string) => <li key={r}>{r}</li>)}</ul> : <p className="muted">No risk factors found in the data we hold.</p>}
          <h3>Compliance ({c.compliance.origin})</h3>
          <ul className="kv">
            <li>Sanctions: {c.compliance.sanctions_status}</li>
            <li>Trade agreement: {c.compliance.trade_agreement ?? "none"}</li>
            {c.compliance.tariffs.map((t: { commodity: string; hs_code: string; rate_pct: number; basis: string }) => <li key={t.commodity}>{t.commodity} (HS {t.hs_code}): {t.rate_pct}% {t.basis}</li>)}
            {c.compliance.notes.map((n: string) => <li key={n}>{n}</li>)}
          </ul>
          <p className="muted small">{c.compliance.source}</p>
        </div>
        <div className="card">
          <h2>Certifications</h2>
          <ul className="kv">
            <li>Held: {c.certifications.held.join(", ") || "none on file"}</li>
            <li>Required by client: {c.certifications.required.join(", ") || "none"}</li>
            {c.certifications.missing.length > 0 && <li className="down">Missing: {c.certifications.missing.join(", ")}</li>}
          </ul>
          <h3>Documents</h3>
          <table className="compact"><tbody>{c.documents.map((x: { name: string; status: string }) => <tr key={x.name}><td>{x.name}</td><td className="muted">{x.status}</td></tr>)}</tbody></table>
        </div>
      </div>
      <div className="grid2">
        <div className="card">
          <h2>Quotes to this client</h2>
          {c.quotes.length === 0 ? <p className="muted">None yet.</p> : (
            <table className="compact"><thead><tr><th>RFQ</th><th>Price</th><th>Terms</th><th>Valid</th></tr></thead>
              <tbody>{c.quotes.map((q: { quote_id: string; rfq: string; rfq_id: string; price: number; currency: string; unit: string; incoterm: string; named_place: string | null; valid_until: string | null }) => (
                <tr key={q.quote_id}><td><Link to={`/rfqs/${q.rfq_id}`}>{q.rfq}</Link></td><td>{fmtNum(q.price)} {q.currency}/{q.unit}</td><td>{q.incoterm} {q.named_place}</td><td>{fmtDate(q.valid_until)}</td></tr>
              ))}</tbody></table>
          )}
          <h3>Market benchmarks</h3>
          <ul className="kv">{c.market_benchmarks.map((m: { observation_id: string; commodity: string; region: string; value: number; currency: string; unit: string; observed_at: string }) => (
            <li key={m.observation_id}><Link to={`/provenance/observation/${m.observation_id}`}>{m.commodity} {m.region}: {fmtNum(m.value)} {m.currency}/{m.unit}</Link> <span className="muted">{fmtDate(m.observed_at)}</span></li>
          ))}</ul>
        </div>
        <div className="card">
          <h2>Logistics to client sites</h2>
          {c.logistics.length === 0 ? <p className="muted">No freight lanes on file.</p> : (
            <table className="compact"><thead><tr><th>Destination</th><th>Mode</th><th>Days</th><th>Freight</th></tr></thead>
              <tbody>{c.logistics.map((l: { destination: string; mode: string; transit_days: number; freight_per_t: number; freight_currency: string }) => (
                <tr key={l.destination}><td>{l.destination}</td><td>{l.mode}</td><td>{l.transit_days}</td><td>{l.freight_per_t} {l.freight_currency}/t</td></tr>
              ))}</tbody></table>
          )}
          <h3>Approved agent findings</h3>
          {c.agent_findings.length === 0 ? <p className="muted">None cite this supplier yet.</p> : (
            <ul>{c.agent_findings.map((f: { task_id: string; agent: string; statement: string; confidence: number }) => (
              <li key={f.task_id + f.statement}>{f.statement} <Confidence value={f.confidence} /> <Link className="small" to={`/tasks/${f.task_id}`}>{f.agent} task</Link></li>
            ))}</ul>
          )}
        </div>
      </div>
      <DocumentChecklist clientId={d.client_id} supplierId={d.supplier_id} />
      {c.open_questions.length > 0 && <div className="card"><h2>Open questions</h2><ul>{c.open_questions.map((q: string) => <li key={q}>{q}</li>)}</ul></div>}
    </Page>
  );
}
