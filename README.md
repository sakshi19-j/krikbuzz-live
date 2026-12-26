# Krikbuzz Live

A mobile-first cricket match centre built with FastAPI, React + Vite, and Supabase Postgres. It includes a clock-driven demo T20, replayable live balls, fan predictions, chat moderation, AI commentary, and match Q&A.

## Requirements

- Git
- Python 3.12 or newer
- Node.js 22
- A Supabase Postgres pooler URL
- A `JWT_SECRET` of at least 32 characters
- At least one AI provider key (`GEMINI_API_KEY` or `GROQ_API_KEY`) for moderation, Ask, and AI commentary

Copy [`.env.example`](./.env.example) to `.env` and enter credentials locally. Never put credentials in source control, chat, or issue reports. `.env` is ignored by Git.

## Local setup

From the repository root in PowerShell:

```powershell
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
} else {
    Write-Output ".env already exists; leaving it unchanged."
}
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements-dev.txt
python -m pip install -r scripts\requirements-loadtest.txt
npm install
```

Edit `.env` locally. `DATABASE_URL` must use the Supabase pooler hostname. The example emails use the reserved `.invalid` domain and are placeholders, not working accounts.

Apply migrations and create the configured demo admin/fan accounts:

```powershell
Push-Location backend
python -m alembic upgrade head
python -m app.seed
Pop-Location
```

The seed command requires `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD`, `SEED_TEST_FAN_EMAIL`, and `SEED_TEST_FAN_PASSWORD` in `.env`. Seed passwords must contain at least 12 characters. Use those local values to sign in; passwords are intentionally not documented here. Public signup always creates a fan account.

Run the API and client in separate PowerShell terminals:

```powershell
npm run dev:api
```

```powershell
npm run dev
```

Vite serves the client at `http://localhost:5173` and proxies `/api` and `/ws` to FastAPI on port 8000.

## Checks and load test

```powershell
npm run test:api
npm run build
npm run lint
```

Run the 50-client WebSocket test against a project URL:

```powershell
python scripts\loadtest.py https://YOUR-PROJECT.vercel.app
```

It snapshots the current ball sequence, connects 50 clients, checks every subsequent ball's `created_at`-to-client receipt latency against a 1-second threshold, verifies per-client sequence continuity, and reconnects with the last ball cursor to check ordered replay. Client and database clocks should be synchronized. Options include `--clients`, `--duration`, `--match-id`, and `--max-latency-ms`. It prints JSON metrics and exits nonzero if the run fails.

**Local load-test result:** 50 clients against an isolated local SQLite API for 15 seconds; 6 balls, maximum insert-to-client latency 987.81 ms, p95 986.83 ms, no missing deliveries, and reconnect replay passed at the default 1-second threshold. SQLite's timestamp precision and single-process topology make this a smoke test, not a production-capacity result.

**Live-link load-test result:** Acceptance is still failing. The first 50-client run observed 13 balls, 11 missing client-ball deliveries, a sequence gap at 3653, and failed reconnect replay; Vercel logs showed Postgres row-lock waits and SQLAlchemy pool exhaustion. Commits `9ce35f0` and `3ab010d` added the non-blocking poll-lock and WebSocket cursor-race mitigations. The latest completed 50-client run on the reported `3ab010d` deployment observed 13 balls (4942–4954), zero missing deliveries, no sequence errors, and successful reconnect replay, but max latency was 2,492.92 ms and p95 was 2,290.10 ms. Commit `6468e90` adds transient DB retry, 270-second socket rotation, and AI-provider backoff. That deployment's one-connection pool then caused `QueuePool limit of size 1` timeouts for overlapping `/api/matches` and ball-replay requests; it has been changed to a two-connection bounded pool. Rerun acceptance on the current deployment; the 1-second threshold is not met.

## Feature status

- Implemented locally: authentication and roles, match scoring/feed, replay and automatic reconnect, predictions/leaderboard, chat, Ask, and AI commentary/moderation.
- API tests, local browser checks, migrations, and frontend build/lint have passed. See [`PROGRESS.md`](./PROGRESS.md) for phase-by-phase evidence and known issues.
- **Gemini direct availability is unverified:** a real SDK 2.x request timed out, including a diagnostic attempt with a 25-second timeout. The Gemini-first path did fall back successfully to Groq in a real question-classification smoke test.
- **Deployment and live WebSockets:** The public Vercel frontend and health endpoint returned 200. Vercel reports commit `3ab010d` as Production/Ready, but the 50-client live acceptance threshold still fails on latency; see the test log above and [`PROGRESS.md`](./PROGRESS.md).
- PWA offline scorecard and voice Ask are intentionally deferred until all earlier delivery checks pass.

## AI usage log

- **Chat moderation:** message text is sent to the configured provider for an abusive-content classification. Blocklist matches are rejected first; provider unavailability fails closed with a service error.
- **Ask the match:** the question is sent only for classification into `score`, `current_over`, `last_ball`, `leaderboard`, or `unsupported`. Application code reads the database and writes all numeric answer content.
- **Commentary:** a template line is persisted immediately for each ball. The configured provider can generate cached lines in batches of up to eight from delivery data only. Commentary work does not block ball delivery.
- Gemini requests use `store=False`. Groq is the fallback. No API keys, JWTs, or passwords are included in prompts.

## Deployment

The repository contains a single-project Vercel Services configuration in [`vercel.json`](./vercel.json), routing `/api/*` and `/ws` to FastAPI and other paths to Vite. The function region is `dub1`, and Python functions have `maxDuration: 300`; the app rotates WebSockets before that limit. Configure environment variables in the Vercel project settings without sharing their values in chat. Live 50-client acceptance is still pending.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for the data flow, schema, trade-offs, and scaling limits.
