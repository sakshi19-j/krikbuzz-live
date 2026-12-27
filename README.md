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

**Latest live-link load-test results (2026-12-27):** The first 50-client attempt failed to connect every client before timeout and reported retention resets/sequence skips. A retry connected all 50 clients and observed 13 balls (seq 26552–26564), with zero missing deliveries or sequence errors and successful reconnect replay (`since=26563` replayed seq 26564). However, measured max/p95 `created_at`-to-client latency was **1,558.69/1,528.48 ms**, exceeding the 1,000 ms threshold; the test therefore **failed**. Clock alignment is unverified, so this cross-clock metric is not a definitive latency measurement, but the script result remains a failure. Replay correctness passed; replay latency was not measured.

## Feature status

- Implemented locally: authentication and roles, match scoring/feed, replay and automatic reconnect, predictions/leaderboard, chat, Ask, and AI commentary/moderation.
- API tests, local browser checks, migrations, and frontend build/lint have passed. See [`PROGRESS.md`](./PROGRESS.md) for phase-by-phase evidence and known issues.
- **AI commentary coverage (2026-12-27):** **248/248 unique delivery slots** are cached. One fill run generated 13 strict-JSON Groq batches (up to 20 deliveries, 30 seconds apart) with `openai/gpt-oss-120b`; each successful batch was persisted. The live feed no longer calls an LLM for commentary: new deliveries reuse the newest cached line for that delivery slot or keep the template. Three newly observed balls (seq 24301–24303) each included cached AI commentary. To resume an interrupted fill or propagate cached lines, run from the repository root: `.\.venv\Scripts\python.exe scripts\fill_commentary.py`. It skips cached slots, saves each batch, and stops on HTTP 429 while printing the provider limit message and retry time without exposing keys.
- **Production checks (2026-12-27):** fan simulation denied (403). Prediction was accepted after match catch-up; duplicate and post-first-ball attempts returned 409. The prediction scored 3 adjacent points for 3 actual runs, and the leaderboard showed the same score. Five normal chat messages were accepted and the sixth returned 429; a blocklisted abuse phrase returned 422. Ask answered top-scorer and refused “Who will win?”. Score/overs matched database deliveries after both wides and no-balls (141/5 after 20.0 legal overs, RR 7.05). Three new WebSocket balls (seq 24301–24303) each carried cached AI commentary.
- Voice Ask uses the browser Web Speech API to fill the question field for review; it does not auto-submit. The microphone control is hidden when unsupported, and permission denial is announced. PWA offline scorecard remains deferred.

## AI usage log

- **Chat moderation:** message text is sent to the configured provider for an abusive-content classification. Blocklist matches are rejected first; provider unavailability fails closed with a service error.
- **Ask the match:** common score, run-rate, top-scorer, current-over, last-ball, and leaderboard questions are identified by keyword matching. Application code reads the database and computes numeric answers; Ask does not call an LLM.
- **Commentary:** a template line is persisted immediately for each ball. The offline fill command uses Groq structured JSON with delivery data only, saves each batch, and reuses cached lines across loops. The live feed reads cached lines or the template and never calls an LLM for commentary.
- Gemini requests use `store=False`. Groq is the fallback. No API keys, JWTs, or passwords are included in prompts.

## Deployment

The repository contains a single-project Vercel Services configuration in [`vercel.json`](./vercel.json), routing `/api/*` and `/ws` to FastAPI and other paths to Vite. The function region is `dub1`, and Python functions have `maxDuration: 300`; the app rotates WebSockets before that limit. Configure environment variables in the Vercel project settings without sharing their values in chat. The latest production 50-client run failed the measured 1-second latency threshold; see the result and clock-alignment caveat above.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for the data flow, schema, trade-offs, and scaling limits.
