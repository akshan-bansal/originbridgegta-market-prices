import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, patch, post } from "../api";
import type {
  ClientDetail, DossierListItem, Matches, MonitorEvent, MonitorRule, Rfq, ScenarioListItem, Supplier,
} from "../types";
import { DemandOutlookCard, TradeCheckCard } from "./Intelligence";
import { Alerts, ClientInbox, Surveillance } from "./Operations";
import { ErrorBox, Loading, Page, StatusBadge, TraceLink, fmtDateTime, fmtNum, useAction, useLoad } from "../ui";

const REC_CLASS: Record<string, string> = { ready: "ok", needs_documents: "warn", do_not_source: "bad" };

export function RecBadge({ rec }: { rec: string }) {
  return <span className={`badge ${REC_CLASS[rec] ?? ""}`}>{rec.replace(/_/g, " ")}</span>;
}

function useClientContext(clientId: string) {
  const client = useLoad(() => get<ClientDetail>(`/clients/${clientId}`), [clientId]);
  const dep = client.data?.deployments.filter((d) => d.status === "approved").at(-1);
  const profile = dep && client.data?.profiles.find((p) => p.id === dep.profile_id);
  const enabled = new Set(dep?.capabilities.map((c) => c.id) ?? []);
  return { client, dep, profile, enabled };
}

function EventRow({ ev, onDone }: { ev: MonitorEvent; onDone: () => void }) {
  const [note, setNote] = useState("");
  const action = useAction();
  async function decide(decision: "acknowledge" | "dismiss") {
    if (await action.run(() => post(`/monitor-events/${ev.id}/decision`, { decision, note: note.trim() || null }))) onDone();
  }
  return (
    <li className={`event ${ev.status}`}>
      <div><StatusBadge status={ev.status} /> {ev.message} <TraceLink type="monitor_event" id={ev.id} /></div>
      {ev.status === "open" ? (
        <div className="row">
          <input className="grow" placeholder="Note (needed to dismiss)" value={note} onChange={(e) => setNote(e.target.value)} aria-label="event note" />
          <button className="small primary" disabled={action.busy} onClick={() => decide("acknowledge")}>Acknowledge</button>
          <button className="small" disabled={action.busy || !note.trim()} onClick={() => decide("dismiss")}>Dismiss</button>
        </div>
      ) : <div className="muted small">{ev.status} by {ev.decided_by} {fmtDateTime(ev.decided_at)}{ev.decision_note && ` — ${ev.decision_note}`}</div>}
      <ErrorBox error={action.error} />
    </li>
  );
}

function Monitoring({ clientId }: { clientId: string }) {
  const events = useLoad(() => get<MonitorEvent[]>(`/clients/${clientId}/monitor-events`), [clientId]);
  const rules = useLoad(() => get<MonitorRule[]>(`/clients/${clientId}/monitor-rules`), [clientId]);
  const evaluate = useAction();
  const [show, setShow] = useState(false);
  const [raised, setRaised] = useState<number>();
  async function run() {
    const out = await evaluate.run(() => post<MonitorEvent[]>(`/clients/${clientId}/monitors/evaluate`));
    if (out) { setRaised(out.length); events.reload(); }
  }
  async function toggle(r: MonitorRule) {
    await patch(`/monitor-rules/${r.id}`, { active: !r.active });
    rules.reload();
  }
  const open = events.data?.filter((e) => e.status === "open").length ?? 0;
  return (
    <div className="card">
      <div className="row between">
        <h2>Price monitoring <small className="muted">C12</small> {open > 0 && <span className="badge warn">{open} open</span>}</h2>
        <div className="row">
          <button className="small" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"} rules ({rules.data?.length ?? 0})</button>
          <button className="small primary" disabled={evaluate.busy} onClick={run}>Check now</button>
        </div>
      </div>
      <ErrorBox error={events.error ?? evaluate.error} />
      {raised !== undefined && <p className="muted small">{raised} new event(s).</p>}
      {show && rules.data && (
        <table className="compact">
          <thead><tr><th>Rule</th><th>Set by</th><th>Active</th></tr></thead>
          <tbody>{rules.data.map((r) => (
            <tr key={r.id}><td>{r.description}</td><td className="small muted">{r.origin}</td>
              <td><input type="checkbox" checked={r.active} onChange={() => toggle(r)} aria-label={`active ${r.description}`} /></td></tr>
          ))}</tbody>
        </table>
      )}
      {events.data && (events.data.length === 0 ? <p className="muted">No events. Rules fire on % moves over their window and on prices above the client's target.</p> : (
        <ul className="events">{events.data.map((ev) => <EventRow key={ev.id} ev={ev} onDone={events.reload} />)}</ul>
      ))}
    </div>
  );
}

function RfqSection({ clientId, commodities, destinations }: { clientId: string; commodities: string[]; destinations: string[] }) {
  const rfqs = useLoad(() => get<Rfq[]>(`/clients/${clientId}/rfqs`), [clientId]);
  const [commodity, setCommodity] = useState(commodities[0] ?? "");
  const [destination, setDestination] = useState(destinations[0] ?? "");
  const [quantity, setQuantity] = useState("");
  const action = useAction();
  const nav = useNavigate();
  async function create(e: React.FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { commodity, destination };
    if (quantity) body.quantity = Number(quantity);
    const r = await action.run(() => post<Rfq>(`/clients/${clientId}/rfqs`, body));
    if (r) nav(`/rfqs/${r.id}`);
  }
  return (
    <div className="card">
      <h2>RFQs <small className="muted">C10</small></h2>
      <form className="row wrap" onSubmit={create}>
        <select value={commodity} onChange={(e) => setCommodity(e.target.value)} aria-label="RFQ commodity">
          {commodities.map((c) => <option key={c}>{c}</option>)}
        </select>
        <select value={destination} onChange={(e) => setDestination(e.target.value)} aria-label="RFQ destination">
          {destinations.map((d) => <option key={d}>{d}</option>)}
        </select>
        <input className="w6" placeholder="Quantity (default: one order)" value={quantity} onChange={(e) => setQuantity(e.target.value)} inputMode="decimal" aria-label="RFQ quantity" />
        <button className="primary" disabled={action.busy || !commodity}>Draft RFQ</button>
      </form>
      <p className="muted small">Drafting never sends anything. Dispatch needs a named approver.</p>
      <ErrorBox error={action.error ?? rfqs.error} />
      {rfqs.data && rfqs.data.length > 0 && (
        <table className="compact">
          <thead><tr><th>Reference</th><th>Quantity</th><th>Destination</th><th>Status</th><th>Created</th></tr></thead>
          <tbody>{rfqs.data.map((r) => (
            <tr key={r.id}><td><Link to={`/rfqs/${r.id}`}>{r.reference}</Link></td><td>{fmtNum(r.quantity, 0)} {r.unit}</td>
              <td>{r.destination}</td><td><StatusBadge status={r.status} /></td><td>{fmtDateTime(r.created_at)}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

function Scenarios({ clientId }: { clientId: string }) {
  const list = useLoad(() => get<ScenarioListItem[]>(`/clients/${clientId}/landed-cost`), [clientId]);
  return (
    <div className="card">
      <h2>Landed-cost tables <small className="muted">C11</small></h2>
      <ErrorBox error={list.error} />
      {list.data && (list.data.length === 0 ? <p className="muted">None yet. Compare an RFQ's quotes to build one.</p> : (
        <table className="compact">
          <thead><tr><th>Name</th><th>Destination</th><th>Best</th><th>Best total</th><th>Target</th></tr></thead>
          <tbody>{list.data.map((s) => (
            <tr key={s.id}><td><Link to={`/landed-cost/${s.id}`}>{s.name}</Link></td><td>{s.destination}</td>
              <td>{s.summary.best ?? "—"}</td><td>{fmtNum(s.summary.best_total)} {s.currency}/t</td><td>{fmtNum(s.summary.target)}</td></tr>
          ))}</tbody>
        </table>
      ))}
    </div>
  );
}

function Dossiers({ clientId, commodities }: { clientId: string; commodities: string[] }) {
  const list = useLoad(() => get<DossierListItem[]>(`/clients/${clientId}/dossiers`), [clientId]);
  const suppliers = useLoad(() => get<Supplier[]>("/suppliers"), []);
  const [sid, setSid] = useState("");
  const action = useAction();
  const nav = useNavigate();
  const relevant = suppliers.data?.filter((s) => s.commodity_codes.some((c) => commodities.includes(c))) ?? [];
  async function build() {
    const d = await action.run(() => post<{ id: string }>(`/clients/${clientId}/dossiers`, { supplier_id: sid || relevant[0]?.id }));
    if (d) nav(`/dossiers/${d.id}`);
  }
  const latest = new Map<string, DossierListItem>();
  list.data?.forEach((d) => { if (!latest.has(d.supplier_id)) latest.set(d.supplier_id, d); });
  return (
    <div className="card">
      <h2>Supplier dossiers <small className="muted">C9</small></h2>
      <div className="row">
        <select value={sid} onChange={(e) => setSid(e.target.value)} aria-label="dossier supplier">
          {relevant.map((s) => <option key={s.id} value={s.id}>{s.legal_name}</option>)}
        </select>
        <button className="primary" disabled={action.busy || relevant.length === 0} onClick={build}>Build dossier</button>
      </div>
      <ErrorBox error={action.error ?? list.error} />
      {latest.size > 0 && (
        <table className="compact">
          <thead><tr><th>Supplier</th><th>Recommendation</th><th>Risk</th><th>Version</th><th>Built</th></tr></thead>
          <tbody>{[...latest.values()].map((d) => (
            <tr key={d.id}><td><Link to={`/dossiers/${d.id}`}>{d.supplier_name}</Link></td><td><RecBadge rec={d.recommendation} /></td>
              <td>{d.risk}</td><td>v{d.version}</td><td>{fmtDateTime(d.created_at)}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

function Matching({ clientId, commodities, enabled }: { clientId: string; commodities: string[]; enabled: boolean }) {
  const [commodity, setCommodity] = useState(commodities[0] ?? "");
  const m = useLoad(() => (enabled && commodity ? get<Matches>(`/clients/${clientId}/matches`, { commodity }) : Promise.resolve(undefined)), [clientId, commodity, enabled]);
  return (
    <div className="card">
      <div className="row between">
        <h2>Matching <small className="muted">C13</small></h2>
        {enabled && <select value={commodity} onChange={(e) => setCommodity(e.target.value)} aria-label="match commodity">
          {commodities.map((c) => <option key={c}>{c}</option>)}</select>}
      </div>
      {!enabled ? <p className="muted">Buyer-supplier matching is not in this client's approved deployment.</p> : (
        <>
          <ErrorBox error={m.error} />
          {m.data && (
            <ol className="matches">
              {m.data.matches.map((x) => (
                <li key={x.name} className={x.excluded ? "excluded" : ""}>
                  <strong>{x.name}</strong> {x.excluded ? <span className="badge bad">excluded</span> : <span className="badge info">{Math.round(x.score * 100)}</span>}
                  {x.excluded && <span className="small"> {x.excluded}</span>}
                  <div className="small muted">{x.reasons.join(" · ")}</div>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </div>
  );
}

export default function Procurement() {
  const { clientId = "" } = useParams();
  const { client, dep, profile, enabled } = useClientContext(clientId);
  const [opsVersion, setOpsVersion] = useState(0);
  if (client.loading && !client.data) return <Loading />;
  if (!client.data) return <ErrorBox error={client.error} />;
  const commodities = profile?.data.demand_lines.map((l) => l.commodity_code) ?? [];
  const destinations = profile?.data.geography?.destinations ?? [];
  return (
    <Page title={<>Procurement · {client.data.name}</>} actions={<>
      <Link className="button" to={`/clients/${clientId}`}>Client</Link>
      <Link className="button" to={`/clients/${clientId}/agents`}>Agents</Link>
    </>}>
      {!dep ? <p className="muted">The client needs an approved deployment first.</p> : (
        <>
          <p className="muted">Deployment v{dep.version}. Every figure links back to the quotes, prices, rates and reference rows it came from.</p>
          {enabled.has("C14") && <Surveillance clientId={clientId} onRun={() => setOpsVersion((v) => v + 1)} />}
          {enabled.has("C12") && <Monitoring key={`m${opsVersion}`} clientId={clientId} />}
          <div className="grid2">
            {enabled.has("C17") && <Alerts clientId={clientId} version={opsVersion} />}
            {enabled.has("C18") && <ClientInbox clientId={clientId} version={opsVersion} />}
          </div>
          <div className="grid2">
            {enabled.has("C10") && <RfqSection clientId={clientId} commodities={commodities} destinations={destinations} />}
            {enabled.has("C11") && <Scenarios clientId={clientId} />}
          </div>
          {(enabled.has("C19") || enabled.has("C20")) && <div className="grid2">
            {enabled.has("C19") && <DemandOutlookCard clientId={clientId} />}
            {enabled.has("C20") && <TradeCheckCard clientId={clientId} />}
          </div>}
          <div className="grid2">
            {enabled.has("C9") && <Dossiers clientId={clientId} commodities={commodities} />}
            <Matching clientId={clientId} commodities={commodities} enabled={enabled.has("C13")} />
          </div>
        </>
      )}
    </Page>
  );
}
