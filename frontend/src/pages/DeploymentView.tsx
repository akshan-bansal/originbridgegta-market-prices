import { useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { get, post } from "../api";
import { CAPABILITY_COUNT } from "../types";
import type { AgentTaskDetail, Deployment, EnabledCapability, MapChanges, MappingSuggestion } from "../types";
import { Confidence, ErrorBox, Loading, Page, StatusBadge, TierBadge, fmtDateTime, useAction, useLoad } from "../ui";
import { Outcomes } from "./Operations";

const PHASES: Record<number, string> = {
  1: "Phase 1 · Data foundation", 2: "Phase 2 · Agents", 3: "Phase 3 · Procurement intelligence", 4: "Phase 4 · Operations",
  5: "Phase 5 · Market and trade intelligence",
};

function ConfigView({ config }: { config: Record<string, unknown> }) {
  const entries = Object.entries(config);
  if (entries.length === 0) return <span className="muted">—</span>;
  return (
    <dl className="config">
      {entries.map(([k, v]) => (
        <div key={k}><dt>{k}</dt><dd>{Array.isArray(v) ? (v.length ? v.map((x) => typeof x === "object" ? JSON.stringify(x) : String(x)).join(", ") : "—") : typeof v === "object" && v !== null ? JSON.stringify(v) : String(v ?? "—")}</dd></div>
      ))}
    </dl>
  );
}

function SuggestionRow({ s, canDecide, onDone }: { s: MappingSuggestion; canDecide: boolean; onDone: () => void }) {
  const [note, setNote] = useState("");
  const action = useAction();
  async function decide(decision: "accept" | "reject") {
    if (await action.run(() => post(`/mapping-suggestions/${s.id}/decision`, { decision, note: note.trim() || null }))) onDone();
  }
  return (
    <li>
      <div><strong>{s.action.replace("_", " ")} {s.capability_id}</strong>{s.tier && <> at <TierBadge tier={s.tier} /></>} <Confidence value={s.confidence} /> <StatusBadge status={s.status} />
        {s.decided_by && <span className="muted small"> by {s.decided_by}</span>}</div>
      <div>{s.justification}</div>
      {s.status === "pending" && canDecide && (
        <div className="row">
          <input className="grow" placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} aria-label="suggestion note" />
          <button className="small primary" disabled={action.busy} onClick={() => decide("accept")}>Accept</button>
          <button className="small danger" disabled={action.busy} onClick={() => decide("reject")}>Reject</button>
        </div>
      )}
      <ErrorBox error={action.error} />
    </li>
  );
}

/** LLM mapping reviewer: suggestions only; a person accepts or rejects each one. */
function LlmReview({ d, onChange }: { d: Deployment; onChange: () => void }) {
  const sugs = useLoad(() => get<MappingSuggestion[]>(`/deployments/${d.id}/suggestions`), [d.id]);
  const action = useAction();
  const [task, setTask] = useState<AgentTaskDetail>();
  async function run() {
    const t = await action.run(() => post<AgentTaskDetail>(`/deployments/${d.id}/llm-review`));
    if (t) { setTask(t); sugs.reload(); }
  }
  const list = sugs.data ?? [];
  return (
    <div className="card">
      <div className="row between">
        <h2>LLM mapping review</h2>
        {d.status === "proposed" && <button disabled={action.busy} onClick={run}>{action.busy ? "Reviewing…" : list.length ? "Review again" : "Ask the reviewer"}</button>}
      </div>
      <p className="muted small">A Claude reviewer reads the profile and this rule-based mapping and suggests additions, removals or tier changes. Nothing is applied until you accept a suggestion, and only while the deployment is proposed.</p>
      <ErrorBox error={action.error ?? sugs.error} />
      {task?.output && <p><em>{task.output.overall_assessment}</em> <Link to={`/tasks/${task.id}`}>task</Link></p>}
      {list.length === 0 ? <p className="muted">No suggestions yet.</p> : (
        <ul className="suggestions">
          {list.map((s) => <SuggestionRow key={s.id} s={s} canDecide={d.status === "proposed"} onDone={() => { sugs.reload(); onChange(); }} />)}
        </ul>
      )}
    </div>
  );
}

function CapabilityRow({ c }: { c: EnabledCapability }) {
  const triggers = Object.entries(c.triggered_by);
  return (
    <tr>
      <td><strong>{c.id}</strong></td>
      <td>{c.name}</td>
      <td><TierBadge tier={c.tier} /></td>
      <td><StatusBadge status={c.status} /></td>
      <td>
        {c.reason}
        {c.rule && <small className="muted"> · rule {c.rule}</small>}
        {c.source === "llm_review" && <span className="badge info">from LLM review</span>}
        {triggers.length > 0 && (
          <ul className="evidence">{triggers.map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul>
        )}
      </td>
      <td><ConfigView config={c.config} /></td>
    </tr>
  );
}

/** What a re-mapping changes against the approved deployment. Nothing changes until this version is approved. */
export function ChangesCard({ changes }: { changes: MapChanges }) {
  const c = changes;
  const none = !c.added.length && !c.removed.length && !c.tier_changed.length;
  return (
    <div className="card">
      <h2>Changes from approved v{c.compared_with.version}</h2>
      {c.ruleset_changed && <p className="small">Ruleset {c.compared_with.ruleset_version} → this proposal's ruleset.</p>}
      {none ? <p className="muted">Same capabilities and tiers as the approved deployment.</p> : (
        <ul className="kv">
          {c.added.map((a) => <li key={a.id}><span className="badge ok">adds</span> <strong>{a.id}</strong> {a.name} — {a.reason}{a.rule && <span className="muted"> ({a.rule})</span>}</li>)}
          {c.removed.map((a) => <li key={a.id}><span className="badge bad">removes</span> <strong>{a.id}</strong> {a.name}</li>)}
          {c.tier_changed.map((a) => <li key={a.id}><span className="badge warn">tier</span> <strong>{a.id}</strong> {a.from} → {a.to}</li>)}
        </ul>
      )}
      <p className="muted small">The approved deployment keeps running unchanged until someone approves this version.</p>
    </div>
  );
}

export default function DeploymentView() {
  const { deploymentId = "" } = useParams();
  const location = useLocation();
  const state = location.state as { warnings?: string[]; changes?: MapChanges | null } | null;
  const warnings = state?.warnings ?? [];
  const changes = state?.changes ?? null;
  const { data: d, error, loading, reload } = useLoad(() => get<Deployment>(`/deployments/${deploymentId}`), [deploymentId]);
  const [note, setNote] = useState("");
  const [provisioned, setProvisioned] = useState<{ type: string; code: string; action: string }[]>();
  const action = useAction();

  async function decide(decision: "approve" | "reject") {
    const out = await action.run(() => post<{ deployment: Deployment; provisioned: { type: string; code: string; action: string }[] }>(
      `/deployments/${deploymentId}/decision`, { decision, note: note.trim() || null }));
    if (out) { setProvisioned(out.provisioned); reload(); }
  }

  if (loading && !d) return <Loading />;
  if (!d) return <ErrorBox error={error} />;
  const byPhase = [1, 2, 3, 4, 5].map((ph) => [ph, d.capabilities.filter((c) => c.phase === ph)] as const).filter(([, cs]) => cs.length);
  const planned = d.capabilities.filter((c) => c.status === "planned").length;

  return (
    <Page
      title={<>Deployment v{d.version} <StatusBadge status={d.status} /></>}
      actions={<>
        <Link className="button" to={`/clients/${d.client_id}`}>Client</Link>
        <Link className="button" to={`/profiles/${d.profile_id}`}>Profile</Link>
        <Link className="button" to={`/provenance/client_deployment/${d.id}`}>Provenance</Link>
      </>}
    >
      <p className="muted">
        Ruleset {d.ruleset_version} · proposed by {d.created_by} {fmtDateTime(d.created_at)}
        {d.decided_by && <> · {d.status} by {d.decided_by} {fmtDateTime(d.decided_at)}{d.decision_note && <> ("{d.decision_note}")</>}</>}
      </p>
      {warnings.map((w) => <div key={w} className="warning">{w}</div>)}
      {changes && d.status === "proposed" && <ChangesCard changes={changes} />}

      <div className="card summary">
        <h2>Summary for the client</h2>
        {d.client_summary.split("\n").map((l, i) => <p key={i}>{l}</p>)}
      </div>

      <div className="stats">
        <div><strong>{d.capabilities.length}</strong><span>of {CAPABILITY_COUNT} enabled</span></div>
        <div><strong>{d.capabilities.length - planned}</strong><span>built today</span></div>
        <div><strong>{planned}</strong><span>planned (later milestones)</span></div>
        <div><strong>{d.excluded.length}</strong><span>left off</span></div>
      </div>

      {byPhase.map(([ph, caps]) => (
        <div className="card" key={ph}>
          <h2>{PHASES[ph]}</h2>
          <table className="caps">
            <thead><tr><th>ID</th><th>Capability</th><th>Tier</th><th>Status</th><th>Reason</th><th>Config</th></tr></thead>
            <tbody>{caps.map((c) => <CapabilityRow key={c.id} c={c} />)}</tbody>
          </table>
        </div>
      ))}

      <div className="card">
        <h2>Not switched on</h2>
        {d.excluded.length === 0 ? <p className="muted">Every capability is enabled.</p> : (
          <table>
            <thead><tr><th>ID</th><th>Capability</th><th>Why not</th></tr></thead>
            <tbody>{d.excluded.map((x) => <tr key={x.id}><td><strong>{x.id}</strong></td><td>{x.name}</td><td>{x.reason}</td></tr>)}</tbody>
          </table>
        )}
      </div>

      {d.status === "approved" && <Outcomes deploymentId={d.id} />}

      <LlmReview d={d} onChange={reload} />

      <div className="grid2">
        <div className="card">
          <h2>Signals</h2>
          <table>
            <tbody>
              {Object.entries(d.signals).map(([k, s]) => (
                <tr key={k}><td><code>{k}</code></td><td>{s.value ? <span className="badge ok">yes</span> : <span className="badge muted">no</span>}</td><td>{s.evidence}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h2>Approval rules</h2>
          <ConfigView config={d.approval_rules} />
        </div>
      </div>

      {d.status === "proposed" && (
        <div className="card decision">
          <h2>Decision</h2>
          <label className="field">
            <span>Note (required to reject)</span>
            <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
          </label>
          <ErrorBox error={action.error} />
          <div className="row">
            <button className="primary" disabled={action.busy} onClick={() => decide("approve")}>Approve deployment</button>
            <button className="danger" disabled={action.busy || !note.trim()} onClick={() => decide("reject")}>Reject</button>
            <span className="muted">Approving provisions the commodity registry for the client's demand lines.</span>
          </div>
        </div>
      )}
      {provisioned && (
        <div className="card">
          <h2>Provisioned</h2>
          {provisioned.length === 0 ? <p className="muted">Nothing new to provision.</p> : (
            <ul>{provisioned.map((p, i) => <li key={i}>{p.type.replace("_", " ")} {p.code}: {p.action}</li>)}</ul>
          )}
        </div>
      )}
    </Page>
  );
}
