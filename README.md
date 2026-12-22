# IAES: Intelligent Agentic Engineering Systems

A client-mapped procurement intelligence pipeline. Each client goes through intake and becomes a confirmed **demand profile**. A rule-based **capability mapper** then produces a **Client Deployment**: the specific data, agents, procurement tools and operations switched on for that client, each with a reason. See [SCOPE.md](SCOPE.md).

## Status

| Milestone | Contents | Status |
|---|---|---|
| **M1** | Phase 1 backend: schemas, ingestion + validation, provenance, audit, intake + mapper API | **Done** |
| **M2** | Phase 1 frontend: intake, deployment view, dashboard | **Done** |
| **M3** | Phase 2: model gateway, agent registry, agents, task state, review + confidence | **Done** |
| M4 | Phase 3: dossiers, RFQs, landed cost, monitoring, matching | Next |
| M5 | Phase 4: surveillance, follow-ups, documents, alerts, approval inbox | Planned |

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
    api/             API service (FastAPI) and routers
  migrations/        Alembic (includes PostgreSQL append-only trigger on audit_log)
  tests/
frontend/            React + TypeScript + Vite (port 5173): intake, profile review, deployment, dashboard,
                     upload, quarantine review, provenance viewer, audit log, agents, tasks, usage
samples/             fictional sample client profile, price CSV with deliberate bad rows, RFP, suppliers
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
