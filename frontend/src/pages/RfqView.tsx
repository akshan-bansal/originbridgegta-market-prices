import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post } from "../api";
import type { RfqDetail, Scenario } from "../types";
import { ErrorBox, Loading, Page, StatusBadge, TraceLink, fmtDate, fmtDateTime, fmtNum, useAction, useLoad } from "../ui";

const EMPTY = { supplier_id: "", price: "", currency: "USD", unit: "t", incoterm: "FCA", named_place: "", quantity: "",
  payment_days: "", lead_time_days: "", valid_until: "", source: "" };

function QuoteForm({ rfq, onSaved }: { rfq: RfqDetail; onSaved: () => void }) {
  const [f, setF] = useState({ ...EMPTY, supplier_id: rfq.invited_supplier_ids[0] ?? "", incoterm: rfq.incoterms[0] ?? "FCA" });
  const action = useAction();
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  async function save(e: React.FormEvent) {
    e.preventDefault();
    const body = {
      supplier_id: f.supplier_id, price: Number(f.price), currency: f.currency.toUpperCase(), unit: f.unit, incoterm: f.incoterm,
      named_place: f.named_place || null, quantity: num(f.quantity), payment_days: num(f.payment_days),
      lead_time_days: num(f.lead_time_days), valid_until: f.valid_until ? `${f.valid_until}T23:59:59Z` : null, source: f.source,
    };
    if (await action.run(() => post(`/rfqs/${rfq.id}/quotes`, body))) { setF({ ...EMPTY, supplier_id: f.supplier_id }); onSaved(); }
  }
  const invited = Object.entries(rfq.suppliers).filter(([id]) => rfq.invited_supplier_ids.includes(id));
  return (
    <form className="card stack" onSubmit={save}>
      <h2>Record a quote received</h2>
      <div className="formgrid">
        <label>Supplier<select value={f.supplier_id} onChange={set("supplier_id")}>{invited.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
        <label>Price per unit<input value={f.price} onChange={set("price")} inputMode="decimal" required /></label>
        <label>Currency<input value={f.currency} onChange={set("currency")} maxLength={3} required /></label>
        <label>Unit<select value={f.unit} onChange={set("unit")}>{["t", "st", "kg", "lb"].map((u) => <option key={u}>{u}</option>)}</select></label>
        <label>Incoterm<select value={f.incoterm} onChange={set("incoterm")}>{["EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"].map((t) => <option key={t}>{t}</option>)}</select></label>
        <label>Named place<input value={f.named_place} onChange={set("named_place")} /></label>
        <label>Quantity<input value={f.quantity} onChange={set("quantity")} inputMode="decimal" /></label>
        <label>Payment days<input value={f.payment_days} onChange={set("payment_days")} inputMode="numeric" /></label>
        <label>Lead time days<input value={f.lead_time_days} onChange={set("lead_time_days")} inputMode="numeric" /></label>
        <label>Valid until<input type="date" value={f.valid_until} onChange={set("valid_until")} /></label>
        <label className="span2">Where it came from<input value={f.source} onChange={set("source")} placeholder="e.g. email from sales@… on 3 Dec" required /></label>
      </div>
      <ErrorBox error={action.error} />
      <div><button className="primary" disabled={action.busy || !f.price || !f.source}>Save quote</button></div>
    </form>
  );
}

export default function RfqView() {
  const { rfqId = "" } = useParams();
  const { data: r, error, loading, reload } = useLoad(() => get<RfqDetail>(`/rfqs/${rfqId}`), [rfqId]);
  const compare = useAction();
  const nav = useNavigate();
  if (loading && !r) return <Loading />;
  if (!r) return <ErrorBox error={error} />;
  async function runCompare() {
    const sc = await compare.run(() => post<Scenario>(`/rfqs/${rfqId}/comparison`));
    if (sc) nav(`/landed-cost/${sc.id}`);
  }
  return (
    <Page title={<>{r.reference} <StatusBadge status={r.status} /></>} actions={<>
      <Link className="button" to={`/clients/${r.client_id}/procurement`}>Procurement</Link>
      <Link className="button" to={`/provenance/rfq/${r.id}`}>Provenance</Link>
    </>}>
      <p className="muted">{r.commodity_code} · {fmtNum(r.quantity, 0)} {r.unit} to {r.destination} · delivery {fmtDate(r.delivery_start)}–{fmtDate(r.delivery_end)} · drafted by {r.created_by} {fmtDateTime(r.created_at)}</p>
      <div className="warning">Draft only: nothing has been sent to suppliers. Dispatch needs approval from a named external-communications approver.</div>
      <div className="grid2">
        <div className="card"><h2>Document</h2><pre className="doc">{r.document}</pre></div>
        <div className="card">
          <h2>Invited suppliers</h2>
          <ul>{r.invited_supplier_ids.map((id) => <li key={id}>{r.suppliers[id] ?? id}</li>)}</ul>
          {r.comparisons.length > 0 && <>
            <h3>Comparisons</h3>
            <ul>{r.comparisons.map((id, i) => <li key={id}><Link to={`/landed-cost/${id}`}>{i === 0 ? "Latest" : `Earlier (${i})`}</Link></li>)}</ul>
          </>}
        </div>
      </div>
      <div className="card">
        <div className="row between">
          <h2>Quotes ({r.quotes.length})</h2>
          <button className="primary" disabled={compare.busy || r.quotes.length === 0} onClick={runCompare}>Compare quotes (landed cost)</button>
        </div>
        <ErrorBox error={compare.error} />
        {r.quotes.length === 0 ? <p className="muted">No quotes recorded yet.</p> : (
          <table className="compact">
            <thead><tr><th>Supplier</th><th>Price</th><th>Incoterm</th><th>Origin</th><th>Qty</th><th>Pay</th><th>Lead</th><th>Valid until</th><th>Source</th><th /></tr></thead>
            <tbody>{r.quotes.map((q) => (
              <tr key={q.id}>
                <td>{r.suppliers[q.supplier_id]}</td><td>{fmtNum(q.price)} {q.currency}/{q.unit}</td>
                <td>{q.incoterm}{q.named_place && <span className="muted small"> {q.named_place}</span>}</td><td>{q.origin_country}</td>
                <td>{q.quantity ? fmtNum(q.quantity, 0) : "—"}</td><td>{q.payment_days ?? "—"}</td><td>{q.lead_time_days ?? "—"}</td>
                <td>{fmtDate(q.valid_until)}</td><td className="small muted">{q.source}</td><td><TraceLink type="rfq_quote" id={q.id} /></td>
              </tr>
            ))}</tbody>
          </table>
        )}
      </div>
      {r.status !== "closed" && <QuoteForm rfq={r} onSaved={reload} />}
    </Page>
  );
}
