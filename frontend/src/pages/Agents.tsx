import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post } from "../api";
import type { AgentTask, ClientAgent, ClientDetail, Commodity } from "../types";
import { Confidence, ErrorBox, Loading, Page, StatusBadge, fmtDateTime, useAction, useLoad } from "../ui";

const ACTIVE = new Set(["queued", "running"]);

export function TaskTable({ tasks, showClient = false }: { tasks: AgentTask[]; showClient?: boolean }) {
  if (tasks.length === 0) return <p className="muted">No agent tasks yet.</p>;
  return (
    <table>
      <thead><tr><th>Agent</th>{showClient && <th>Client</th>}<th>Status</th><th>Confidence</th><th>Input</th><th>Created</th><th>By</th></tr></thead>
      <tbody>
        {tasks.map((t) => (
          <tr key={t.id}>
            <td><Link to={`/tasks/${t.id}`}>{t.agent}</Link></td>
            {showClient && <td>{t.client_id ? <Link to={`/clients/${t.client_id}`}>{t.client_id.slice(0, 8)}</Link> : "—"}</td>}
            <td><StatusBadge status={t.status} />{t.confidence_breakdown?.low_confidence && <span className="badge bad">low confidence</span>}</td>
            <td>{t.status === "needs_review" || t.status === "approved" || t.status === "rejected" ? <Confidence value={t.confidence} /> : "—"}</td>
            <td className="small">{Object.keys(t.input).length ? Object.entries(t.input).filter(([k]) => !["text", "pdf_base64", "document_sha256"].includes(k)).map(([k, v]) => `${k}: ${String(v)}`).join("; ") : "defaults"}</td>
            <td>{fmtDateTime(t.created_at)}</td><td>{t.created_by}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RunCard({ a, clientId, commodities, onRun }: { a: ClientAgent; clientId: string; commodities: string[]; onRun: () => void }) {
  const [commodity, setCommodity] = useState("");
  const [question, setQuestion] = useState("");
  const action = useAction();
  const nav = useNavigate();
  async function run() {
    const input: Record<string, string> = {};
    if (commodity) input.commodity = commodity;
    if (question.trim()) input.question = question.trim();
    const t = await action.run(() => post<AgentTask>(`/clients/${clientId}/tasks`, { agent: a.name, input, idempotency_key: crypto.randomUUID() }));
    if (t) { onRun(); nav(`/tasks/${t.id}`); }
  }
  return (
    <div className={`card agent ${a.enabled ? "" : "disabled"}`}>
      <div className="row between"><h3>{a.title} <small className="muted">{a.capability_id}</small></h3>
        {a.enabled ? <span className="badge ok">enabled</span> : <span className="badge muted">not in deployment</span>}</div>
      <p className="muted small">{a.description}</p>
      {a.enabled && (
        <div className="stack">
          {"commodity" in a.input_schema && (
            <select value={commodity} onChange={(e) => setCommodity(e.target.value)} aria-label={`${a.name} commodity`}>
              <option value="">All demand lines</option>
              {commodities.map((c) => <option key={c}>{c}</option>)}
            </select>
          )}
          <input placeholder="Optional question" value={question} onChange={(e) => setQuestion(e.target.value)} aria-label={`${a.name} question`} />
          <ErrorBox error={action.error} />
          <button className="primary" disabled={action.busy} onClick={run}>{action.busy ? "Starting…" : `Run ${a.title.toLowerCase()}`}</button>
        </div>
      )}
    </div>
  );
}

export default function Agents() {
  const { clientId = "" } = useParams();
  const client = useLoad(() => get<ClientDetail>(`/clients/${clientId}`), [clientId]);
  const agents = useLoad(() => get<ClientAgent[]>(`/clients/${clientId}/agents`), [clientId]);
  const tasks = useLoad(() => get<AgentTask[]>("/tasks", { client_id: clientId }), [clientId]);
  const commodities = useLoad(() => get<Commodity[]>("/commodities"), []);

  // Poll while anything is queued or running.
  const anyActive = tasks.data?.some((t) => ACTIVE.has(t.status));
  useEffect(() => {
    if (!anyActive) return;
    const h = setInterval(tasks.reload, 2000);
    return () => clearInterval(h);
  }, [anyActive, tasks.reload]);

  if (client.loading && !client.data) return <Loading />;
  const latest = client.data?.profiles.filter((p) => p.status === "confirmed").pop() ?? client.data?.profiles.at(-1);
  const codes = latest?.data.demand_lines.map((l) => l.commodity_code) ?? commodities.data?.map((c) => c.code) ?? [];

  return (
    <Page title={<>Agents · {client.data?.name}</>} actions={<>
      <Link className="button" to={`/clients/${clientId}`}>Client</Link>
      <Link className="button" to={`/clients/${clientId}/procurement`}>Procurement</Link>
    </>}>
      <p className="muted">Agents only run if the client's approved deployment enables their capability. Agents read our data through read-only tools; every output is checked by an independent reviewer, scored, and waits for a person to approve it.</p>
      <ErrorBox error={agents.error ?? client.error} />
      <div className="grid4">
        {agents.data?.map((a) => <RunCard key={a.name} a={a} clientId={clientId} commodities={codes} onRun={tasks.reload} />)}
      </div>
      <div className="card">
        <h2>Tasks</h2>
        <ErrorBox error={tasks.error} />
        {tasks.data && <TaskTable tasks={tasks.data} />}
      </div>
    </Page>
  );
}

export function TaskList() {
  const [status, setStatus] = useState("");
  const tasks = useLoad(() => get<AgentTask[]>("/tasks", { status }), [status]);
  return (
    <Page title="Agent tasks" actions={
      <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="status filter">
        <option value="">All statuses</option>
        {["needs_review", "queued", "running", "approved", "rejected", "failed"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
      </select>}>
      <ErrorBox error={tasks.error} />
      {tasks.loading && !tasks.data ? <Loading /> : tasks.data && <TaskTable tasks={tasks.data} showClient />}
    </Page>
  );
}
