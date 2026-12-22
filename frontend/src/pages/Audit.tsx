import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { get } from "../api";
import type { AuditEntry } from "../types";
import { ErrorBox, Loading, Page, fmtDateTime, useAction, useLoad } from "../ui";

interface ChainReport { ok: boolean; entries: number; first_bad_seq: number | null; reason: string | null }

/** Fields whose value changed between before and after snapshots. */
export function changedKeys(before: Record<string, unknown> | null, after: Record<string, unknown> | null): string[] {
  const keys = new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})]);
  return [...keys].filter((k) => JSON.stringify(before?.[k]) !== JSON.stringify(after?.[k]));
}

function Entry({ e }: { e: AuditEntry }) {
  const [open, setOpen] = useState(false);
  const changed = e.before ? changedKeys(e.before, e.after) : [];
  return (
    <>
      <tr onClick={() => setOpen(!open)} className="clickable">
        <td>{e.seq}</td><td>{fmtDateTime(e.ts)}</td>
        <td>{e.actor} <span className="badge muted">{e.actor_type}</span></td>
        <td><code>{e.action}</code></td>
        <td>{e.entity_type} <code className="muted">{e.entity_id.slice(0, 8)}</code></td>
        <td>{e.note ?? (changed.length ? <span className="muted">changed: {changed.join(", ")}</span> : "")}</td>
      </tr>
      {open && (
        <tr className="expanded">
          <td colSpan={6}>
            <div className="grid2">
              <div><strong>Before</strong><pre>{e.before ? JSON.stringify(e.before, null, 1) : "—"}</pre></div>
              <div><strong>After</strong><pre>{e.after ? JSON.stringify(e.after, null, 1) : "—"}</pre></div>
            </div>
            <p className="muted small">entity {e.entity_id} · prev hash <code>{e.prev_hash.slice(0, 16)}…</code> · hash <code>{e.hash.slice(0, 16)}…</code></p>
          </td>
        </tr>
      )}
    </>
  );
}

export default function Audit() {
  const [params, setParams] = useSearchParams();
  const filters = { entity_type: params.get("entity_type") ?? "", entity_id: params.get("entity_id") ?? "", action: params.get("action") ?? "" };
  const [draft, setDraft] = useState(filters);
  const { data, error, loading } = useLoad(() => get<AuditEntry[]>("/audit", { ...filters, limit: 500 }),
    [filters.entity_type, filters.entity_id, filters.action]);
  const [report, setReport] = useState<ChainReport>();
  const verify = useAction();

  return (
    <Page
      title="Audit log"
      actions={<button onClick={async () => setReport(await verify.run(() => get<ChainReport>("/audit/verify")))} disabled={verify.busy}>Verify hash chain</button>}
    >
      {report && (
        <div className={report.ok ? "success" : "error"} role="status">
          {report.ok ? `Chain intact: ${report.entries} entries verified.` : `Chain broken at entry ${report.first_bad_seq}: ${report.reason}`}
        </div>
      )}
      <ErrorBox error={verify.error} />
      <form className="row" onSubmit={(e) => { e.preventDefault(); setParams(Object.fromEntries(Object.entries(draft).filter(([, v]) => v))); }}>
        <input placeholder="entity type" value={draft.entity_type} onChange={(e) => setDraft({ ...draft, entity_type: e.target.value })} aria-label="entity type" />
        <input placeholder="entity id" value={draft.entity_id} onChange={(e) => setDraft({ ...draft, entity_id: e.target.value })} aria-label="entity id" />
        <input placeholder="action, e.g. deployment.approved" value={draft.action} onChange={(e) => setDraft({ ...draft, action: e.target.value })} aria-label="action" />
        <button>Filter</button>
        <button type="button" className="link" onClick={() => { setDraft({ entity_type: "", entity_id: "", action: "" }); setParams({}); }}>Clear</button>
      </form>
      <p className="muted small">Append-only: entries cannot be edited or deleted. Click a row to see before/after.</p>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : (
        <table className="audit">
          <thead><tr><th>#</th><th>When</th><th>Actor</th><th>Action</th><th>Entity</th><th>Note / change</th></tr></thead>
          <tbody>{data?.map((e) => <Entry key={e.seq} e={e} />)}</tbody>
        </table>
      )}
    </Page>
  );
}
