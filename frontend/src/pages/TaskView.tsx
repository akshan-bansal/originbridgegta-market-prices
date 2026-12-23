import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { get, post } from "../api";
import { AnalysisView } from "../components/TaskOutput";
import type { AgentTaskDetail } from "../types";
import { Confidence, ErrorBox, Loading, Page, StatusBadge, TraceLink, fmtDateTime, fmtNum, useAction, useLoad } from "../ui";

function IntakeView({ task }: { task: AgentTaskDetail }) {
  const out = task.output!;
  return (
    <>
      <p className="lead">Extracted {out.fields.length} field(s) from <strong>{String(task.input.document_name)}</strong>.{" "}
        {out.profile_id && <Link to={`/profiles/${out.profile_id}`}>Review and confirm the draft profile →</Link>}</p>
      <table>
        <thead><tr><th>Field</th><th>Value</th><th>Page</th><th>Quote</th><th>Confidence</th></tr></thead>
        <tbody>
          {out.fields.map((f: { path: string; value_json: string; page: number; quote: string; confidence: number }) => (
            <tr key={f.path} className={f.confidence < 0.8 ? "lowconf" : ""}>
              <td><code>{f.path}</code></td><td>{f.value_json}</td><td>p{f.page}</td><td className="small muted">{f.quote}</td><td><Confidence value={f.confidence} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {out.dropped?.length > 0 && <div className="warning">Not used (failed validation): {out.dropped.map((d: { path: string; reason: string }) => `${d.path} (${d.reason})`).join("; ")}</div>}
      {out.questions?.length > 0 && <><h3>Questions for the client</h3><ul>{out.questions.map((q: string) => <li key={q}>{q}</li>)}</ul></>}
    </>
  );
}

function MappingReviewView({ task }: { task: AgentTaskDetail }) {
  const out = task.output!;
  return (
    <>
      <p className="lead">{out.overall_assessment}</p>
      <p><Link to={`/deployments/${task.input.deployment_id}`}>Decide each suggestion on the deployment →</Link></p>
      {out.discarded?.length > 0 && <div className="warning">Discarded as invalid: {out.discarded.map((d: { action: string; capability_id: string; reason: string }) => `${d.action} ${d.capability_id} (${d.reason})`).join("; ")}</div>}
    </>
  );
}

export default function TaskView() {
  const { taskId = "" } = useParams();
  const { data: t, error, loading, reload } = useLoad(() => get<AgentTaskDetail>(`/tasks/${taskId}`), [taskId]);
  const [note, setNote] = useState("");
  const action = useAction();
  const active = t && (t.status === "queued" || t.status === "running");
  useEffect(() => {
    if (!active) return;
    const h = setInterval(reload, 1500);
    return () => clearInterval(h);
  }, [active, reload]);

  async function decide(decision: "approve" | "reject") {
    if (await action.run(() => post(`/tasks/${taskId}/decision`, { decision, note: note.trim() || null }))) reload();
  }
  async function retry() {
    if (await action.run(() => post(`/tasks/${taskId}/retry`))) reload();
  }

  if (loading && !t) return <Loading />;
  if (!t) return <ErrorBox error={error} />;
  const cost = t.model_calls.reduce((s, c) => s + c.cost_usd, 0);
  const b = t.confidence_breakdown;

  return (
    <Page
      title={<>{t.agent} task <StatusBadge status={t.status} />{b?.low_confidence && <span className="badge bad">low confidence</span>}</>}
      actions={<>
        {t.client_id && <Link className="button" to={`/clients/${t.client_id}/agents`}>Client agents</Link>}
        {t.output && <Link className="button" to={`/provenance/agent_task/${t.id}`}>Provenance</Link>}
      </>}
    >
      <p className="muted">
        Created by {t.created_by} {fmtDateTime(t.created_at)} · attempt {t.attempts} of {t.max_attempts}
        {t.model && <> · model <code>{t.model}</code></>}{t.prompt_hash && <> · prompt <code title={t.prompt_hash}>{t.prompt_hash.slice(0, 12)}</code></>}
        {t.decided_by && <> · {t.status} by {t.decided_by} {fmtDateTime(t.decided_at)}{t.decision_note && <> ("{t.decision_note}")</>}</>}
      </p>
      {active && <div className="warning">Running… this page refreshes itself.</div>}
      {t.last_error && <div className="error">{t.status === "queued" ? "Will retry" : "Failed"}: {t.last_error}{t.next_attempt_at && t.status === "queued" && <> (next attempt {fmtDateTime(t.next_attempt_at)})</>}</div>}

      {t.status === "needs_review" && (
        <div className="card decision">
          <h2>Your decision</h2>
          <p className="muted small">Nothing this agent produced is used until a person approves it. Rejecting needs a note.</p>
          <div className="row">
            <input className="grow" placeholder="Note" value={note} onChange={(e) => setNote(e.target.value)} aria-label="decision note" />
            <button className="primary" disabled={action.busy} onClick={() => decide("approve")}>Approve</button>
            <button className="danger" disabled={action.busy || !note.trim()} onClick={() => decide("reject")}>Reject</button>
          </div>
          <ErrorBox error={action.error} />
        </div>
      )}
      {t.status === "failed" && (
        <div className="row"><button onClick={retry} disabled={action.busy}>Retry</button><ErrorBox error={action.error} /></div>
      )}

      {t.confidence !== null && (
        <div className="stats">
          <div><strong><Confidence value={t.confidence} /></strong><span>overall confidence</span></div>
          {b && <>
            <div><strong>{t.review?.verdict}</strong><span>reviewer verdict ({Math.round(b.reviewer_score * 100)}%)</span></div>
            <div><strong>{Math.round(b.citation_validity * 100)}%</strong><span>claims with valid citations</span></div>
            <div><strong>{Math.round(b.data_quality * 100)}%</strong><span>source quality &amp; freshness</span></div>
          </>}
          <div><strong>${cost.toFixed(4)}</strong><span>{t.model_calls.length} model call(s)</span></div>
        </div>
      )}

      {t.output && (
        <div className="card">
          <h2>Output</h2>
          {t.agent === "intake" ? <IntakeView task={t} /> : t.agent === "mapping_reviewer" ? <MappingReviewView task={t} /> : <AnalysisView task={t} />}
        </div>
      )}

      {t.review && t.review.issues.length > 0 && (
        <div className="card"><h2>Reviewer issues</h2><ul>{t.review.issues.map((i) => <li key={i}>{i}</li>)}</ul></div>
      )}

      <div className="card">
        <h2>Model calls</h2>
        {t.model_calls.length === 0 ? <p className="muted">None yet.</p> : (
          <table className="compact">
            <thead><tr><th>When</th><th>Class</th><th>Provider</th><th>Model</th><th>Status</th><th>Stop</th><th>In</th><th>Out</th><th>Cache read</th><th>Cost</th><th>Latency</th></tr></thead>
            <tbody>
              {t.model_calls.map((c) => (
                <tr key={c.id}>
                  <td>{fmtDateTime(c.ts)}</td><td>{c.task_class}</td><td>{c.provider}</td><td><code>{c.model}</code></td>
                  <td><StatusBadge status={c.status === "ok" ? "completed" : c.status} /></td><td>{c.stop_reason ?? "—"}</td>
                  <td>{fmtNum(c.input_tokens, 0)}</td><td>{fmtNum(c.output_tokens, 0)}</td><td>{fmtNum(c.cache_read_tokens, 0)}</td>
                  <td>${c.cost_usd.toFixed(4)}</td><td>{c.latency_ms} ms</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <p className="muted small">Input: <code>{JSON.stringify(Object.fromEntries(Object.entries(t.input).filter(([k]) => !["text", "pdf_base64"].includes(k))))}</code> · idempotency key <code>{t.idempotency_key}</code>{t.output && <> · <TraceLink type="agent_task" id={t.id}>trace inputs</TraceLink></>}</p>
    </Page>
  );
}
