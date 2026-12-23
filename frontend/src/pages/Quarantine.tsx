import { useState } from "react";
import { get, post } from "../api";
import type { CrossCheck, Observation } from "../types";
import { ErrorBox, Loading, Page, TraceLink, fmtDate, fmtNum, useAction, useLoad } from "../ui";

// Mirrors backend validate.OVERRIDABLE: only these issues can be accepted by a reviewer.
export const OVERRIDABLE = new Set(["outlier", "stale", "duplicate_existing", "conflicting_existing", "date_in_future",
  "source_disagreement"]);

export function canAccept(o: Observation): boolean {
  return !o.issues.some((i) => (i.severity ?? "error") === "error" && !OVERRIDABLE.has(i.code));
}

/** What the second-source check (C21) compared this row with. */
export function CrossCheckDetail({ cc }: { cc: CrossCheck }) {
  if (cc.status !== "disagrees" && cc.status !== "agrees") return null;
  return (
    <div className="small muted cross-check">
      Second source ({cc.basis === "move" ? "moves" : "levels"}, band ±{cc.band}{cc.unit === "pct" ? "%" : " pts"}):{" "}
      {cc.compared_with.map((c, k) => (
        <span key={k}>{k > 0 && "; "}{c.source}{c.region ? ` ${c.region}` : ""}
          {c.move_pct !== undefined ? ` moved ${c.move_pct >= 0 ? "+" : ""}${c.move_pct}% (${c.from} to ${c.to})` : ` ${fmtNum(c.value)} on ${c.observed_at}`}
          {c.observation_id && <> <TraceLink type="observation" id={c.observation_id} /></>}
        </span>
      ))}
    </div>
  );
}

function ReviewRow({ o, onDone }: { o: Observation; onDone: () => void }) {
  const [note, setNote] = useState("");
  const action = useAction();
  const acceptable = canAccept(o);

  async function decide(decision: "accept" | "reject") {
    const r = await action.run(() => post<Observation>(`/observations/${o.id}/review`, { decision, note: note.trim() || null }));
    if (r) onDone();
  }

  return (
    <tr>
      <td>{o.row_number ?? "—"}</td>
      <td>{o.commodity_code ?? "—"} {o.region && <span className="muted">/ {o.region}</span>}</td>
      <td>{fmtNum(o.value)} {o.currency ?? ""}{o.unit ? `/${o.unit}` : ""}</td>
      <td>{fmtDate(o.observed_at)}</td>
      <td>
        <ul className="issues">
          {o.issues.map((i, k) => (
            <li key={k} className={i.severity === "warning" ? "warn" : OVERRIDABLE.has(i.code) ? "override" : "bad"}>
              <code>{i.code}</code> {i.message}
            </li>
          ))}
        </ul>
        {o.cross_check && <CrossCheckDetail cc={o.cross_check} />}
        <details><summary className="muted small">raw row</summary><pre>{JSON.stringify(o.raw, null, 1)}</pre></details>
      </td>
      <td className="review">
        <input placeholder={acceptable ? "Note (required to accept)" : "Note (optional)"} value={note} onChange={(e) => setNote(e.target.value)} aria-label="review note" />
        <div className="row">
          <button className="small primary" disabled={action.busy || !acceptable || !note.trim()} onClick={() => decide("accept")}
            title={acceptable ? undefined : "Structural problems cannot be accepted: fix at source and re-ingest"}>Accept</button>
          <button className="small danger" disabled={action.busy} onClick={() => decide("reject")}>Reject</button>
          <TraceLink type="observation" id={o.id} />
        </div>
        {!acceptable && <small className="muted">Structural issue: reject and re-ingest.</small>}
        <ErrorBox error={action.error} />
      </td>
    </tr>
  );
}

export default function Quarantine() {
  const { data, error, loading, reload } = useLoad(() => get<Observation[]>("/quarantine"), []);
  return (
    <Page title={<>Quarantine review {data && <span className="badge warn">{data.length}</span>}</>}>
      <p className="muted">Rows that failed validation wait here. Unusual-but-complete rows (outlier, stale, duplicate, future date) can be accepted with a note; rows with structural problems can only be rejected. Every decision is audited.</p>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : data?.length === 0 ? <div className="empty"><p>Nothing waiting for review.</p></div> : (
        <table className="quarantine">
          <thead><tr><th>Row</th><th>Commodity / region</th><th>Value</th><th>Date</th><th>Issues</th><th>Decision</th></tr></thead>
          <tbody>{data?.map((o) => <ReviewRow key={o.id} o={o} onDone={reload} />)}</tbody>
        </table>
      )}
    </Page>
  );
}
