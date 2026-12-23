# IAES: Intelligent Agentic Engineering Systems

A client-mapped procurement intelligence pipeline. Each client goes through intake and becomes a confirmed **demand profile**. A rule-based **capability mapper** then produces a **Client Deployment**: the specific data, agents, procurement tools and operations switched on for that client, each with a reason. See [SCOPE.md](SCOPE.md).

## Status

| Milestone | Contents | Status |
|---|---|---|
| **M1** | Phase 1 backend: schemas, ingestion + validation, provenance, audit, intake + mapper API | **Done** |
| **M2** | Phase 1 frontend: intake, deployment view, dashboard | **Done** |
| **M3** | Phase 2: model gateway, agent registry, agents, task state, review + confidence | **Done** |
| **M4** | Phase 3: dossiers, RFQs, landed cost, monitoring, matching | **Done** |
| **M5** | Phase 4: surveillance, follow-ups, documents, alerts, approval inbox, outcomes | **Done** |
| **M6** | Phase 5: live connectors (Statistics Canada, World Bank, Bank of Canada), second-source price check (C21), Demand Intelligence (C19) and Trade & Logistics (C20) agents | **Done** (see "Market and trade intelligence" for what is not covered) |

No existing dashboard was found in this folder, so the project started from scratch.

## Layout

```
backend/
  src/iaes/
    data/            data service: models, audit, provenance, ingestion pipeline, worker CLI
      ingestion/     adapters (CSV, Excel, REST, records/manual) -> normalise -> validate -> pipeline
    mapping/         demand profile schema, signals, capability library, rule table, mapper, lifecycle
    orchestrator/    model gateway (Claude + mock), agent registry, agents, task runner, intake agent,
                     LLM mapping reviewer, eval sets, worker CLI
    procurement/     dossiers, RFQs + quote comparison, landed-cost engine, price monitoring, matching,
                     illustrative reference data (freight lanes, FX, buyer directory)
    operations/      approval inbox, follow-ups, document collection, conditional alerts, scheduled
                     surveillance, outcome tracking, worker CLI (iaes-ops)
    api/             API service (FastAPI) and routers
  migrations/        Alembic (includes PostgreSQL append-only trigger on audit_log)
  tests/
frontend/            React + TypeScript + Vite (port 5173): intake, profile review, deployment, dashboard,
                     upload, quarantine review, provenance viewer, audit log, agents, tasks, usage,
                     procurement, approval inbox, outcomes
samples/             fictional sample client profile, price CSV with deliberate bad rows, RFP, suppliers, quotes
docker-compose.yml   PostgreSQL + API + on-demand data worker
```

## Run locally (SQLite, no Docker)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\iaes-data seed
.venv\Scripts\iaes-data ingest ..\samples\prices_sample.csv --source "Sample price file"
.venv\Scripts\uvicorn iaes.api.main:app --reload
```

Then open http://localhost:8000/docs. Requests that change data need an `X-Actor` header; it is recorded in the audit log. Authentication is not part of M1.

## Frontend

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173, talks to VITE_API_URL (default http://localhost:8000)
npm test           # vitest
npm run build      # type-check + production build
```

To point it at another API, put `VITE_API_URL=http://localhost:8001` in `frontend/.env.local`.

| Screen | What it does |
|---|---|
| Intake (`/intake`) | Demand-profile form; open questions (gaps) show beside it as you type; "Load sample client" fills the §4.4 sample |
| Profile review (`/profiles/:id`) | Every field with its source, confidence and who confirmed it; server-side gaps as questions; confirm fields and the profile; map to a deployment |
| Deployment (`/deployments/:id`) | Enabled capabilities by phase with tier, reason, triggering evidence, config and built/planned status; excluded capabilities with reasons; signals; approve or reject (note required) |
| Dashboard (`/`) | Counts, price chart per commodity with one line per region (click a point to trace it), latest move per region, suppliers, recent ingestion runs |
| Upload (`/upload`) | CSV/XLSX upload to a chosen source, run result with accepted/quarantined counts |
| Quarantine (`/quarantine`) | Accept overridable issues with a required note, or reject |
| Provenance (`/provenance/:type/:id`) | The full derivation tree for any entity |
| Audit (`/audit`) | Filterable log with before/after, and hash-chain verification |
| Agents (`/clients/:id/agents`) | Run the agents the deployment enables; task list for the client |
| Task (`/tasks/:id`) | Output with each finding's evidence linked to its provenance, reviewer checks, confidence breakdown, model calls with tokens and cost; approve, reject (note required) or retry |
| Document intake (on `/intake`) | Upload an RFP or email; the intake agent pre-fills a draft profile to confirm field by field |
| LLM review (on the deployment) | Ask the reviewer for suggestions, then accept or reject each one |
| Usage (`/usage`) | Spend this month per client against its budget; set budgets |
| Procurement (`/clients/:id/procurement`) | Surveillance, alerts, pending approvals, price-monitoring events (acknowledge or dismiss), RFQs, landed-cost tables, dossiers and matching, for the capabilities the deployment enables |
| RFQ (`/rfqs/:id`) | Draft document (never sent), invited suppliers, quotes with their source, record a quote, compare |
| Landed cost (`/landed-cost/:id`) | Ranked table with the cost breakdown per option, flags, vs target and vs market; per-row explanation, sensitivity tornado and break-even price |
| Dossier (`/dossiers/:id`) | Recommendation, risk, compliance and tariffs, certifications, document checklist, quotes, benchmarks, logistics, approved agent findings |
| Approval inbox (`/inbox`) | Every drafted message, RFQ dispatch and PO with recipients, amount and the named approvers; approve, reject (note required) or cancel. Nothing is ever sent |
| Operations (on procurement) | Surveillance runs with their steps and "Run now", alerts and opportunities (act or dismiss), this client's pending approvals and "Draft follow-ups" |
| Documents (on the dossier) | Checklist per supplier: draft a request, record a returned file with automatic checks, verify or reject |
| Outcomes (on an approved deployment) | Savings vs baseline, alert precision, response rates, agent acceptance; a row per capability and per rule; record a snapshot |

There is no login yet: the "Acting as" field in the top bar is sent as `X-Actor` on every change and recorded in the audit log. Writes are refused until it is filled in.

## Agents (Phase 2)

Agents run on our own loop over the Claude Messages API (`iaes.orchestrator`). Nothing an agent produces is used until a person approves it.

- **Model gateway** (`gateway.py`): one place for every model call. Routes each task class (analysis, review, extraction, mapping_review, drafting) to a model, effort, token cap, timeout and retry count (default `claude-opus-5-5`; override with `IAES_MODEL_ROUTES`). It logs tokens, cost, latency, model and prompt hash for each call (`GET /model-calls`) and enforces a monthly budget per client (`GET /usage`, `PUT /clients/{id}/budget`). Requests use structured outputs, strict tools, prompt caching and server-side refusal fallbacks. A refusal is recorded and fails the task; it is never retried as if it were an error.
- **Mock provider** (default, `IAES_MODEL_PROVIDER=mock`): deterministic and free. All tests and evals use it. Costs shown in mock mode are what the same tokens would cost on the routed model.
- **Agents** (`agents.py`): market (C4), supplier (C5), quantitative (C6) and compliance (C7). They read our data only through read-only tools, and every finding must cite the observations, suppliers or reference rows it rests on. An agent only runs if the client's approved deployment enables its capability.
- **Tasks** (`runner.py`): `queued → running → needs_review → approved | rejected | failed`. Idempotency keys (`Idempotency-Key` header or body), retries with exponential backoff for transient errors (`IAES_TASK_BACKOFF_BASE`), and a worker for due retries. Every transition is audited.
- **Review and confidence:** an independent reviewer (C8) checks each finding against the facts the agent saw. Confidence = 0.45 × reviewer score + 0.30 × share of claims with valid citations + 0.25 × source quality and freshness. A failed review caps it at 0.3, and below 0.6 the task is flagged low-confidence. The breakdown is shown on every task.
- **Provenance:** each output records the model, prompt hash, model calls and reviewer in its provenance tree, alongside the cited inputs.
- **Intake agent:** `POST /intake/document` (text or PDF; PDF needs the live model) pre-fills a draft profile. Every field records its page and confidence and needs a person's confirmation (`POST /profiles/{id}/fields/confirm-all` after review). Without a `client_id` it creates a new client, even if one with the same name exists; pass `client_id` to add a profile version to an existing client.
- **LLM mapping reviewer:** `POST /deployments/{id}/llm-review` suggests additions, removals and tier changes to a proposed deployment. It never applies them: a person accepts or rejects each one (`POST /mapping-suggestions/{id}/decision`). Core capabilities (C1–C3, C8, C18) cannot be removed.
- **Evals:** each agent has a fixed eval set in `orchestrator/evals/`.

```powershell
.venv\Scripts\iaes-orchestrator agents
.venv\Scripts\iaes-orchestrator eval                 # mock provider, free
.venv\Scripts\iaes-orchestrator process --loop       # run due retries
```

**Live model calls cost money.** To use Claude instead of the mock, sign in and switch the provider:

```powershell
ant auth login   # or set ANTHROPIC_API_KEY
$env:IAES_MODEL_PROVIDER = "anthropic"
.venv\Scripts\iaes-orchestrator eval --live --yes   # --live refuses to run without --yes
```

## Procurement intelligence (Phase 3)

Deterministic tools in `iaes.procurement`. Each one only runs when the client's approved deployment enables its capability. Each stores the inputs it used and writes a provenance record, so any figure traces back to the quotes, price observations, FX rates and reference rows behind it.

- **Supplier dossiers (C9)** `POST /clients/{id}/dossiers`: certifications against the client's requirements, sanctions and tariffs for the origin, a risk rating with reasons, quote history, market benchmarks, freight lanes to the client's sites, approved agent findings that cite the supplier, a document checklist and a recommendation (`ready`, `needs_documents`, `do_not_source`). Versioned.
- **RFQs (C10)** `POST /clients/{id}/rfqs`: drafted from the demand profile (quantity defaults to one order: annual volume ÷ order frequency). Invites eligible suppliers only; sanctioned or excluded origins are refused. **Drafting sends nothing.** Dispatch goes through the approval inbox (Phase 4). People record the quotes they receive, with their source (`POST /rfqs/{id}/quotes`).
- **Quote comparison and landed cost (C11)** `POST /rfqs/{id}/comparison` or `POST /clients/{id}/landed-cost` for what-ifs. Normalises every option to a delivered cost per tonne in the client's currency: goods, freight, insurance, duty (on the FOB value), port, inland, broker, and the credit value of payment terms. What is included depends on the Incoterm (2020). Rows are ranked, flagged (expired, partial quantity, unrequested Incoterm, missing certifications, lead time; sanctioned origins are not ranked) and compared with the client's target and the local market price. Each row carries a one-at-a-time sensitivity (price ±10%, FX ±5%, freight ±20%, insurance ±50%, tariff +10 pts, inland ±25%) and a break-even supplier price.
- **Price monitoring (C12)**: approving a deployment provisions rules per commodity and province: a % move over 28 days at the client's alert threshold, and the target price as a ceiling. `POST /clients/{id}/monitors/evaluate` raises one event per rule and observation, citing the observations. People acknowledge or dismiss events (dismissing needs a note); Those decisions become alert precision in the outcomes report.
- **Matching (C13)** `GET /clients/{id}/matches?commodity=`: suppliers ranked on status, certifications, origin, logistics and risk, with reasons. Excluded suppliers say why. Sellers are matched against a fictional reference buyer directory; no client's private profile is ever used for another client.
- **FX**: `GET/PUT /fx`. Load the illustrative reference rates with `iaes-data seed-fx`.

**The freight lanes, FX rates and tariffs are illustrative placeholders, not market data.** Replace them with carrier quotes, a rates feed and official tariff schedules before relying on any figure.

```powershell
.venv\Scripts\iaes-data seed-suppliers
.venv\Scripts\iaes-data seed-procurement --client-id <sample client id>   # FX, urea RFQ + quotes, comparison, dossiers, monitoring
```

## Agentic operations (Phase 4)

**Hard rule: nothing in this build can send or transact.** Agents have read-only tools (a test checks every registered tool). Every outbound message, RFQ dispatch, purchase order or payment is an `OutboundAction` in the approval inbox, waiting for a named approver from the deployment's approval rules. There is no delivery channel: an approved item is recorded and held (`delivery_status: held: no delivery channel in this build`). Every draft and decision is in the audit log with its provenance.

- **Approval inbox (C18)** `GET /inbox`, `POST /outbound/{id}/decision` (approve, reject with a note, or cancel by the drafter). The approver must be named in the rules (`external_comms` for messages, `transactions` for POs and payments; a PO over a spend threshold needs that threshold's approvers) and cannot be the drafter. Queue items with `POST /rfqs/{id}/dispatch` (one per invited supplier) and `POST /landed-cost/{id}/purchase-order`. A pending duplicate is not drafted twice.
- **Supplier follow-ups (C15)** `POST /clients/{id}/followups/draft`: reminders to invited suppliers who missed an approved RFQ's response date, requests to extend a top-ranked quote that expires within 7 days, and information chases for suppliers whose dossier needs documents (when C16 is off).
- **Document collection (C16)**: a per-supplier checklist from the latest dossier (`POST /clients/{id}/suppliers/{sid}/documents/checklist`), a drafted request for missing or rejected items (marked requested only once approved), `POST /supplier-documents/{id}/receive` (file upload with automatic checks: type, size, PDF header, expiry, matching document type) and `/verify` (accepting with failed checks, or rejecting, needs a note).
- **Conditional alerts and opportunities (C17)** `POST /clients/{id}/alerts/evaluate`: a price signal combined with another condition. Market above target while a valid ranked quote lands below it (opportunity, with the estimated saving); a price event on a commodity with at most one usable qualified supplier; the best quote expiring soon. Acting or dismissing (with a note) feeds alert precision.
- **Scheduled surveillance (C14)**: each run checks monitors, raises alerts, drafts follow-ups and document requests, and records an outcomes snapshot. Steps skip capabilities the deployment does not enable. The cadence comes from the deployment (daily when the client monitors the market, weekly otherwise). `IAES_SURVEILLANCE_AGENT_TASKS=1` also queues a market-agent task per run (off by default because it costs model calls). `POST /clients/{id}/surveillance/run` runs one now.
- **Outcomes** `GET /deployments/{id}/outcomes`, `POST .../outcomes/snapshot`: per enabled capability, what it produced and the human feedback on it, then rolled up per mapping rule so the rule table can be tuned from evidence. Headline: savings vs baseline landed cost (`PUT /clients/{id}/baselines/{commodity}`; without one, the client's target price is used and flagged), alert precision (C12 + C17), supplier RFQ response rate, agent outputs accepted vs rejected, and messages sent (always 0).

```powershell
.venv\Scripts\iaes-ops due                      # which clients are due a run
.venv\Scripts\iaes-ops run-due --loop           # the scheduler (docker-compose runs this as `operations`)
.venv\Scripts\iaes-ops run --client-id <id>     # one run now
```

## Market and trade intelligence (Phase 5)

**Live connectors.** Each one is an ingestion adapter: it fetches from a public source and sends the rows through the normal validation pipeline. Every row links back to its ingestion run, which records the exact request (method, URL, POST body, time, response size and SHA-256). Each connector's licence is stored on its `Source` record. Re-running a connector skips rows that are already stored unchanged.

| Connector | Endpoint | Loads | Licence (in `Source.licence`) |
|---|---|---|---|
| `boc_fx` | Bank of Canada Valet `observations/FXUSDCAD,FXEURCAD/json` | `fx_rates` USD/CAD, EUR/CAD (daily) | Bank of Canada terms: attribution; rates are indicative, not for executing FX trades |
| `worldbank_pink_sheet` | World Bank CMO historical monthly workbook (the URL changes each month: pass `--param url=...`) | UREA (prill, FOB Middle East) and POTASH (KCl, CFR Brazil), region `INTL`, USD/t | World Bank dataset terms with attribution; the fertilizer series come from third parties (Bloomberg, Green Markets), so **confirm commercial-use terms** before passing them to clients |
| `statcan_wds` | Statistics Canada WDS `getDataFromCubePidCoordAndLatestNPeriods` | Table 18-10-0258-01 nitrogen fertilizer price index (ON, SK, AB, quarterly) and 32-10-0039-01 N and K2O shipments by fertilizer year | Statistics Canada Open Licence |

HS-level trade data is not connected. The international merchandise trade database (CIMT) has no WDS API: WDS only has HS sections (table 12-10-0099).

```powershell
.venv\Scripts\iaes-data connectors list
.venv\Scripts\iaes-data connectors run all                       # live network
.venv\Scripts\iaes-data connectors run all --mode fixtures       # replays the recorded responses (no network)
.venv\Scripts\iaes-data connectors run boc_fx --param start=2026-11-01 --param end=2026-12-21
.venv\Scripts\iaes-data seed-m6 --client-id <id>                 # sample sales + freight rates for C19/C20
```

The recorded responses live in `backend/src/iaes/data/connectors/fixtures/`; `manifest.json` lists the URL each one came from. Tests use only these fixtures and never the network. The API equivalents are `GET /connectors` and `POST /connectors/{key}/run` (`{"mode": "live" | "fixtures"}`), and the frontend's **Sources** page.

**Second-source check (C21).** Each new price, or price-index row, is compared with a *different* source for the same commodity. If the region and basis are the same, it compares levels after FX (nearest Bank of Canada rate) and unit conversion. If the bases differ (an international benchmark against provincial delivered prices, or a price index), it compares *moves* over the same dates. The bands are set per commodity and source pair in `backend/src/iaes/data/reference/cross_check.json`.

- A disagreement beyond the band is quarantined as `source_disagreement`, but only for commodities whose approved deployment enables C21; elsewhere it is a warning. A reviewer can accept it with a note.
- A series that no other source covers is labelled single-source (`GET /cross-check/coverage`, and a badge on the dashboard), not quarantined.
- When a second source agrees with a row flagged as an outlier, the outlier flag is downgraded to a warning, because the move is corroborated.
- The result is stored on the observation (`cross_check`) and in its provenance.

**Demand intelligence (C19).** `GET /clients/{id}/demand-outlook` gives up, flat or down, with confidence, per commodity and province. It weighs three signals with fixed weights:
- Statistics Canada fertilizer shipments: nutrient totals, used as a proxy for product demand.
- The provincial price move over about 12 weeks.
- The client's own sales, uploaded with `POST /clients/{id}/sales` (CSV: sku, commodity, region, period, quantity, unit). These are private to that client.

Every figure is cited. The `demand` agent explains the outlook; it does not compute it. The outlook is recorded in RFQ provenance (C10, never in the RFQ text) and in match results (C13).

**Trade and logistics (C20).**
- HS checks and duty use the Canada Customs Tariff, chapter 31, copied from the CBSA schedule on 2026-12-22 (`procurement/reference/customs_tariff.json`): urea 3102.10.00 and potassium chloride 3104.20.00 are Free under MFN and every preferential tariff.
- The 35% surtax for goods of Russia and Belarus is recorded under `other_measures`.
- Freight comes from the client's own quotes and rate sheets (`POST /clients/{id}/freight-rates`, CSV). There is no live freight feed.
- `GET /clients/{id}/trade-check` summarises all of this.
- When C20 is enabled, landed-cost scenarios (C11, which now requires C20) use these duty and freight figures with citations. The illustrative lane table remains a labelled fallback.
- The compliance agent (C7) keeps sanctions, certifications and import eligibility, and no longer states duty.

**Re-mapping.** Ruleset `2026.12-m6.1` adds rules R19 to R21. Approved deployments are never changed in place. Re-mapping (`POST /profiles/{id}/map`) proposes a new version, and the response and deployment view list what it adds or removes compared with the approved one, with reasons.

**Not covered:**
- HS-level trade flows (no API).
- The World Bank's commercial-use terms for the third-party fertilizer series (still to confirm).
- The FIPI nitrogen index for SK in Q2 2026 (168.4, a real price spike) is quarantined as an outlier by the existing check, because no second source moved with it. It needs a reviewer.
- Agents were exercised only with the mock model.
- Postgres and Docker were not run, because Docker is not installed on the dev machine.

## Run with PostgreSQL (Docker)

```powershell
docker compose up --build
docker compose run --rm worker seed --profile /samples/sample_client_profile.json
docker compose run --rm worker ingest /samples/prices_sample.csv --source "Sample price file"
```

## Client lifecycle (API)

| Step | Endpoint |
|---|---|
| Create client | `POST /clients` |
| Intake → draft profile (versioned, with per-field provenance) | `POST /clients/{id}/profiles` |
| Questions to send back | `GET /profiles/{id}/gaps` |
| Confirm an extracted field / the profile | `POST /profiles/{id}/fields/confirm`, `POST /profiles/{id}/confirm` |
| Map → proposed deployment | `POST /profiles/{id}/map` |
| Approve or reject (approval provisions the commodity registry) | `POST /deployments/{id}/decision` |
| Capability library and rule table | `GET /capabilities`, `GET /rules` |

## Data pipeline

`fetch → parse → normalise → validate → accept | quarantine → provenance + audit`

- **Normalise:** column aliases (price/value, province/region, date/observed_at), province names to codes, units converted to the commodity's unit (price per kg/lb/short ton → per tonne), currency codes, dates and numbers.
- **Validate:** required fields, known commodity, positive value, future/stale dates, duplicates (within a file and against stored data), conflicting values from the same source, and outliers against history (robust z-score plus a minimum 15% move, so normal trends pass).
- **Quarantine:** rows that fail are stored, never dropped. A reviewer can accept unusual-but-complete rows (outlier, stale, duplicate, future date) with a required note. Rows with structural problems can only be rejected and re-ingested.
- **Provenance:** every observation links to its ingestion run (with row number), its source, any unit conversion, and the transform version. `GET /provenance/{entity_type}/{id}` returns the full tree.
- **Audit:** append-only and hash-chained. The ORM refuses updates and deletes, PostgreSQL enforces it with a trigger, and `GET /audit/verify` detects any tampering.

## Configuration

| Variable | Default |
|---|---|
| `IAES_DATABASE_URL` | `sqlite:///./iaes.db` |
| `IAES_AUTO_CREATE` | `1` (create tables on start; set `0` when using Alembic) |
| `IAES_CORS_ORIGINS` | `http://localhost:5173` |
| `IAES_STALENESS_DAYS` | `365` |
| `IAES_OUTLIER_Z` / `IAES_OUTLIER_MIN_REL_DEV` / `IAES_OUTLIER_MIN_HISTORY` | `4.0` / `0.15` / `5` |
| `IAES_MODEL_PROVIDER` | `mock` (`anthropic` for live Claude calls) |
| `IAES_MODEL_ROUTES` | JSON overrides per task class, e.g. `{"review": {"model": "claude-sonnet-5-5"}}` |
| `IAES_DEFAULT_CLIENT_BUDGET_USD` | `50` per client per month |
| `IAES_TASK_BACKOFF_BASE` | `5` seconds (exponential, capped at 600) |

Note: the sample CSV has fixed dates (Sep–Dec 2026), so its rows will start being quarantined as stale after `IAES_STALENESS_DAYS`.
