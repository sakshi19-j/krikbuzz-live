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

**Live-link load-test result (2026-12-26):** The production URL completed the default test with 50 WebSocket clients. It observed 13 balls (seq 10485–10497), zero missing client deliveries, zero negative latency samples, no client errors or sequence gaps, and successful reconnect replay (`since=10496` replayed seq 10497). The script reported max `created_at`-to-client latency **622.66 ms** and p95 **580.06 ms**, below its 1,000 ms threshold, and exited with `"passed": true`. This is the script's measured result, not a clock-independent guarantee: it subtracts a database timestamp from the client machine's wall clock, and clock alignment was not verified for this run. The 1-second threshold is therefore **reported as passing by the script, but not independently validated across clocks**. Replay correctness was tested separately; replay latency was not measured.

## Feature status

- Implemented locally: authentication and roles, match scoring/feed, replay and automatic reconnect, predictions/leaderboard, chat, Ask, and AI commentary/moderation.
- API tests, local browser checks, migrations, and frontend build/lint have passed. See [`PROGRESS.md`](./PROGRESS.md) for phase-by-phase evidence and known issues.
- **AI commentary coverage (2026-12-27):** **248/248 unique delivery slots** are cached. One fill run generated 13 strict-JSON Groq batches (up to 20 deliveries, 30 seconds apart) with `openai/gpt-oss-120b`; each successful batch was persisted. At the latest verification, all 4,804 retained rows mapped to those cached slots; the 49 newest repeated-loop rows (seq 11700–11748) still had template text because they were created after the fill. The live feed no longer calls an LLM for commentary: new deliveries reuse the newest cached line for that delivery slot or keep the template. To resume an interrupted fill or propagate already-cached lines, run from the repository root: `.\.venv\Scripts\python.exe scripts\fill_commentary.py`. It skips cached slots, saves each batch, and stops on HTTP 429 while printing the provider limit message and retry time without exposing keys.
- **Deployment and live WebSockets:** The live 50-client run had continuous delivery and successful reconnect replay; its script reported max latency below one second. Treat that threshold result as clock-dependent, not independently validated.
- **Live feature smoke checks:** with eight WebSocket clients connected, Ask returned an answer in 0.59 seconds; normal chat was accepted in 0.99 seconds and its event was observed on a connected socket; the abuse blocklist returned HTTP 422.
- **AI commentary coverage:** at the latest production check, **0/248 unique delivery slots** had cached AI commentary (4,899 retained ball rows checked). A backfill attempt received HTTP 429 from both configured providers, including after a 65-second cooldown, so no AI lines were generated or persisted; all balls still have their immediate template line. Commentary generation remains asynchronous. When a slot has an AI line, new loops copy that same line from the corresponding delivery in the preceding loop, while retaining the template fallback. Valid out-of-order provider lines are normalized by seq; missing or duplicate seq values are rejected.
- PWA offline scorecard and voice Ask are intentionally deferred until all earlier delivery checks pass.

## AI usage log

- **Chat moderation:** message text is sent to the configured provider for an abusive-content classification. Blocklist matches are rejected first; provider unavailability fails closed with a service error.
- **Ask the match:** common score, run-rate, top-scorer, current-over, last-ball, and leaderboard questions are identified by keyword matching. Application code reads the database and computes numeric answers; Ask does not call an LLM.
- **Commentary:** a template line is persisted immediately for each ball. The offline fill command uses Groq structured JSON with delivery data only, saves each batch, and reuses cached lines across loops. The live feed reads cached lines or the template and never calls an LLM for commentary.
- Gemini requests use `store=False`. Groq is the fallback. No API keys, JWTs, or passwords are included in prompts.

## Deployment

The repository contains a single-project Vercel Services configuration in [`vercel.json`](./vercel.json), routing `/api/*` and `/ws` to FastAPI and other paths to Vite. The function region is `dub1`, and Python functions have `maxDuration: 300`; the app rotates WebSockets before that limit. Configure environment variables in the Vercel project settings without sharing their values in chat. The latest production 50-client test reported `"passed": true` with max measured latency below 1 second; see the clock-alignment caveat above.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for the data flow, schema, trade-offs, and scaling limits.
