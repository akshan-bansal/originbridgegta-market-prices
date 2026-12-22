import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { get, post, postForm } from "../api";
import type { Alert, CapabilityOutcome, ClientDetail, OutboundAction, OutcomesReport, SupplierDocument, SurveillanceRun } from "../types";
import { ErrorBox, Loading, StatusBadge, TraceLink, fmtDate, fmtDateTime, fmtNum, useAction, useLoad } from "../ui";
import { ActionCard } from "./Inbox";

/** Scheduled surveillance (C14): recent runs and a manual trigger. */
export function Surveillance({ clientId, onRun }: { clientId: string; onRun: () => void }) {
  const runs = useLoad(() => get<SurveillanceRun[]>(`/clients/${clientId}/surveillance-runs`), [clientId]);
  const action = useAction();
  const [open, setOpen] = useState<string>();
  async function run() {
    const r = await action.run(() => post<SurveillanceRun>(`/clients/${clientId}/surveillance/run`));
    if (r) { setOpen(r.id); runs.reload(); onRun(); }
  }
  const last = runs.data?.[0];
  return (
    <div className="card">
      <div className="row between">
        <h2>Surveillance <small className="muted">C14</small></h2>
        <button className="small primary" disabled={action.busy} onClick={run}>{action.busy ? "Running…" : "Run now"}</button>
      </div>
      <p className="muted small">Runs on the deployment's cadence (the <code>iaes-ops run-due --loop</code> worker): checks monitors, raises alerts, drafts follow-ups and records outcomes. Drafts go to the approval inbox; nothing is sent.</p>
      <ErrorBox error={runs.error ?? action.error} />
      {runs.data && (runs.data.length === 0 ? <p className="muted">No runs yet.</p> : (
        <table className="compact">
          <thead><tr><th>Started</th><th>Trigger</th><th>Status</th><th>Events</th><th>Alerts</th><th>Drafts</th></tr></thead>
          <tbody>{runs.data.slice(0, 5).map((r) => (
            <Fragment key={r.id}>
              <tr className="clickable" onClick={() => setOpen(open === r.id ? undefined : r.id)}>
                <td>{fmtDateTime(r.started_at)}</td><td>{r.trigger}</td><td><StatusBadge status={r.status} /></td>
                <td>{r.summary.events}</td><td>{r.summary.alerts}</td><td>{r.summary.drafts}</td>
              </tr>
              {open === r.id && <tr><td colSpan={6}>
                <ul className="kv">{r.steps.map((s) => (
                  <li key={s.step}><strong>{s.step}</strong> <span className="muted">{s.capability}</span> <StatusBadge status={s.status} />
                    {s.new !== undefined && <> {s.new} new</>}{s.detail && <span className="muted"> — {s.detail}</span>}
                    {s.items && s.items.length > 0 && <ul>{s.items.map((i) => <li key={i} className="small">{i}</li>)}</ul>}</li>
                ))}</ul>
              </td></tr>}
            </Fragment>
          ))}</tbody>
        </table>
      ))}
      {last && <p className="muted small">Last run by {last.triggered_by}.</p>}
    </div>
  );
}

function AlertRow({ a, onDone }: { a: Alert; onDone: () => void }) {
  const [note, setNote] = useState("");
  const action = useAction();
  async function decide(decision: "act" | "dismiss") {
    if (await action.run(() => post(`/alerts/${a.id}/decision`, { decision, note: note.trim() || null }))) onDone();
  }
  return (
    <li className={`event ${a.status === "acted" ? "acknowledged" : a.status} ${a.kind}`}>
      <div><span className={`badge ${a.kind === "opportunity" ? "ok" : "warn"}`}>{a.kind}</span> <strong>{a.title}</strong> <TraceLink type="alert" id={a.id} /></div>
      <div className="small">{a.body}</div>
      <div className="small muted">Conditions: {a.conditions.map((c) => c.condition).join(" + ")}{a.value_estimate ? ` · est. ${fmtNum(a.value_estimate, 0)} ${a.currency}` : ""}</div>
      {a.status === "open" ? (
        <div className="row">
          <input className="grow" placeholder="Note (needed to dismiss)" value={note} onChange={(e) => setNote(e.target.value)} aria-label="alert note" />
          <button className="small primary" disabled={action.busy} onClick={() => decide("act")}>Act on it</button>
          <button className="small" disabled={action.busy || !note.trim()} onClick={() => decide("dismiss")}>Dismiss</button>
        </div>
      ) : <div className="muted small">{a.status} by {a.decided_by} {fmtDateTime(a.decided_at)}{a.decision_note && ` — ${a.decision_note}`}</div>}
      <ErrorBox error={action.error} />
    </li>
  );
}

/** Conditional alerts and opportunities (C17). */
export function Alerts({ clientId, version }: { clientId: string; version: number }) {
  const alerts = useLoad(() => get<Alert[]>(`/clients/${clientId}/alerts`), [clientId, version]);
  const open = alerts.data?.filter((a) => a.status === "open").length ?? 0;
  return (
    <div className="card">
      <h2>Alerts and opportunities <small className="muted">C17</small> {open > 0 && <span className="badge warn">{open} open</span>}</h2>
      <ErrorBox error={alerts.error} />
      {alerts.data && (alerts.data.length === 0 ? <p className="muted">None. They fire when a price signal meets a supplier or quote condition.</p> : (
        <ul className="events">{alerts.data.map((a) => <AlertRow key={a.id} a={a} onDone={alerts.reload} />)}</ul>
      ))}
    </div>
  );
}

/** This client's items waiting in the approval inbox (C18). */
export function ClientInbox({ clientId, version }: { clientId: string; version: number }) {
  const items = useLoad(() => get<OutboundAction[]>("/inbox", { client_id: clientId }), [clientId, version]);
  const action = useAction();
  async function draft() {
    if (await action.run(() => post(`/clients/${clientId}/followups/draft`))) items.reload();
  }
  return (
    <div className="card">
      <div className="row between">
        <h2>Waiting for approval <small className="muted">C18</small> {items.data && items.data.length > 0 && <span className="badge warn">{items.data.length}</span>}</h2>
        <div className="row"><button className="small" disabled={action.busy} onClick={draft}>Draft follow-ups</button><Link className="button small" to="/inbox">Inbox</Link></div>
      </div>
      <ErrorBox error={items.error ?? action.error} />
      {items.data && (items.data.length === 0 ? <p className="muted">Nothing pending.</p> :
        items.data.map((a) => <ActionCard key={a.id} a={a} onDone={items.reload} />))}
    </div>
  );
}

function DocRow({ d, onDone }: { d: SupplierDocument; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [expires, setExpires] = useState("");
  const [note, setNote] = useState("");
  const action = useAction();
  async function receive() {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (expires) form.append("expires_at", expires);
    if (await action.run(() => postForm(`/supplier-documents/${d.id}/receive`, form))) { setFile(null); onDone(); }
  }
  async function verify(accept: boolean) {
    if (await action.run(() => post(`/supplier-documents/${d.id}/verify`, { accept, note: note.trim() || null }))) onDone();
  }
  return (
    <tr>
      <td>{d.name}</td>
      <td><StatusBadge status={d.status} />{d.expires_at && <div className="small muted">expires {fmtDate(d.expires_at)}</div>}</td>
      <td className="small">
        {d.file_name && <div>{d.file_name} <TraceLink type="supplier_document" id={d.id} /></div>}
        {d.checks.map((c) => <div key={c.check} className={c.ok ? "" : "down"}>{c.ok ? "✓" : "✗"} {c.check} <span className="muted">({c.detail})</span></div>)}
        {d.verified_by && <div className="muted">{d.status} by {d.verified_by}{d.note && ` — ${d.note}`}</div>}
      </td>
      <td>
        {d.status !== "verified" && (
          <div className="row">
            <input type="file" aria-label={`file for ${d.name}`} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            <input type="date" aria-label={`expiry for ${d.name}`} value={expires} onChange={(e) => setExpires(e.target.value)} />
            <button className="small" disabled={!file || action.busy} onClick={receive}>Record</button>
          </div>
        )}
        {d.status === "received" && (
          <div className="row">
            <input className="grow" placeholder="Note" value={note} onChange={(e) => setNote(e.target.value)} aria-label={`note for ${d.name}`} />
            <button className="small primary" disabled={action.busy} onClick={() => verify(true)}>Verify</button>
            <button className="small danger" disabled={action.busy || !note.trim()} onClick={() => verify(false)}>Reject</button>
          </div>
        )}
        <ErrorBox error={action.error} />
      </td>
    </tr>
  );
}

/** Document collection checklist (C16) for one supplier. */
export function DocumentChecklist({ clientId, supplierId }: { clientId: string; supplierId: string }) {
  const client = useLoad(() => get<ClientDetail>(`/clients/${clientId}`), [clientId]);
  const dep = client.data?.deployments.filter((d) => d.status === "approved").at(-1);
  if (!client.data) return null;
  if (!dep?.capabilities.some((c) => c.id === "C16")) {
    return <div className="card"><h2>Document collection <small className="muted">C16</small></h2>
      <p className="muted">Not in this client's deployment. The checklist above comes from the dossier; supplier follow-ups (C15) chase missing items instead.</p></div>;
  }
  return <Checklist clientId={clientId} supplierId={supplierId} />;
}

function Checklist({ clientId, supplierId }: { clientId: string; supplierId: string }) {
  const docs = useLoad(() => get<SupplierDocument[]>(`/clients/${clientId}/documents`, { supplier_id: supplierId }), [clientId, supplierId]);
  const action = useAction();
  const [drafted, setDrafted] = useState<OutboundAction | null>();
  async function make() {
    if (await action.run(() => post(`/clients/${clientId}/suppliers/${supplierId}/documents/checklist`))) docs.reload();
  }
  async function request() {
    const out = await action.run(() => post<OutboundAction | null>(`/clients/${clientId}/suppliers/${supplierId}/documents/request`));
    if (out !== undefined) { setDrafted(out); docs.reload(); }
  }
  const outstanding = docs.data?.filter((d) => d.status === "missing" || d.status === "rejected").length ?? 0;
  return (
    <div className="card">
      <div className="row between">
        <h2>Document collection <small className="muted">C16</small></h2>
        <div className="row">
          {docs.data && docs.data.length === 0 && <button className="small primary" disabled={action.busy} onClick={make}>Start checklist</button>}
          {outstanding > 0 && <button className="small" disabled={action.busy} onClick={request}>Draft request ({outstanding})</button>}
        </div>
      </div>
      <ErrorBox error={docs.error ?? action.error} />
      {drafted && <div className="okbox">Request drafted and queued for approval: <Link to="/inbox">{drafted.subject}</Link>. Nothing has been sent.</div>}
      {drafted === null && <p className="muted small">Nothing outstanding to request.</p>}
      {docs.loading && !docs.data ? <Loading /> : docs.data && docs.data.length > 0 && (
        <table className="compact docs">
          <thead><tr><th>Document</th><th>Status</th><th>File and checks</th><th></th></tr></thead>
          <tbody>{docs.data.map((d) => <DocRow key={d.id} d={d} onDone={docs.reload} />)}</tbody>
        </table>
      )}
    </div>
  );
}

const pct = (n: number | null | undefined) => (n === null || n === undefined ? "—" : `${Math.round(n * 100)}%`);

function metricText(c: CapabilityOutcome): string {
  const m = c.metrics;
  const skip = new Set(["savings", "by_condition", "note"]);
  return Object.entries(m).filter(([k, v]) => !skip.has(k) && v !== null && typeof v !== "object")
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "number" && /rate|precision|agreement/.test(k) ? pct(v) : typeof v === "number" ? fmtNum(v, Number.isInteger(v) ? 0 : 3) : v}`)
    .join(" · ");
}

/** Outcomes report per capability and per rule (lifecycle stage 6). */
export function Outcomes({ deploymentId }: { deploymentId: string }) {
  const rep = useLoad(() => get<OutcomesReport>(`/deployments/${deploymentId}/outcomes`), [deploymentId]);
  const action = useAction();
  const [saved, setSaved] = useState<string>();
  async function snapshot() {
    const s = await action.run(() => post<{ id: string; computed_at: string }>(`/deployments/${deploymentId}/outcomes/snapshot`));
    if (s) setSaved(s.computed_at);
  }
  if (rep.loading && !rep.data) return <Loading what="Loading outcomes" />;
  if (!rep.data) return <ErrorBox error={rep.error} />;
  const r = rep.data;
  const h = r.headline;
  const c11 = r.capabilities.find((c) => c.id === "C11");
  return (
    <div className="card outcomes">
      <div className="row between">
        <h2>Outcomes</h2>
        <div className="row"><button className="small" onClick={rep.reload}>Refresh</button><button className="small primary" disabled={action.busy} onClick={snapshot}>Record snapshot</button></div>
      </div>
      <ErrorBox error={action.error} />
      {saved && <p className="muted small">Snapshot recorded {fmtDateTime(saved)}.</p>}
      <div className="stats">
        <div><strong>{h.annual_savings_found !== null ? fmtNum(h.annual_savings_found, 0) : "—"}</strong><span>{h.currency ?? ""} annual savings found vs baseline</span></div>
        <div><strong>{pct(h.alert_precision)}</strong><span>alert precision (acted ÷ decided)</span></div>
        <div><strong>{pct(h.supplier_response_rate)}</strong><span>supplier RFQ response rate</span></div>
        <div><strong>{h.agent_outputs_accepted} / {h.agent_outputs_rejected}</strong><span>agent outputs accepted / rejected</span></div>
        <div><strong>{h.outbound_sent}</strong><span>messages sent (no delivery channel)</span></div>
      </div>
      {c11 && c11.metrics.savings?.length > 0 && (
        <table className="compact">
          <thead><tr><th>Commodity</th><th>Baseline</th><th>Best landed</th><th>Saving/t</th><th>Annual</th><th>Basis</th></tr></thead>
          <tbody>{c11.metrics.savings.map((s: { commodity: string; baseline: number | null; currency: string | null; best_landed: number | null; saving_per_t: number | null; annual_saving: number | null; basis: string; scenario_id: string | null }) => (
            <tr key={s.commodity}><td>{s.commodity}</td><td>{fmtNum(s.baseline)} {s.currency}</td>
              <td>{s.scenario_id ? <Link to={`/landed-cost/${s.scenario_id}`}>{fmtNum(s.best_landed)}</Link> : "—"}</td>
              <td className={s.saving_per_t !== null && s.saving_per_t < 0 ? "down" : ""}>{fmtNum(s.saving_per_t)}</td><td>{fmtNum(s.annual_saving, 0)}</td>
              <td className={`small ${s.basis.startsWith("no baseline recorded") ? "warnText" : "muted"}`}>{s.basis}</td></tr>
          ))}</tbody>
        </table>
      )}
      <h3>Per capability</h3>
      <table className="compact caps">
        <thead><tr><th>ID</th><th>Capability</th><th>Rule</th><th>Feedback</th><th>What it produced</th></tr></thead>
        <tbody>{r.capabilities.map((c) => (
          <tr key={c.id}><td><strong>{c.id}</strong></td><td>{c.name}</td><td className="muted">{c.rule ?? c.source}</td>
            <td>{c.feedback.positive + c.feedback.negative > 0 ? <>{pct(c.feedback.rate)} <span className="muted small">({c.feedback.positive}+ / {c.feedback.negative}−)</span></> : <span className="muted">—</span>}</td>
            <td className="small">{metricText(c) || <span className="muted">{c.metrics.note ?? "no activity yet"}</span>}</td></tr>
        ))}</tbody>
      </table>
      <h3>Per rule</h3>
      <p className="muted small">Human decisions on each mapping rule's capabilities. Rules with little evidence or a low rate are candidates for tuning in the rule table.</p>
      <table className="compact">
        <thead><tr><th>Rule</th><th>Capabilities</th><th>Positive</th><th>Negative</th><th>Rate</th></tr></thead>
        <tbody>{r.rules.map((x) => (
          <tr key={x.rule}><td><strong>{x.rule}</strong></td><td>{x.capabilities.join(", ")}</td><td>{x.positive}</td><td>{x.negative}</td><td>{x.evidence ? pct(x.rate) : <span className="muted">no evidence yet</span>}</td></tr>
        ))}</tbody>
      </table>
      <p className="muted small">Computed {fmtDateTime(r.computed_at)} · ruleset {r.ruleset_version}.</p>
    </div>
  );
}
