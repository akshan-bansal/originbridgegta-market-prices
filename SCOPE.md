# Intelligent Agentic Engineering Systems: Client-Mapped Procurement Pipeline

**Scope document, revision 3. Status: M1–M5 built. M6 added 2026-12-22, approved, not yet built.**
Date: 2026-12-22

Changes from revision 2:
- New milestone **M6** (§6, Phase 5): live data connectors, a second-source price cross-check, a Demand Intelligence agent, and a separate Trade & Logistics agent. These come from the reference architecture diagram review.
- Three new capabilities, **C19–C21** (§4.2).
- A **"Decided against"** list (§7) records ideas from the "agentic logic framework" documents that conflict with the human-approval model.

Changes from revision 1:
- The product is now centred on **client intake → mapping**, and the four phases are treated as capability modules that get switched on for each client.
- The mapping output format is specified, with a worked example.
- Open questions now come with **default assumptions**, so they no longer block the build.

---

## 1. Purpose

The system **takes in a client and maps our Intelligent Agentic Engineering Systems onto that client's demand.**

- **Input:** a client: who they are, what they need to buy or sell, where, how much, and under what constraints.
- **Output:** a **Client Deployment**: the specific data sources, agents, procurement tools and automated operations configured for that client. It comes with a plain-language mapping summary the client can read.

Phases 1–4 are the **capability library** the mapper draws from. Each client gets only the capabilities their demand justifies, at a maturity level that fits them.

```
                 ┌──────────────────────── CAPABILITY LIBRARY ────────────────────────┐
                 │ P1 Data foundation │ P2 Agents │ P3 Procurement │ P4 Operations    │
                 └─────────▲──────────┴─────▲─────┴───────▲────────┴────────▲─────────┘
                           │                │             │                 │
Client ──► Intake ──► Demand Profile ──► Capability Mapper ──► Client Deployment ──► Run & monitor
              ▲             │                   │                  │                     │
              │             └── human confirms ─┘                  └── human approves ───┘
              └───────────────── feedback: outcomes refine the profile ──────────────────┘
```

---

## 2. Client lifecycle (the main workflow)

| Stage | What happens | Human gate |
|---|---|---|
| **1. Intake** | Form + document upload (RFPs, spreadsheets, supplier lists, emails). An intake agent extracts fields and records where each one came from. | Account manager confirms every extracted field |
| **2. Demand profile** | A structured, versioned profile is created (§3). Gaps are flagged as questions back to the client. | Profile is marked "confirmed" |
| **3. Mapping** | The capability mapper scores the client's needs against the capability library and produces a Client Deployment (§4). | Account manager approves the deployment |
| **4. Provisioning** | The system creates the client's commodity entries, source subscriptions, agent configs, monitors, schedules and approval rules. | none (internal only) |
| **5. Operation** | Agents run, dossiers/RFQs/alerts are produced, and outbound actions are queued. | Every external message or transaction approved by a named person |
| **6. Review** | Results such as savings found, alert accuracy and supplier response are fed back. The profile and mapping are revised. | Quarterly review with the client |

---

## 3. Demand profile (intake schema)

| Group | Fields |
|---|---|
| Company | name, industry, role (buyer / seller / trader), HQ, operating regions, size |
| Demand lines (1..n) | commodity, spec/grade, HS code, annual volume, unit, order frequency, target price band, currency |
| Geography | preferred / excluded origins, destinations (ports, warehouses), provinces/regions of interest |
| Commercial | Incoterms, payment terms, contract type (spot / term), FX exposure |
| Compliance | required certifications, sanctions / ESG restrictions, regulated goods flags |
| Current state | existing suppliers, current landed cost, known pain points |
| Goals | e.g. cut cost, diversify supply, reduce risk, find buyers, monitor the market |
| Authority | approvers, spend thresholds, who may send external communications |

Each field records `value`, `source` (form / document + page / interview), `confidence`, `confirmed_by`.

---

## 4. Capability mapper

### 4.1 How it maps
1. **Signals.** Derive signals from the profile, e.g. `has_cross_border_lines`, `no_qualified_suppliers`, `price_sensitive`, `recurring_orders`, `regional_price_exposure`, `cert_requirements`.
2. **Rules.** Each rule in a visible, versioned rule table links signals to capabilities, with a reason string. Example: `cross_border → compliance_agent + landed_cost + fx_feed`, reason "imports from 2 origins subject to tariffs".
3. **LLM review.** A Claude reviewer reads the profile and the rule output and suggests any additions or removals, each with a justification. A human accepts or rejects each suggestion; nothing is applied automatically.
4. **Tiering.** Each enabled capability gets a tier: **Monitor** (data + alerts only), **Advise** (agents produce recommendations), or **Operate** (agents draft actions for approval).

### 4.2 Capability library (what can be switched on)
| ID | Capability | Phase | Enabled when |
|---|---|---|---|
| C1 | Commodity & source registry | P1 | always |
| C2 | Price/volume ingestion + validation | P1 | always |
| C3 | Provenance + audit | P1 | always |
| C4 | Market agent | P2 | any demand line |
| C5 | Supplier agent | P2 | sourcing goal or < 3 qualified suppliers |
| C6 | Quantitative agent | P2 | price-sensitive or term contracts |
| C7 | Compliance agent | P2 | cross-border, certs, or regulated goods |
| C8 | Independent review + confidence | P2 | always, alongside any agent |
| C9 | Supplier qualification dossiers | P3 | C5 enabled |
| C10 | RFQ generation & comparison | P3 | recurring or upcoming orders |
| C11 | Landed-cost scenarios | P3 | cross-border or multiple origins |
| C12 | Commodity & provincial price monitoring | P3 | regional exposure or price-sensitive |
| C13 | Buyer–supplier matching | P3 | seller/trader role, or diversification goal |
| C14 | Scheduled market surveillance | P4 | C12 enabled + Operate tier |
| C15 | Supplier follow-up workflows | P4 | C9/C10 enabled + Operate tier |
| C16 | Automated document collection | P4 | cert requirements |
| C17 | Conditional alerts & opportunities | P4 | C12 or C13 enabled |
| C18 | Approval inbox (external comms/transactions) | P4 | always, whenever any Operate-tier capability is on |
| C19 | Demand intelligence agent *(M6)* | P2 | seller/trader role, recurring orders, or regional exposure |
| C20 | Trade & logistics agent *(M6)* | P2 | cross-border or multiple origins; C11 landed cost then requires it |
| C21 | Second-source price cross-check *(M6)* | P1 | price-sensitive or regional monitoring, for each commodity/region that two or more sources cover |

From M6, C7 (Compliance) keeps sanctions, certifications and import eligibility. HS classification, freight and duties move to C20.

### 4.3 Client Deployment (mapper output)
```yaml
client: Acme Fertilisers
profile_version: 3
deployment_version: 1
capabilities:
  - id: C11  # landed-cost scenarios
    tier: advise
    reason: "Imports urea from 2 origins under CIF; duty + FX materially affect cost"
    config: { destinations: [Vancouver], currencies: [USD, CAD] }
  - id: C12  # price monitoring
    tier: monitor
    reason: "Buys in 3 provinces; wants alerts on >5% weekly moves"
    config: { regions: [ON, SK, AB], threshold_pct: 5, cadence: weekly }
  # ...
approval_rules: { external_comms: [ops_lead], spend_over_50k: [cfo] }
client_summary: >
  Plain-language explanation of what is switched on and why.
```

### 4.4 Worked example (to be used as the Phase 1 demo client)
*Sample, fictional:* a mid-size agricultural distributor buys urea and potash. They import from two origins, deliver to three provinces, rely on one main supplier, and want to cut cost.
→ Signals: cross_border, price_sensitive, single_supplier_risk, regional_exposure, recurring_orders
→ Deployment: C1–C3, C4–C8, C9–C12 (Advise), C14/C15/C17/C18 (Operate after a 30-day Advise trial). C13 and C16 are left off, with the reason shown.

---

## 5. Architecture

| Service | Responsibility | Tech |
|---|---|---|
| `frontend` | Intake, profile review, mapping/deployment view, dashboard, approval inbox | React + TypeScript |
| `api` | REST API, auth/roles, clients, profiles, deployments, approvals | Python, FastAPI |
| `data` | Ingestion adapters, validation, schemas, provenance, audit | Python workers + PostgreSQL |
| `orchestrator` | Mapper, model gateway, agent registry, task state machine, scheduler | Python (from Phase 2; mapper rules in Phase 1) |

**Core entities:** Client, DemandProfile (versioned), DemandLine, CapabilityRule, ClientDeployment (versioned), Commodity, Supplier, Source, Observation, ProvenanceRecord, AuditLog (can only be added to), AgentTask, ApprovalRequest.

**Ingestion:** `fetch → parse → normalise → validate (schema, range, staleness, duplicate, outlier, second-source from M6) → accept | quarantine → audit`. Quarantined rows wait in a review queue and are never dropped silently.

**Data sources (from M6):** live connectors run as scheduled ingestion adapters, so their rows go through the same validation, quarantine and provenance as uploaded files. Each source records its licence and terms in `Source.licence`.

**Agent runtime:** we host the agent loop ourselves on the Claude Messages API. The default model is Claude Opus 5.5 (`claude-opus-5-5`), behind a model gateway with a mock provider for tests. Hosting it ourselves lets the approval gate stop every external action, and agents can only reach our own data through tools we write.

---

## 6. Build phases (what we build, in order)

### Phase 1: Foundation + intake mapping *(first priority)*
- Separate frontend / API / data services
- Commodity, supplier, source, observation schemas + migrations
- Ingestion + validation pipeline (CSV/Excel upload, REST adapter, manual entry)
- Provenance + audit logging
- **Client intake form, demand profile, rule-based capability mapper, deployment view** (no LLM yet)
- Dashboard: clients, deployments, commodities, price charts, suppliers, quarantine queue, audit trail
- **Done when:** the sample client is entered, a deployment is produced with a reason for each capability, a price CSV loads with bad rows quarantined, and every number traces to its source.

### Phase 2: Multi-model orchestration
- Model gateway (routing, retries, timeouts, token/cost logging, per-client budget) + agent registry
- Market, supplier, quantitative, compliance agents
- Task state machine (`queued → running → needs_review → approved | rejected | failed`), retries with backoff, idempotency
- Independent review + confidence scoring; per-agent eval sets
- **Intake agent** (document extraction) + **LLM mapping reviewer**
- **Done when:** uploading the sample client's RFP pre-fills the profile; agents run from the UI and produce reviewed, scored, cited outputs.

### Phase 3: Procurement intelligence
- Supplier qualification dossiers; RFQ generation & normalised comparison; landed-cost scenarios with sensitivity analysis; commodity & provincial price monitoring; buyer–supplier matching with explanations
- **Done when:** the sample client gets a dossier, an RFQ comparison and a landed-cost table, each traceable to its inputs.

### Phase 4: Agentic operations
- Scheduled surveillance; supplier follow-ups; document collection; conditional alerts & opportunities
- **Approval inbox:** every outbound message, RFQ dispatch, PO or payment needs a named approver, and each approval is audited. Agents have no direct send or transact capability.
- **Outcome tracking (lifecycle stage 6):** record results per client deployment: savings found vs. baseline landed cost, alert precision (acted on / dismissed), supplier response rates, and accepted vs. rejected agent outputs. Report them per capability and per rule, so the rule table and mapper can be tuned from evidence. This is the long-term data moat, deliberately scheduled for M5.
- **Done when:** a scheduled run raises an alert, drafts a follow-up, and nothing leaves the system until it is approved; and the sample client's deployment shows an outcomes report per capability.

### Phase 5: Live data, cross-checks, demand and trade intelligence *(M6)*
- **Live source connectors**, built as ingestion adapters with recorded test fixtures (no live network calls in tests). Candidates, to be confirmed against each source's terms:
  - **Statistics Canada** (Web Data Service): provincial price indexes and farm-input statistics; Canadian International Merchandise Trade data by HS code.
  - **World Bank** commodity price data ("Pink Sheet"): monthly international prices, including urea and potassium chloride.
  - **Bank of Canada** (Valet API): daily FX rates into the existing `fx_rates` table, replacing manual FX entry.
- **Second-source price cross-check (C21):** each new price is compared with the nearest observation for the same commodity and region from a different source, after converting currency and unit. The comparison must be like for like: an international USD monthly benchmark is compared on the size of its move, not its level, against a provincial CAD weekly price.
  - Disagreement beyond a configurable band (per commodity and source pair) quarantines the row as `source_disagreement`. A reviewer can accept it with a note, like outliers.
  - A commodity/region with only one source is labelled **single-source** in the UI and API, not quarantined.
- **Demand Intelligence agent (C19):** provincial demand trends (Statistics Canada), wholesale signals, and SKU-level demand from client-uploaded sales data. It produces a demand outlook per commodity and province, with citations and a confidence score, which feeds RFQ timing (C10) and matching (C13).
- **Trade & Logistics agent (C20):** HS-code checks, duty rates from the Canadian customs tariff, and freight estimates from client-provided freight quotes or rate sheets (no live freight feed is assumed). Its outputs feed landed-cost scenarios (C11) with citations.
- **Mapper:** new rules for C19–C21 and a new ruleset version. Existing approved deployments are not changed automatically: re-mapping a confirmed profile produces a new deployment version for approval.
- **Not included:** an event bus. Scheduled runs and direct calls are enough at current scale. Revisit when there is more than one worker or a real-time feed.
- **Done when:**
  - World Bank urea and potash prices and Bank of Canada FX load through the connectors, with provenance back to the source request.
  - A deliberately wrong feed value is quarantined by the second-source check, and a single-source series is labelled as such.
  - The sample client's landed-cost scenario uses C20's duty and freight figures with citations.
  - A demand outlook exists for ON, SK and AB.
  - Re-mapping the sample client proposes a new deployment version that shows C19–C21 with reasons.
  - All tests pass using the mock model and recorded connector fixtures.

| Milestone | Contents |
|---|---|
| M1 | Phase 1 backend: schemas, ingestion, provenance, audit, intake + mapper API, tests |
| M2 | Phase 1 frontend: intake, deployment view, dashboard |
| M3 | Phase 2 |
| M4 | Phase 3 |
| M5 | Phase 4 |
| M6 | Phase 5: live connectors, second-source cross-check, Demand Intelligence and Trade & Logistics agents |

Each milestone ends with a demo of the sample client and a passing test suite.

---

## 7. Guardrails
- Human gates at profile confirmation, deployment approval, and every external action
- Provenance on every number and every extracted intake field
- Confidence scores always visible; low-confidence outputs go to review
- Per-client data isolation and role-based access; secrets kept out of the repo
- Per-client model budgets and cost logging

### Decided against
Reviewed 2026-12-22 from the "agentic logic framework" documents (ULF / ALM / ACO chapters). These conflict with the human-approval model or don't fit procurement:
- **An autonomy target** (e.g. "Autonomy Ratio > 0.85", meaning tasks completed with no human involved). External actions stay at 0% autonomy by design.
- **Autonomous execution**: smart contracts, token swaps, automated treasury management, or any path where an agent moves money or commits the client.
- **Millisecond latency targets** (sub-200 ms feedback, ≥10 Hz state sync). Procurement data is daily to monthly, and quotes take days.

Kept from those documents, because they match this design: agents propose and deterministic layers decide; the LLM never overrides hard rules; independent review of agent outputs; tracing every decision end to end; spending limits as circuit breakers; and (new in M6) checking data against a second source.

---

## 8. Default assumptions (override any of them)
| Question | Default if you don't say otherwise |
|---|---|
| Existing dashboard to preserve | None found in this folder → start from scratch; port it in later if you supply it |
| Target commodities / provinces | Sample client: urea & potash, Canadian provinces ON/SK/AB |
| Data feeds | CSV/Excel uploads + manual entry in Phase 1; from M6, Statistics Canada, World Bank and Bank of Canada connectors |
| Stack | Python/FastAPI, React/TypeScript, PostgreSQL, Docker Compose |
| Pilot client | Fictional sample client from §4.4 |
| Location | This folder (`Documents/New folder`), as a new git repo |
