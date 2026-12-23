import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post } from "../api";
import type { Deployment, GapsOut, MapChanges, Profile } from "../types";
import { Confidence, ErrorBox, Loading, Page, StatusBadge, fmtDateTime, useAction, useLoad } from "../ui";

/** Flatten profile data into "path: value" rows (paths match the server's field_provenance keys). */
export function flatten(value: unknown, prefix = ""): [string, string][] {
  if (Array.isArray(value)) {
    if (value.every((v) => v === null || typeof v !== "object")) return [[prefix, value.join(", ") || "—"]];
    return value.flatMap((v, i) => flatten(v, `${prefix}[${i}]`));
  }
  if (value && typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .filter(([k]) => !k.startsWith("_"))
      .flatMap(([k, v]) => flatten(v, prefix ? `${prefix}.${k}` : k));
  }
  return [[prefix, value === null || value === undefined || value === "" ? "—" : String(value)]];
}

export default function ProfileReview() {
  const { profileId = "" } = useParams();
  const nav = useNavigate();
  const prof = useLoad(() => get<Profile>(`/profiles/${profileId}`), [profileId]);
  const gaps = useLoad(() => get<GapsOut>(`/profiles/${profileId}/gaps`), [profileId]);
  const action = useAction();
  const p = prof.data;

  const reload = () => { prof.reload(); gaps.reload(); };

  async function confirmField(path: string) {
    if (await action.run(() => post<Profile>(`/profiles/${profileId}/fields/confirm`, { path }))) reload();
  }
  async function confirmAll() {
    if (await action.run(() => post<Profile>(`/profiles/${profileId}/fields/confirm-all`))) reload();
  }
  async function confirmProfile() {
    if (await action.run(() => post<Profile>(`/profiles/${profileId}/confirm`))) reload();
  }
  async function map() {
    const out = await action.run(() => post<{ deployment: Deployment; warnings: string[]; changes?: MapChanges | null }>(`/profiles/${profileId}/map`));
    if (out) nav(`/deployments/${out.deployment.id}`, { state: { warnings: out.warnings, changes: out.changes ?? null } });
  }

  if (prof.loading && !p) return <Loading />;
  if (!p) return <ErrorBox error={prof.error} />;
  const rows = flatten(p.data);
  const prov = p.field_provenance;
  const g = gaps.data;
  const unconfirmed = Object.values(prov).filter((v) => !v.confirmed_by).length;
  const extracted = Object.values(prov).some((v) => v.source.startsWith("document:"));

  return (
    <Page
      title={<>{p.data.company.name} · profile v{p.version} <StatusBadge status={p.status} /></>}
      actions={<>
        <Link className="button" to={`/clients/${p.client_id}`}>Client</Link>
        <Link className="button" to={`/clients/${p.client_id}/intake?from=${p.id}`}>Revise (new version)</Link>
        {p.status === "draft" && unconfirmed > 0 && (
          <button disabled={action.busy} onClick={confirmAll}
            title="Confirm that you have checked every extracted value shown below">Confirm {unconfirmed} extracted field(s)</button>
        )}
        {p.status === "draft" && (
          <button className="primary" disabled={action.busy || (g?.blocking ?? 0) > 0} onClick={confirmProfile}
            title={(g?.blocking ?? 0) > 0 ? "Answer the blocking questions first" : undefined}>Confirm profile</button>
        )}
        {p.status === "confirmed" && <button className="primary" disabled={action.busy} onClick={map}>Map to deployment</button>}
      </>}
    >
      <p className="muted">
        Created by {p.created_by} {fmtDateTime(p.created_at)}
        {p.confirmed_by && <> · confirmed by {p.confirmed_by} {fmtDateTime(p.confirmed_at)}</>}
      </p>
      <ErrorBox error={action.error} />

      <div className="card">
        <h2>Questions for the client {g && g.gaps.length > 0 && <span className="badge warn">{g.gaps.length}</span>}</h2>
        {!g ? <Loading /> : g.gaps.length === 0 ? <p className="muted">No open questions.</p> : (
          <ul className="gaps">
            {g.gaps.map((x) => (
              <li key={x.field + x.question} className={x.blocking ? "blocking" : ""}>
                <strong>{x.question}</strong>
                <small>{x.field}{x.blocking ? " · blocks confirmation" : ""}</small>
                {prov[x.field] && p.status === "draft" && (
                  <button className="small" onClick={() => confirmField(x.field)} disabled={action.busy}>Confirm value</button>
                )}
              </li>
            ))}
          </ul>
        )}
        {g && g.blocking > 0 && <p className="muted">Answer blocking questions by revising the profile (a new version), or confirm extracted values.</p>}
      </div>

      <div className="card">
        <h2>Profile fields</h2>
        <table className="fields">
          <thead><tr><th>Field</th><th>Value</th><th>Source</th><th>Confidence</th><th>Confirmed by</th></tr></thead>
          <tbody>
            {rows.map(([path, value]) => {
              const fp = prov[path];
              return (
                <tr key={path} className={fp && fp.confidence < 0.8 && !fp.confirmed_by ? "lowconf" : ""}>
                  <td><code>{path}</code></td>
                  <td>{value}</td>
                  <td>{fp?.source ?? "form"}</td>
                  <td><Confidence value={fp ? fp.confidence : 1} /></td>
                  <td>
                    {fp?.confirmed_by ?? (fp ? (p.status === "draft"
                      ? <button className="small" disabled={action.busy} onClick={() => confirmField(path)}>Confirm</button>
                      : "—") : (p.confirmed_by ?? "—"))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="muted">Fields entered on the form count as source "form", 100% confidence. Extracted fields show their document and score. <Link to={`/audit?entity_type=demand_profile&entity_id=${p.id}`}>Audit history</Link>
          {extracted && <> · <Link to={`/provenance/demand_profile/${p.id}`}>Extraction provenance</Link></>}</p>
      </div>
    </Page>
  );
}
