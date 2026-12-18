# DéjàOps — Agentic Incident Response Assistant

DéjàOps tests whether a remembered fix still fits the current incident before recommending it. It recalls prior outcomes, ranks causes, runs read-only checks, exposes the evidence to an engineer, waits for approval, and learns from the confirmed result.

## What is implemented

- Account sign-in with administrator, operator and viewer roles, plus an incident overview and operational dashboard
- FastAPI API with SQLite for a zero-setup local demo and PostgreSQL in Docker
- Azure Monitor metric validation with resource allowlists, freshness and provenance checks
- Microsoft Entra application roles via the authenticated Azure Container Apps ingress
- Optional Hindsight bank-scoped retain/recall, durable delivery queue and local fallback
- Optional Groq open-weight model ranking for operational incidents, with deterministic demo and fallback
- Six-tool-call limit per diagnosis
- Worked/failed action scorecards and failed-action warnings
- Major-deploy staleness marker with read-only re-verification
- Pattern-based masking of common secrets, email addresses and IPv4 addresses at intake
- Verified-evidence approval gate and independently audited manual outcomes
- Automated coverage for the required demo and safety scenarios

Only the seeded demo incidents generate simulated readings. In operational mode, mapped Azure Monitor checks return fresh validated evidence or report telemetry unavailable. See [the production release plan](PRODUCTION_PLAN.md) and [Azure deployment runbook](infra/azure/README.md) for the pilot and outstanding release gates.

## Run locally

Install dependencies:

```powershell
npm install
python -m pip install -r backend/requirements.txt
```

For a local HTTP session, set the cookie override in the terminal that will run FastAPI. Provision the first administrator using the interactive password prompt:

```powershell
$env:AUTH_COOKIE_SECURE = 'false'
python -m backend.app.users engineer@example.com --role admin
python -m uvicorn backend.app.main:app --reload --port 8000
```

To use the synthetic demo, set `DEMO_MODE=true` in the API environment before startup. Use a separate SQLite file for that demo so synthetic records stay separate from operational records.

Start the dashboard in another terminal:

```powershell
npm run dev
```

Open `http://localhost:5173` and sign in with the account you provisioned. SQLite data is stored in `dejaops.db` by default. The Vite server proxies `/api` to port 8000. For a different port, set `DEJAOPS_PROXY_TARGET` in the frontend terminal and add the exact browser origin to the backend's `CORS_ORIGINS` allowlist.

## Demo script

1. Open `INC-3001`, turn memory off, and select Run diagnosis. DéjàOps shows the simulated checks and limited-evidence guidance.
2. Turn memory on and run diagnosis again. It recalls `INC-2812`, notices the major deploy, re-checks the simulated pool and recommends the historically successful action.
3. Approve the recommendation and record whether it worked. This updates the demo scorecard. Synthetic outcomes stay local.
4. Open `INC-3002` and run diagnosis. The simulated pool is healthy, so DéjàOps rejects that cause and checks Redis instead.
5. For other incidents, an operator can record a manual outcome with a reason. The decision and outcome history shows the actor and recorded action.

## Optional services

Copy `.env.example` to `.env` and configure only the services you want:

```text
HINDSIGHT_URL=https://api.hindsight.ai
HINDSIGHT_ENABLED=false
HINDSIGHT_API_KEY=
HINDSIGHT_BANK_ID=dejaops-incidents
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b
LLM_PROVIDER=disabled
```

### Groq open-weight model

Create a key in the [Groq console](https://console.groq.com/keys), set it in the untracked local `.env`, and set:

```dotenv
LLM_PROVIDER=groq
GROQ_MODEL=openai/gpt-oss-120b
GROQ_API_KEY=
```

Fill the blank key value locally. The provider receives the redacted service and symptom summary. Raw logs remain local. The backend validates the returned hypothesis schema, retries once on malformed output or provider failure, then falls back to local ranking. A model ranking cannot authorize a fix without a fresh approved telemetry check. Demo mode stays deterministic.

For a synthetic provider smoke check, run `python -c "import asyncio; from backend.app.llm import rank_hypotheses; print(asyncio.run(rank_hypotheses('synthetic-payments','Database pool waits and checkout timeouts','')))"`. An unavailable model returns `None`. This checks connectivity, while quality requires a labeled incident evaluation.

Run `python -m backend.app.evaluate_ranker` to compare the configured model and the deterministic fallback on eight synthetic incidents with known causes. It reports coverage and top-one and top-three matches. Use representative labeled pilot incidents, with approved data handling, before claiming model quality gains.

For incomplete reports, the dashboard shows up to four unconfirmed causes and a read-only comparison to run next. The displayed signals describe what to look for. They do not count as collected telemetry or enable approval.

Rerun the 12-case early-outage benchmark with:

```powershell
python -m backend.app.evaluate_ranker --cases backend/tests/fixtures/incident_ranking_early_outage.json
```

The benchmark scores the raw ranking and the new shortlist on the same model responses. Its check-coverage metric measures whether the guidance includes a distinguishing observation for the later-confirmed cause. The benchmark does not execute those checks.

Incomplete diagnoses display the local shortlist by default. Replay the same reports with offline, simulated follow-up evidence using `python -m backend.app.replay_triage`. The replay promotes supported candidates, drops weakened ones, and retains candidates with missing evidence. If every first-round candidate is weakened, a second round checks mechanisms outside that shortlist. The dashboard exposes the same second round as conditional read-only guidance. Replay findings are separate from production telemetry and approval.

### Azure telemetry and identity

Configure the deployment-owned `AZURE_MONITOR_MAPPINGS` JSON per exact service and environment. Each check specifies the approved ARM resource ID, metric namespace and name, aggregation, units, direction and threshold. Enable `AZURE_MONITOR_ENABLED=true` only after verifying those values against real metrics and granting the runtime managed identity read access to the specific resources. The pilot uses Microsoft Entra sign-in with assigned application roles via the authenticated same-origin Container Apps ingress. See [Azure setup](infra/azure/README.md).

### Hindsight

Hindsight credentials stay on the backend. Set `HINDSIGHT_ENABLED=true` only when the memory bank and data-sharing policy have been approved. Approved operational outcomes are queued transactionally. Run `python -m backend.app.memory_worker` to deliver due outcomes with retries. The worker uses a stable document ID for each outcome. A failed request leaves the outcome locally available for retry.

For local PostgreSQL development:

```powershell
docker compose up --build
```

Set `AUTH_COOKIE_SECURE=false` in the Compose environment for a loopback HTTP session and provision an account with `docker compose exec api python -m app.users engineer@example.com --role admin`. Keep secure cookies enabled for HTTPS environments.

## Verification

```powershell
python -m pip install -r backend/requirements-dev.txt -r backend/requirements-deploy.txt
python -m pytest backend/tests -q
npm run build
```

The release image uses versioned Alembic migrations. Set the intended database URL, run `python -m alembic -c backend/alembic.ini upgrade head`, then start production with `SCHEMA_AUTO_CREATE=false`. The readiness probe checks the expected schema revision.

`npm run lint` uses oxlint. On Windows machines where Application Control blocks native Node bindings, the lint process itself may be blocked even though the TypeScript production build succeeds.
