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

It snapshots the current ball sequence, connects 50 clients, checks subsequent deliveries for sequence continuity, and separately reconnects from the last ball cursor to verify ordered replay. Its reported `created_at`-to-client latency subtracts a database timestamp from the client machine's wall clock; without independently established clock alignment, the threshold result is not trustworthy. Replay correctness is checked, but replay latency is not measured. Options include `--clients`, `--duration`, `--match-id`, and `--max-latency-ms`. It prints JSON metrics and exits nonzero if the run fails.

**Local load-test result:** 50 clients against an isolated local SQLite API for 15 seconds; 6 balls, maximum insert-to-client latency 987.81 ms, p95 986.83 ms, no missing deliveries, and reconnect replay passed at the default 1-second threshold. SQLite's timestamp precision and single-process topology make this a smoke test, not a production-capacity result.

**Live-link load-test result:** Production is reported Ready on commit `89c74b2`. The latest 50-client run observed balls 6460–6473, zero missing deliveries, no sequence errors, and successful reconnect replay. The script reported max `created_at`-to-client latency of 13,475.60 ms and p95 of 9,361.08 ms, above the 1,000 ms target. These are raw observations, not a reliable latency acceptance result: the script subtracts database `created_at` from the client machine's wall clock, and those clocks were not shown to be aligned. No single-clock end-to-end measurement or per-poll, per-query, and per-broadcast durations have been collected. The run did separately check reconnect replay correctness; it did not report replay latency. The user reports Vercel dashboard times are IST (UTC+5:30) and the supplied logs belong to `89c74b2`. Those logs still show `QueuePool limit of size 1 overflow 0` in `list_matches`, despite `89c74b2` configuring a two-connection pool; this runtime discrepancy remains unexplained. Do not claim the 1-second latency target passes.

## Feature status

- Implemented locally: authentication and roles, match scoring/feed, replay and automatic reconnect, predictions/leaderboard, chat, Ask, and AI commentary/moderation.
- API tests, local browser checks, migrations, and frontend build/lint have passed. See [`PROGRESS.md`](./PROGRESS.md) for phase-by-phase evidence and known issues.
- **Gemini direct availability is unverified:** a real SDK 2.x request timed out, including a diagnostic attempt with a 25-second timeout. The Gemini-first path did fall back successfully to Groq in a real question-classification smoke test.
- **Deployment and live WebSockets:** The public Vercel frontend and health endpoint returned 200, and the user confirms Production is `89c74b2`/Ready. The live 50-client run had continuous delivery and successful reconnect replay, but latency is not validated because the reported metric compares database and client clocks. See the test log above and [`PROGRESS.md`](./PROGRESS.md).
- **Live feature smoke checks:** frontend and health returned 200; test-fan login returned 200 with role `fan`; a prediction was accepted with HTTP 201. The configured blocklist rejected its test phrase with HTTP 422. A neutral chat moderation request timed out after 45 seconds, and Ask timed out after 75 seconds; neither AI-backed path is verified as healthy. The timed-out chat write was not retried because its commit outcome is unknown.
- PWA offline scorecard and voice Ask are intentionally deferred until all earlier delivery checks pass.

## AI usage log

- **Chat moderation:** message text is sent to the configured provider for an abusive-content classification. Blocklist matches are rejected first; provider unavailability fails closed with a service error.
- **Ask the match:** the question is sent only for classification into `score`, `current_over`, `last_ball`, `leaderboard`, or `unsupported`. Application code reads the database and writes all numeric answer content.
- **Commentary:** a template line is persisted immediately for each ball. The configured provider can generate cached lines in batches of up to eight from delivery data only. Commentary work does not block ball delivery.
- Gemini requests use `store=False`. Groq is the fallback. No API keys, JWTs, or passwords are included in prompts.

## Deployment

The repository contains a single-project Vercel Services configuration in [`vercel.json`](./vercel.json), routing `/api/*` and `/ws` to FastAPI and other paths to Vite. The function region is `dub1`, and Python functions have `maxDuration: 300`; the app rotates WebSockets before that limit. Configure environment variables in the Vercel project settings without sharing their values in chat. Live 50-client acceptance is still pending.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for the data flow, schema, trade-offs, and scaling limits.
