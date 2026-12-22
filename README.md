# IAES: Intelligent Agentic Engineering Systems

A client-mapped procurement intelligence pipeline. Each client goes through intake and becomes a confirmed **demand profile**. A rule-based **capability mapper** then produces a **Client Deployment**: the specific data, agents, procurement tools and operations switched on for that client, each with a reason. See [SCOPE.md](SCOPE.md).

## Status

| Milestone | Contents | Status |
|---|---|---|
| **M1** | Phase 1 backend: schemas, ingestion + validation, provenance, audit, intake + mapper API | **Done** |
| **M2** | Phase 1 frontend: intake, deployment view, dashboard | **Done** |
| M3 | Phase 2: model gateway, agent registry, agents, task state, review + confidence | Next |
| M4 | Phase 3: dossiers, RFQs, landed cost, monitoring, matching | Planned |
| M5 | Phase 4: surveillance, follow-ups, documents, alerts, approval inbox | Planned |

No existing dashboard was found in this folder, so the project started from scratch.

## Layout

```
backend/
  src/iaes/
    data/            data service: models, audit, provenance, ingestion pipeline, worker CLI
      ingestion/     adapters (CSV, Excel, REST, records/manual) -> normalise -> validate -> pipeline
    mapping/         demand profile schema, signals, capability library, rule table, mapper, lifecycle
    api/             API service (FastAPI) and routers
  migrations/        Alembic (includes PostgreSQL append-only trigger on audit_log)
  tests/
frontend/            React + TypeScript + Vite (port 5173): intake, profile review, deployment, dashboard,
                     upload, quarantine review, provenance viewer, audit log
samples/             fictional sample client profile + price CSV with deliberate bad rows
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

There is no login yet: the "Acting as" field in the top bar is sent as `X-Actor` on every change and recorded in the audit log. Writes are refused until it is filled in.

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

Note: the sample CSV has fixed dates (Sep–Dec 2026), so its rows will start being quarantined as stale after `IAES_STALENESS_DAYS`.
