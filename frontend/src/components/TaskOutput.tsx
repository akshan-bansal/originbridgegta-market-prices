import { Link } from "react-router-dom";
import type { AgentTask, AnalysisOutput, Citation } from "../types";
import { Confidence } from "../ui";

/** Citation id ("observation:<uuid>") -> link to its provenance (or the supplier list), with a readable label. */
export function CitationLink({ id, citations }: { id: string; citations: Citation[] }) {
  const c = citations.find((x) => x.id === id);
  const [type, ...rest] = id.split(":");
  const entityId = rest.join(":");
  const label = c?.label ?? id;
  const traceable = ["observation", "client_deployment", "demand_profile", "agent_task", "commodity", "ingestion_run"].includes(type);
  if (!c) return <span className="badge bad" title="Not found in the facts the agent used">{id}</span>;
  return traceable
    ? <Link className="cite" to={`/provenance/${type}/${entityId}`} title={id}>{label}</Link>
    : <span className="cite" title={id}>{label}</span>;
}

export function AnalysisView({ task }: { task: AgentTask }) {
  const out = task.output as AnalysisOutput;
  const checks = new Map((task.review?.finding_checks ?? []).map((c) => [c.index, c]));
  return (
    <>
      <p className="lead">{out.summary}</p>
      <h3>Findings</h3>
      <table className="findings">
        <thead><tr><th>Finding</th><th>Agent conf.</th><th>Reviewer</th><th>Evidence</th></tr></thead>
        <tbody>
          {out.findings.map((f, i) => {
            const chk = checks.get(i);
            return (
              <tr key={i} className={chk && !chk.supported ? "lowconf" : ""}>
                <td>{f.statement}</td>
                <td><Confidence value={f.confidence} /></td>
                <td>{chk ? <span className={`badge ${chk.supported ? "ok" : "bad"}`} title={chk.note}>{chk.supported ? "supported" : "unsupported"}</span> : "—"}</td>
                <td className="evidence-cell">{f.evidence.length ? f.evidence.map((e) => <div key={e}><CitationLink id={e} citations={task.citations} /></div>) : <span className="badge bad">no evidence</span>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {out.recommendations.length > 0 && (
        <>
          <h3>Recommendations</h3>
          <ul className="recs">
            {out.recommendations.map((r, i) => (
              <li key={i}>
                <strong>{r.action}</strong> <span className="muted">{r.rationale}</span>
                <div className="small">{r.evidence.map((e) => <span key={e} className="cite-inline"><CitationLink id={e} citations={task.citations} /></span>)}</div>
              </li>
            ))}
          </ul>
        </>
      )}
      {out.caveats.length > 0 && (
        <>
          <h3>Caveats</h3>
          <ul>{out.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </>
      )}
    </>
  );
}
