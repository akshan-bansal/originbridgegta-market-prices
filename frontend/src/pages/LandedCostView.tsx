import { Fragment, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { get } from "../api";
import type { CostRow, Scenario, SensitivityRow } from "../types";
import { ErrorBox, Loading, Page, TraceLink, fmtDateTime, fmtNum, useLoad } from "../ui";

const COMPONENTS: [string, string][] = [
  ["goods", "Goods"], ["freight", "Freight"], ["insurance", "Insurance"], ["duty", "Duty"], ["port_fees", "Port"],
  ["inland", "Inland"], ["broker", "Broker"], ["payment_terms_credit", "Terms credit"],
];

/** Tornado chart: each driver's low and high landed total around the base. */
export function Tornado({ rows, base, currency }: { rows: SensitivityRow[]; base: number; currency: string }) {
  const max = Math.max(1, ...rows.map((r) => Math.max(Math.abs(r.low_delta), Math.abs(r.high_delta))));
  const pct = (v: number) => `${(Math.abs(v) / max) * 50}%`;
  return (
    <div className="tornado" role="img" aria-label={`Sensitivity around ${base.toFixed(2)} ${currency}/t`}>
      {rows.map((r) => (
        <div className="tornado-row" key={r.driver}>
          <span className="tornado-label">{r.label}</span>
          <span className="tornado-track">
            <span className="bar low" style={{ width: pct(Math.min(r.low_delta, r.high_delta)), right: "50%" }} />
            <span className="bar high" style={{ width: pct(Math.max(r.low_delta, r.high_delta)), left: "50%" }} />
          </span>
          <span className="tornado-values small">{r.low.toFixed(2)} – {r.high.toFixed(2)} <span className="muted">(swing {r.swing.toFixed(2)})</span></span>
        </div>
      ))}
    </div>
  );
}

function RowDetail({ row, currency }: { row: CostRow; currency: string }) {
  return (
    <div className="rowdetail">
      <p>{row.explanation}</p>
      <div className="grid2">
        <div>
          <h4>Sensitivity</h4>
          <Tornado rows={row.sensitivity} base={row.total} currency={currency} />
          {row.break_even_price !== null && <p className="small">Break-even supplier price for the target: <strong>{fmtNum(row.break_even_price)} {row.quoted.currency}/t</strong></p>}
        </div>
        <div className="small">
          <h4>Inputs</h4>
          <ul className="kv">
            <li>Quoted: {fmtNum(row.quoted.price)} {row.quoted.currency}/{row.quoted.unit} {row.incoterm}</li>
            <li>Route: {row.lane ?? "no lane on file"}{row.transit_days && `, ${row.transit_days} days`}</li>
            <li>FX {String(row.inputs.currency)}→{currency}: {String(row.inputs.fx)}</li>
            <li>Freight {String(row.inputs.freight_per_t)}/t · insurance {String(row.inputs.insurance_pct)}% · duty {String(row.inputs.duty_pct)}%</li>
            <li>Value for duty: {fmtNum(row.value_for_duty)} {currency}/t · payment {String(row.inputs.payment_days)} days</li>
          </ul>
          {[...row.notes, ...row.warnings].map((n) => <div key={n} className="muted">{n}</div>)}
          {row.quote_id && <TraceLink type="rfq_quote" id={row.quote_id}>trace the quote</TraceLink>}
        </div>
      </div>
    </div>
  );
}

export default function LandedCostView() {
  const { scenarioId = "" } = useParams();
  const { data: s, error, loading } = useLoad(() => get<Scenario>(`/landed-cost/${scenarioId}`), [scenarioId]);
  const [open, setOpen] = useState<number | null>(0);
  if (loading && !s) return <Loading />;
  if (!s) return <ErrorBox error={error} />;
  const sum = s.summary;
  return (
    <Page title={s.name} actions={<>
      {s.rfq_id && <Link className="button" to={`/rfqs/${s.rfq_id}`}>RFQ</Link>}
      <Link className="button" to={`/clients/${s.client_id}/procurement`}>Procurement</Link>
      <Link className="button" to={`/provenance/landed_cost_scenario/${s.id}`}>Provenance</Link>
    </>}>
      <p className="muted">{s.commodity_code} delivered to {s.destination}, {s.currency} per tonne · built by {s.created_by} {fmtDateTime(s.created_at)} · lanes {String(s.assumptions.lanes)}, tariffs {String(s.assumptions.tariffs)} (illustrative reference data)</p>
      <div className="stats">
        <div><strong>{sum.best ?? "—"}</strong><span>best option</span></div>
        <div><strong>{fmtNum(sum.best_total)}</strong><span>best landed {s.currency}/t</span></div>
        <div><strong>{fmtNum(sum.target)}</strong><span>client target</span></div>
        <div><strong>{sum.benchmark !== null ? fmtNum(sum.benchmark) : "—"}</strong><span>{sum.benchmark_observation_id ? <Link to={`/provenance/observation/${sum.benchmark_observation_id}`}>{sum.benchmark_label}</Link> : "no market benchmark"}</span></div>
        <div><strong>{fmtNum(sum.spread)}</strong><span>spread across {sum.eligible} ranked</span></div>
        {sum.annual_saving_vs_target != null && <div><strong>{fmtNum(sum.annual_saving_vs_target, 0)}</strong><span>{s.currency}/yr vs target at best price</span></div>}
      </div>
      <div className="card scroll-x">
        <table className="landed">
          <thead><tr><th>#</th><th>Option</th><th>Terms</th>{COMPONENTS.map(([, l]) => <th key={l} className="num">{l}</th>)}<th className="num">Landed</th><th className="num">vs target</th><th className="num">vs market</th><th>Flags</th></tr></thead>
          <tbody>
            {s.rows.map((r, i) => (
              <Fragment key={i}>
                <tr className={`${r.eligible ? "" : "ineligible"} ${open === i ? "open" : ""}`} onClick={() => setOpen(open === i ? null : i)}>
                  <td>{r.rank ?? "—"}</td>
                  <td><button className="linklike" aria-expanded={open === i}>{r.label}</button><div className="small muted">{r.origin}</div></td>
                  <td>{r.incoterm}</td>
                  {COMPONENTS.map(([k]) => <td key={k} className="num">{r.components[k] ? fmtNum(r.components[k]) : "—"}</td>)}
                  <td className="num"><strong>{fmtNum(r.total)}</strong></td>
                  <td className={`num ${r.vs_target !== null && r.vs_target > 0 ? "down" : "up"}`}>{r.vs_target === null ? "—" : `${r.vs_target > 0 ? "+" : ""}${fmtNum(r.vs_target)}`}</td>
                  <td className="num">{r.vs_benchmark_pct === null ? "—" : `${r.vs_benchmark_pct > 0 ? "+" : ""}${r.vs_benchmark_pct.toFixed(1)}%`}</td>
                  <td className="small">{r.flags.map((f) => <div key={f} className="flag">{f}</div>)}</td>
                </tr>
                {open === i && <tr className="detail"><td colSpan={COMPONENTS.length + 7}><RowDetail row={r} currency={s.currency} /></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Duty is charged on the goods value (FOB basis). The payment-terms credit is the cost of capital ({String(s.assumptions.cost_of_capital_pct)}%) over the payment period. Click a row for its sensitivity and inputs.</p>
    </Page>
  );
}
