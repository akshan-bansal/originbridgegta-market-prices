import { useState } from "react";
import { Link } from "react-router-dom";
import { get, post, put } from "../api";
import type { UsageClient } from "../types";
import { ErrorBox, Loading, Page, fmtDate, fmtNum, useAction, useLoad } from "../ui";

interface UsageOut { since: string; provider: string; clients: UsageClient[] }

function BudgetEditor({ c, onSaved }: { c: UsageClient; onSaved: () => void }) {
  const [value, setValue] = useState(String(c.budget_usd ?? ""));
  const action = useAction();
  async function save() {
    const ok = await action.run(() => put(`/clients/${c.client_id}/budget`, { monthly_limit_usd: Number(value) }));
    if (ok) onSaved();
  }
  return (
    <div className="row">
      <input className="w4" value={value} onChange={(e) => setValue(e.target.value)} aria-label={`budget for ${c.client}`} inputMode="decimal" />
      <button className="small" disabled={action.busy || isNaN(Number(value))} onClick={save}>Set</button>
      <ErrorBox error={action.error} />
    </div>
  );
}

export default function Usage() {
  const { data, error, loading, reload } = useLoad(() => get<UsageOut>("/usage"), []);
  const process = useAction();
  return (
    <Page title="Model usage & budgets" actions={
      <button disabled={process.busy} onClick={async () => { await process.run(() => post("/tasks/process-due")); reload(); }}>Run due retries</button>}>
      <ErrorBox error={error ?? process.error} />
      {loading && !data ? <Loading /> : data && (
        <>
          <p className="muted">Since {fmtDate(data.since)} · provider <code>{data.provider}</code>{data.provider === "mock" && " (deterministic, free; costs shown are what the same tokens would cost on the routed model)"}.</p>
          <table>
            <thead><tr><th>Client</th><th>Calls</th><th>Input tokens</th><th>Output tokens</th><th>Spent (USD)</th><th>Monthly budget (USD)</th><th>Remaining</th><th>By model / class</th></tr></thead>
            <tbody>
              {data.clients.map((c) => (
                <tr key={c.client_id ?? "none"}>
                  <td>{c.client_id ? <Link to={`/clients/${c.client_id}/agents`}>{c.client}</Link> : c.client}</td>
                  <td>{c.calls}</td><td>{fmtNum(c.input_tokens, 0)}</td><td>{fmtNum(c.output_tokens, 0)}</td>
                  <td>${c.cost_usd.toFixed(4)}</td>
                  <td>{c.client_id ? <BudgetEditor c={c} onSaved={reload} /> : "—"}</td>
                  <td className={c.remaining_usd !== undefined && c.remaining_usd <= 0 ? "down" : ""}>{c.remaining_usd === undefined ? "—" : `$${c.remaining_usd.toFixed(4)}`}</td>
                  <td className="small">{c.breakdown.map((b) => `${b.model} ${b.task_class}: ${b.calls} ($${b.cost_usd.toFixed(4)})`).join("; ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Page>
  );
}
