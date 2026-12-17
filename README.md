# DéjàOps — Agentic Incident Response Assistant

DéjàOps tests whether a remembered fix still fits the current incident before recommending it. It recalls prior outcomes, ranks causes, runs read-only simulated checks, exposes the evidence to an engineer, waits for approval, and learns from the confirmed result.

## What is implemented

- Account sign-in with administrator, operator and viewer roles, plus an incident overview and operational dashboard
- FastAPI API with SQLite for a zero-setup local demo and PostgreSQL in Docker
- Current Hindsight bank-scoped retain/recall API integration with a local-facts fallback
- Optional Groq ranking for unfamiliar incidents; deterministic fallback keeps the demo available
- Six-tool-call limit per diagnosis
- Worked/failed action scorecards and failed-action warnings
- Major-deploy staleness marker with read-only re-verification
- Pattern-based masking of common secrets, email addresses and IPv4 addresses at intake
- Approval gate before any outcome can be recorded
- Automated coverage for the required demo and safety scenarios

Only the seeded demo incidents can generate simulated readings. Other incidents report that verified telemetry is unavailable. See [the production release plan](PRODUCTION_PLAN.md) for the Azure pilot and outstanding release gates.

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

1. Open `INC-3001` and turn memory off. DéjàOps shows current checks but only limited-evidence guidance.
2. Turn memory on. It recalls `INC-2812`, notices the major deploy, re-checks the pool, and recommends the historically successful action.
3. Approve the recommendation, then record whether it worked. This updates the scorecard and retains the confirmed experience when Hindsight is configured.
4. Open `INC-3002`. The pool check is healthy, so DéjàOps rejects the old cause and checks Redis instead.

## Optional services

Copy `.env.example` to `.env` and configure only the services you want:

```text
HINDSIGHT_URL=https://api.hindsight.ai
HINDSIGHT_API_KEY=
HINDSIGHT_BANK_ID=dejaops-incidents
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b
```

Hindsight credentials stay on the backend. With no Hindsight credentials, the UI explicitly labels recalled data as local demo memory. With no Groq key, known scenarios use the deterministic orchestrator and unfamiliar cases use a saved safe fallback.

For local PostgreSQL development:

```powershell
docker compose up --build
```

Set `AUTH_COOKIE_SECURE=false` in the Compose environment for a loopback HTTP session and provision an account with `docker compose exec api python -m app.users engineer@example.com --role admin`. Keep secure cookies enabled for HTTPS environments.

## Verification

```powershell
python -m pip install -r backend/requirements-dev.txt
python -m pytest backend/tests -q
npm run build
```

`npm run lint` uses oxlint. On Windows machines where Application Control blocks native Node bindings, the lint process itself may be blocked even though the TypeScript production build succeeds.
