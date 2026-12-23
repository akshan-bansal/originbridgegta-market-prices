import { Link, useParams } from "react-router-dom";
import { get } from "../api";
import { CAPABILITY_COUNT } from "../types";
import type { Client, ClientDetail } from "../types";
import { ErrorBox, Loading, Page, StatusBadge, fmtDateTime, useLoad } from "../ui";

export function ClientList() {
  const { data, error, loading } = useLoad(() => get<Client[]>("/clients"), []);
  return (
    <Page title="Clients" actions={<Link className="button primary" to="/intake">New client intake</Link>}>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : data && data.length === 0 ? (
        <div className="empty">
          <p>No clients yet.</p>
          <Link className="button primary" to="/intake">Start an intake</Link>
        </div>
      ) : (
        <table>
          <thead><tr><th>Name</th><th>Role</th><th>Industry</th><th>HQ</th><th>Created</th></tr></thead>
          <tbody>
            {data?.map((c) => (
              <tr key={c.id}>
                <td><Link to={`/clients/${c.id}`}>{c.name}</Link></td>
                <td>{c.role}</td><td>{c.industry ?? "—"}</td><td>{c.hq_country ?? "—"}</td><td>{fmtDateTime(c.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Page>
  );
}

export function ClientView() {
  const { clientId = "" } = useParams();
  const { data, error, loading } = useLoad(() => get<ClientDetail>(`/clients/${clientId}`), [clientId]);
  if (loading && !data) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const latest = data.profiles[data.profiles.length - 1];
  return (
    <Page
      title={data.name}
      actions={<>
        <Link className="button" to={`/clients/${data.id}/procurement`}>Procurement</Link>
        <Link className="button" to={`/clients/${data.id}/agents`}>Agents</Link>
        {latest && <Link className="button" to={`/clients/${data.id}/intake?from=${latest.id}`}>New profile version</Link>}
      </>}
    >
      <p className="muted">{data.role} · {data.industry ?? "industry not set"} · HQ {data.hq_country ?? "—"}</p>
      <div className="grid2">
        <div className="card">
          <h2>Demand profiles</h2>
          <table>
            <thead><tr><th>Version</th><th>Status</th><th>Created by</th><th>Confirmed by</th></tr></thead>
            <tbody>
              {[...data.profiles].reverse().map((p) => (
                <tr key={p.id}>
                  <td><Link to={`/profiles/${p.id}`}>v{p.version}</Link></td>
                  <td><StatusBadge status={p.status} /></td><td>{p.created_by}</td><td>{p.confirmed_by ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h2>Deployments</h2>
          {data.deployments.length === 0 ? <p className="muted">None yet. Confirm a profile, then map it.</p> : (
            <table>
              <thead><tr><th>Version</th><th>Status</th><th>Capabilities</th><th>Decided by</th></tr></thead>
              <tbody>
                {[...data.deployments].reverse().map((d) => (
                  <tr key={d.id}>
                    <td><Link to={`/deployments/${d.id}`}>v{d.version}</Link></td>
                    <td><StatusBadge status={d.status} /></td><td>{d.capabilities.length} of {CAPABILITY_COUNT}</td><td>{d.decided_by ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </Page>
  );
}
