import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getActor, get, post } from "../api";
import type { OutboundAction } from "../types";
import { ErrorBox, Loading, Page, StatusBadge, fmtDateTime, fmtNum, useAction, useLoad } from "../ui";

const KIND_LABEL: Record<string, string> = { message: "Message", rfq_dispatch: "RFQ dispatch", purchase_order: "Purchase order", payment: "Payment" };

/** The current "acting as" name, kept in step with the header field. */
function useActor(): string {
  const [actor, set] = useState(getActor());
  useEffect(() => {
    const h = () => set(getActor());
    window.addEventListener("iaes-actor", h);
    return () => window.removeEventListener("iaes-actor", h);
  }, []);
  return actor;
}

export function ActionCard({ a, onDone }: { a: OutboundAction; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [open, setOpen] = useState(false);
  const action = useAction();
  const me = useActor().toLowerCase();
  const canDecide = a.allowed_approvers.some((x) => x.toLowerCase() === me) && me !== a.drafted_by.toLowerCase();
  async function decide(decision: "approve" | "reject" | "cancel") {
    if (await action.run(() => post(`/outbound/${a.id}/decision`, { decision, note: note.trim() || null }))) onDone();
  }
  return (
    <div className={`card outbound ${a.status}`}>
      <div className="row between">
        <div>
          <span className="badge info">{KIND_LABEL[a.kind] ?? a.kind}</span> <strong>{a.subject}</strong> <StatusBadge status={a.status} />
        </div>
        <span className="muted small">{a.capability_id} · {a.purpose.replace(/_/g, " ")}</span>
      </div>
      <div className="small muted">
        To: {a.recipients.length ? a.recipients.join(", ") : <span className="down">no contact on file</span>}
        {a.amount !== null && <> · <strong>{fmtNum(a.amount)} {a.currency}</strong></>}
        {" "}· drafted by {a.drafted_by} {fmtDateTime(a.created_at)}
        {" "}· approver{a.allowed_approvers.length > 1 ? "s" : ""}: {a.allowed_approvers.join(", ")} ({a.approver_group.replace("_", " ")})
      </div>
      <div className="small">Delivery: <code>{a.delivery_status}</code>{a.decided_by && <> · {a.status} by {a.decided_by} {fmtDateTime(a.decided_at)}{a.decision_note && ` — ${a.decision_note}`}</>}</div>
      <button className="linklike small" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "Hide" : "Show"} text</button>
      {open && <pre className="doc">{a.body}</pre>}
      {a.status === "pending_approval" && (
        <div className="row">
          <input className="grow" placeholder="Note (needed to reject)" value={note} onChange={(e) => setNote(e.target.value)} aria-label={`note for ${a.subject}`} />
          <button className="primary" disabled={action.busy || !canDecide} title={canDecide ? "" : `Only ${a.allowed_approvers.join(", ")} can approve (and not the drafter)`} onClick={() => decide("approve")}>Approve</button>
          <button className="danger" disabled={action.busy || !canDecide || !note.trim()} onClick={() => decide("reject")}>Reject</button>
          {me === a.drafted_by.toLowerCase() && <button disabled={action.busy} onClick={() => decide("cancel")}>Cancel</button>}
        </div>
      )}
      <ErrorBox error={action.error} />
    </div>
  );
}

export default function Inbox() {
  const [status, setStatus] = useState("pending_approval");
  const items = useLoad(() => get<OutboundAction[]>("/inbox", { status }), [status]);
  return (
    <Page title="Approval inbox" actions={
      <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="inbox status">
        {["pending_approval", "approved", "rejected", "cancelled", ""].map((s) => <option key={s} value={s}>{s ? s.replace("_", " ") : "all"}</option>)}
      </select>}>
      <p className="muted">Every message, RFQ dispatch, purchase order or payment the system drafts waits here for a named approver from the client's approval rules. Agents cannot send or transact. <strong>This build has no delivery channel: an approved item is recorded and held, never sent.</strong></p>
      <ErrorBox error={items.error} />
      {items.loading && !items.data ? <Loading /> : items.data && (items.data.length === 0 ? <p className="muted">Nothing here.</p> :
        items.data.map((a) => <div key={a.id}><Link className="small muted" to={`/clients/${a.client_id}/procurement`}>client {a.client_id.slice(0, 8)}</Link><ActionCard a={a} onDone={items.reload} /></div>))}
    </Page>
  );
}
