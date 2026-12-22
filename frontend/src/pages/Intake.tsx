import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { get, post, postForm } from "../api";
import { emptyForm, emptyLine, formErrors, fromProfile, localGaps, toProfile, type LineForm, type ProfileForm } from "../profileForm";
import sample from "../../../samples/sample_client_profile.json";
import { FREQUENCIES, GOALS, type AgentTaskDetail, type Client, type DemandProfileData, type Profile } from "../types";
import { ErrorBox, Page, useAction } from "../ui";

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}

/** Upload an RFP / spreadsheet export / email: the intake agent pre-fills a draft profile for confirmation. */
function DocumentIntake({ clientId }: { clientId?: string }) {
  const [file, setFile] = useState<File | null>(null);
  const action = useAction();
  const nav = useNavigate();
  async function upload(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (clientId) form.append("client_id", clientId);
    const task = await action.run(() => postForm<AgentTaskDetail>("/intake/document", form));
    if (!task) return;
    if (task.output?.profile_id) nav(`/profiles/${task.output.profile_id}`);
    else nav(`/tasks/${task.id}`);
  }
  return (
    <form className="card stack" onSubmit={upload}>
      <h2>Start from a document</h2>
      <p className="muted small">The intake agent reads the document and pre-fills a draft profile. Every extracted field shows its page and confidence, and must be confirmed by you before the profile can be confirmed. Text (.md, .txt, .eml) and PDF; PDFs need the live model.</p>
      <div className="row">
        <input type="file" accept=".md,.txt,.eml,.csv,.pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} aria-label="client document" />
        <button className="primary" disabled={!file || action.busy}>{action.busy ? "Extracting…" : "Extract profile"}</button>
      </div>
      <ErrorBox error={action.error} />
    </form>
  );
}

/** Intake form. Without a client id it creates a client; with one it adds a new profile version. */
export default function Intake() {
  const { clientId } = useParams();
  const [params] = useSearchParams();
  const fromProfileId = params.get("from");
  const nav = useNavigate();
  const [f, setF] = useState<ProfileForm>(emptyForm);
  const [errors, setErrors] = useState<string[]>([]);
  const action = useAction();

  useEffect(() => {
    if (fromProfileId) {
      get<Profile>(`/profiles/${fromProfileId}`).then((p) => setF(fromProfile(p.data))).catch(() => undefined);
    }
  }, [fromProfileId]);

  const set = <K extends keyof ProfileForm>(k: K, v: ProfileForm[K]) => setF((s) => ({ ...s, [k]: v }));
  const setLine = (i: number, k: keyof LineForm, v: string) =>
    setF((s) => ({ ...s, lines: s.lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)) }));
  const gaps = useMemo(() => localGaps(f), [f]);

  const text = (k: keyof ProfileForm, label: string, hint?: string) => (
    <Field label={label} hint={hint}>
      <input value={f[k] as string} onChange={(e) => set(k, e.target.value as never)} />
    </Field>
  );

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const errs = formErrors(f);
    setErrors(errs);
    if (errs.length) return;
    const data = toProfile(f);
    const profile = await action.run(async () => {
      let cid = clientId;
      if (!cid) {
        const c = await post<Client>("/clients", {
          name: data.company.name, industry: data.company.industry, role: data.company.role,
          hq_country: data.company.hq_country || null,
        });
        cid = c.id;
      }
      return post<Profile>(`/clients/${cid}/profiles`, { data });
    });
    if (profile) nav(`/profiles/${profile.id}`);
  }

  return (
    <Page
      title={clientId ? "New profile version" : "Client intake"}
      actions={<button type="button" onClick={() => setF(fromProfile((sample as { data: DemandProfileData }).data))}>Load sample client</button>}
    >
      {!fromProfileId && <DocumentIntake clientId={clientId} />}
      <div className="intake">
        <form onSubmit={submit} className="stack">
          <fieldset>
            <legend>Company</legend>
            <div className="grid3">
              {text("name", "Name")}
              {text("industry", "Industry")}
              <Field label="Role">
                <select value={f.role} onChange={(e) => set("role", e.target.value as ProfileForm["role"])}>
                  <option value="buyer">buyer</option><option value="seller">seller</option><option value="trader">trader</option>
                </select>
              </Field>
              {text("hq_country", "HQ country", "ISO 2-letter code, e.g. CA")}
              {text("operating_regions", "Operating regions", "comma-separated")}
              {text("size", "Size")}
            </div>
          </fieldset>

          <fieldset>
            <legend>Demand lines</legend>
            {f.lines.map((l, i) => (
              <div className="line" key={i}>
                <div className="grid4">
                  <Field label="Commodity code"><input value={l.commodity_code} onChange={(e) => setLine(i, "commodity_code", e.target.value)} /></Field>
                  <Field label="Name"><input value={l.commodity_name} onChange={(e) => setLine(i, "commodity_name", e.target.value)} /></Field>
                  <Field label="Spec / grade"><input value={l.spec} onChange={(e) => setLine(i, "spec", e.target.value)} /></Field>
                  <Field label="HS code"><input value={l.hs_code} onChange={(e) => setLine(i, "hs_code", e.target.value)} /></Field>
                  <Field label="Annual volume"><input inputMode="decimal" value={l.annual_volume} onChange={(e) => setLine(i, "annual_volume", e.target.value)} /></Field>
                  <Field label="Unit"><input value={l.unit} onChange={(e) => setLine(i, "unit", e.target.value)} /></Field>
                  <Field label="Order frequency">
                    <select value={l.order_frequency} onChange={(e) => setLine(i, "order_frequency", e.target.value)}>
                      <option value="">—</option>
                      {FREQUENCIES.map((x) => <option key={x}>{x}</option>)}
                    </select>
                  </Field>
                  <Field label="Target price (min – max, currency)">
                    <div className="row">
                      <input aria-label="target min" inputMode="decimal" value={l.target_min} onChange={(e) => setLine(i, "target_min", e.target.value)} />
                      <input aria-label="target max" inputMode="decimal" value={l.target_max} onChange={(e) => setLine(i, "target_max", e.target.value)} />
                      <input aria-label="target currency" className="w4" value={l.target_currency} onChange={(e) => setLine(i, "target_currency", e.target.value)} />
                    </div>
                  </Field>
                </div>
                {f.lines.length > 1 && (
                  <button type="button" className="link" onClick={() => setF((s) => ({ ...s, lines: s.lines.filter((_, j) => j !== i) }))}>Remove line</button>
                )}
              </div>
            ))}
            <button type="button" onClick={() => setF((s) => ({ ...s, lines: [...s.lines, emptyLine()] }))}>Add demand line</button>
          </fieldset>

          <fieldset>
            <legend>Geography</legend>
            <div className="grid3">
              {text("origins", "Preferred origins", "ISO codes, comma-separated")}
              {text("excluded_origins", "Excluded origins")}
              {text("destinations", "Destinations", "ports, warehouses")}
              {text("destination_country", "Destination country")}
              {text("provinces", "Provinces / regions of interest", "e.g. ON, SK, AB")}
            </div>
          </fieldset>

          <fieldset>
            <legend>Commercial & compliance</legend>
            <div className="grid3">
              {text("incoterms", "Incoterms")}
              {text("payment_terms", "Payment terms")}
              <Field label="Contract type">
                <select value={f.contract_type} onChange={(e) => set("contract_type", e.target.value)}>
                  <option value="">—</option><option>spot</option><option>term</option><option>mixed</option>
                </select>
              </Field>
              {text("currencies", "Currencies (FX exposure)")}
              {text("certifications", "Required certifications")}
              {text("sanctions_restrictions", "Sanctions restrictions")}
              {text("esg_requirements", "ESG requirements")}
              <label className="check"><input type="checkbox" checked={f.regulated_goods} onChange={(e) => set("regulated_goods", e.target.checked)} /> Regulated goods</label>
            </div>
          </fieldset>

          <fieldset>
            <legend>Current state & goals</legend>
            <div className="grid2">
              {text("existing_suppliers", "Existing suppliers")}
              {text("pain_points", "Pain points")}
            </div>
            <div className="row wrap">
              {GOALS.map((g) => (
                <label key={g} className="check">
                  <input type="checkbox" checked={f.goals.includes(g)}
                    onChange={(e) => set("goals", e.target.checked ? [...f.goals, g] : f.goals.filter((x) => x !== g))} />
                  {g.replace(/_/g, " ")}
                </label>
              ))}
            </div>
          </fieldset>

          <fieldset>
            <legend>Authority & preferences</legend>
            <div className="grid3">
              {text("external_comms_approvers", "External comms approvers", "named people, comma-separated")}
              {text("transaction_approvers", "Transaction approvers")}
              <Field label="Spend threshold (over, currency, approvers)">
                <div className="row">
                  <input aria-label="spend over" inputMode="decimal" value={f.spend_over} onChange={(e) => set("spend_over", e.target.value)} />
                  <input aria-label="spend currency" className="w4" value={f.spend_currency} onChange={(e) => set("spend_currency", e.target.value)} />
                  <input aria-label="spend approvers" value={f.spend_approvers} onChange={(e) => set("spend_approvers", e.target.value)} />
                </div>
              </Field>
              <Field label="Maximum tier" hint="operate = agents draft external actions for approval">
                <select value={f.max_tier} onChange={(e) => set("max_tier", e.target.value as ProfileForm["max_tier"])}>
                  <option>monitor</option><option>advise</option><option>operate</option>
                </select>
              </Field>
              {text("alert_threshold_pct", "Alert threshold (%)")}
            </div>
          </fieldset>

          {errors.length > 0 && <div className="error" role="alert"><ul>{errors.map((e) => <li key={e}>{e}</li>)}</ul></div>}
          <ErrorBox error={action.error} />
          <div className="row">
            <button className="primary" disabled={action.busy}>{action.busy ? "Saving…" : "Save draft profile"}</button>
            <span className="muted">The profile is saved as a draft. An account manager confirms it on the next screen.</span>
          </div>
        </form>

        <aside className="gaps-panel">
          <h3>Questions for the client</h3>
          {gaps.length === 0 ? <p className="muted">No open questions.</p> : (
            <ul className="gaps">
              {gaps.map((g) => (
                <li key={g.field} className={g.blocking ? "blocking" : ""}>
                  <strong>{g.question}</strong>
                  <small>{g.field}{g.blocking ? " · blocks confirmation" : ""}</small>
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>
    </Page>
  );
}
