import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get } from "../api";
import type { Observation, ProvenanceNode } from "../types";
import { ErrorBox, Loading, Page, fmtDateTime, useLoad } from "../ui";

const ENTITY_TYPES = ["observation", "ingestion_run", "client_deployment", "demand_profile", "commodity", "agent_task", "supplier_dossier", "rfq", "rfq_quote", "landed_cost_scenario", "monitor_event", "monitor_rule", "fx_rate"];

function Details({ details }: { details: Record<string, unknown> }) {
  const entries = Object.entries(details);
  if (!entries.length) return null;
  return (
    <dl className="config">
      {entries.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{typeof v === "object" ? <code>{JSON.stringify(v)}</code> : String(v)}</dd></div>)}
    </dl>
  );
}

export function TreeNode({ node, root = false }: { node: ProvenanceNode; root?: boolean }) {
  return (
    <li className={root ? "root" : ""}>
      <div className="node">
        <span className="badge info">{node.entity_type}</span>{" "}
        <Link to={`/provenance/${node.entity_type}/${node.entity_id}`}><code>{node.entity_id}</code></Link>
        {node.detail && <span className="muted"> · {node.detail}</span>}
        {node.truncated && <span className="muted"> · (truncated)</span>}
        {node.derivations.length === 0 && !node.truncated && <span className="muted"> · origin</span>}
      </div>
      {node.derivations.map((d, i) => (
        <div className="derivation" key={i}>
          <div>
            ← <strong>{d.transform}</strong> <small className="muted">v{d.transform_version} · {fmtDateTime(d.created_at)}</small>
            {d.model && <> · model <code>{d.model}</code></>}
            {d.prompt_hash && <> · prompt <code title={d.prompt_hash}>{d.prompt_hash.slice(0, 12)}</code></>}
          </div>
          <Details details={d.details} />
          {d.inputs.length > 0 && <ul className="tree">{d.inputs.map((n, j) => <TreeNode key={j} node={n} />)}</ul>}
        </div>
      ))}
    </li>
  );
}

function ObservationHeader({ id }: { id: string }) {
  const { data } = useLoad(() => get<Observation>(`/observations/${id}`), [id]);
  if (!data) return null;
  return (
    <div className="card">
      <h2>{data.commodity_code} {data.region} {data.metric}: {data.value?.toLocaleString()} {data.currency}/{data.unit}</h2>
      <p className="muted">Observed {data.observed_at?.slice(0, 10)} · status {data.status} · file row {data.row_number ?? "—"}{data.reviewed_by && <> · reviewed by {data.reviewed_by}: "{data.review_note}"</>}</p>
      <details><summary>Raw input row</summary><pre>{JSON.stringify(data.raw, null, 1)}</pre></details>
    </div>
  );
}

export default function Provenance() {
  const { entityType = "", entityId = "" } = useParams();
  const nav = useNavigate();
  const [form, setForm] = useState({ type: entityType || "observation", id: entityId });
  const tree = useLoad(
    () => (entityType && entityId ? get<ProvenanceNode>(`/provenance/${entityType}/${entityId}`) : Promise.resolve(undefined)),
    [entityType, entityId],
  );

  return (
    <Page title="Provenance">
      <form className="row" onSubmit={(e) => { e.preventDefault(); nav(`/provenance/${form.type}/${form.id.trim()}`); }}>
        <select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })} aria-label="entity type">
          {ENTITY_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
        <input placeholder="entity id" value={form.id} onChange={(e) => setForm({ ...form, id: e.target.value })} aria-label="entity id" className="grow" />
        <button>Trace</button>
      </form>
      {entityType === "observation" && entityId && <ObservationHeader id={entityId} />}
      {entityType && entityId && (
        <div className="card">
          <ErrorBox error={tree.error} />
          {tree.loading && !tree.data ? <Loading what="Tracing" /> : tree.data && <ul className="tree"><TreeNode node={tree.data} root /></ul>}
          <p className="muted small"><Link to={`/audit?entity_type=${entityType}&entity_id=${entityId}`}>Audit history for this {entityType}</Link></p>
        </div>
      )}
    </Page>
  );
}
