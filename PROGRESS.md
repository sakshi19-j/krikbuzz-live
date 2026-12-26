# Krikbuzz Live progress

## Checklist

- [x] Phase 0 - Check workspace and tool versions; define the implementation and delivery plan.
- [x] Phase 1 - Create the project skeleton, configuration, and local development workflow.
- [x] Phase 2 - Implement FastAPI, database schema, authentication, match scoring, and contract endpoints.
- [x] Phase 3 — Implement deterministic match advancement, WebSocket replay/live delivery, chat, predictions, and leaderboard.
- [x] Phase 4 — Add Gemini/Groq integration, moderation, commentary, and question intent handling.
- [x] Phase 5 — Build the mobile-first React + Vite client and reconnecting live experience.
- [x] Phase 6 — Add focused unit/contract tests, local 50-client load test, README, and architecture documentation.
- [ ] Phase 7 — Validate integrations and deploy to Vercel; verify live WebSockets and report real load-test results.
- [ ] Phase 8 — Only after earlier checks pass, add and verify the PWA offline scorecard and voice Ask.

## Phase 0 - Checks and plan

- Git available: `git 2.49.0.windows.1`.
- Python available: `Python 3.13.2` (meets the 3.12+ requirement).
- Node available: `Node v22.14.0`; npm `10.9.2`.
- Workspace `E:\krikbuzz-live` was empty and was not initially a Git repository. The user supplied the GitHub repository URL after phase 0; the remote was configured and the phase 0 commits were pushed.
- No software was installed.
- Phase 0 was committed locally as `f3b5152` and `ed293e0`; both commits were later pushed to the supplied remote.
- The project layout was selected and checked against current platform documentation in phase 1. Pause for Vercel, Supabase, and AI-provider credentials when those integrations are ready; credentials must be entered locally or in provider dashboards, not in chat.

## Phase 1 - Skeleton and local workflow

- Added a React + TypeScript + Vite workspace and a FastAPI ASGI backend. `GET /api/health` returns exactly `{"status":"ok"}`.
- Added root scripts for the frontend, API server, API tests, build, and lint. Vite proxies `/api` and `/ws` to the local FastAPI server.
- Added a single-project Vercel Services configuration routing `/api/*` and `/ws` to FastAPI and other paths to Vite; Python function `maxDuration` is set to 300 seconds. Services are currently documented as beta on all plans.
- Added `.env.example` containing only empty placeholders; no credentials were added.
- Vercel's current region guidance confirms functions can be pinned near the database; the project is configured for the user-selected `dub1` region to align with Supabase `eu-west-1`.
- Checked current official documentation before choosing the deployment layout: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python), [FastAPI on Vercel](https://vercel.com/docs/frameworks/backend/fastapi), [Vercel Services](https://vercel.com/docs/services), [Vercel WebSockets](https://vercel.com/docs/functions/websockets), [function duration limits](https://vercel.com/docs/functions/configuring-functions/duration), [Gemini API](https://ai.google.dev/gemini-api/docs), and [Groq API](https://console.groq.com/docs/overview).
- Local verification: `npm run build` and `npm run lint` passed; `npm run test:api` passed (1 test). FastAPI and Vite ran locally; direct and proxied health checks returned the exact contract response; the browser rendered the page and showed the API as ready. Pytest reports one upstream Starlette/httpx deprecation warning.
- Vercel `vercel.json` parses as JSON. No Vercel deployment or live WebSocket verification has been attempted yet; those remain for the deployment phase.

## Phase 2 - API foundation

- Added SQLAlchemy models and an Alembic schema migration, including the seeded `demo` match. The PostgreSQL engine requires a Supabase pooler hostname and disables psycopg prepared statements for pooler compatibility.
- Added database-backed signup/login with Argon2 password hashes, signed Bearer tokens, fan-only self-signup, admin authorization helper, match listing, and ordered ball replay.
- Added scoring primitives for legal deliveries, wides/no-balls, runs, wickets, legal-ball overs, run rate, and batter rotation.
- Applied the migration to the user's Supabase transaction pooler, seeded the configured admin and test fan, and confirmed `alembic check` reports no schema drift.
- Live Supabase smoke test passed for the exact health response, seeded `demo` match, empty ball replay, and admin/fan login roles. Tokens and `.env` values were not displayed.
- `npm run test:api` passed 19 tests; `npm run build`, `npm run lint`, temporary-SQLite migration checks, and Pylance diagnostics passed. Pytest continues to emit one upstream Starlette/httpx deprecation warning.
- Vercel function region `dub1` is configured to align with Supabase `eu-west-1`. No Vercel deployment or live WebSocket verification has been attempted yet.

## Phase 3 - Live match, chat, and predictions

- Added a repeatable two-innings T20 demo schedule with one event every 2.5 seconds. Match-row locking makes sequence allocation idempotent across instances; catch-up is capped at 120 deliveries per advance, and database retention keeps the latest 20 loops.
- Added ordered WebSocket replay and live delivery with one ~300 ms poller per instance, live chat events, and an explicit `reset` event when a requested cursor predates retained balls. The endpoint returns clock-due deliveries for admin simulation; it does not bypass the match clock.
- Added next-over predictions, locked once that over begins, unique per fan/over/loop, exact/adjacent scoring (10/3 points), and a scored-prediction leaderboard.
- Added authenticated chat with a blocklist and a database-serialized five-message-per-ten-seconds limit. AI moderation and its timeout remain for phase 4.
- Applied migration `2df48d8e55a3` to Supabase. A disposable SQLite upgrade and Alembic drift check passed; Supabase is at the same revision and `alembic check` reports no schema changes.
- Verification: `npm run test:api` passed (31 tests); backend compilation, frontend build/lint, and local WebSocket route/replay tests passed. Pytest reports the existing upstream Starlette/httpx deprecation warning.
- Deployment and live-link WebSocket/load verification remain for phase 7; automatic client reconnect is part of phase 5.

## Phase 4 - AI features

- Added Gemini Interactions API and Groq fallback for AI-moderated chat, fixed-intent Ask classification, and cached batched commentary. Ball delivery and template commentary remain immediate and do not wait for AI.
- Updated `google-genai` to `>=2.0,<3` after Google's current SDK returned HTTP 400 on the legacy SDK. Installed SDK 2.34.0; added focused tests for its Interactions request shape and API-error fallback.
- `/ask` only classifies into the fixed intents; response values are computed from database rows. Moderation rejects blocklist matches immediately and fails closed if AI providers are unavailable.
- Applied migration `a8c39d5e60f1` to Supabase. A disposable SQLite upgrade and `alembic check` passed; Supabase is at the new head and `alembic check` reports no drift.
- Verification: `npm run test:api` passed (39 tests), backend compilation passed, and frontend build/lint passed. One upstream Starlette/httpx deprecation warning remains.
- A real Gemini v2 request timed out even with a 25-second diagnostic timeout, so direct Gemini availability is **not verified**. The real Gemini-first request did fall back successfully to Groq and returned the expected `score` intent. Retest Gemini during integration/deployment verification; no key values were displayed.

## Phase 5 - Live client

- Replaced the starter page with a mobile-first match centre: scoreboard, legal-ball overs/run rate, ordered delivery commentary, live/reconnecting status, next-over predictions, moderated chat, Ask, leaderboard, fan signup/login, and admin due-ball control.
- The client replays and deduplicates ball sequences, requests missing balls if a gap is observed, handles retention resets, and automatically reconnects with the last sequence cursor. Chat and prediction actions send Bearer tokens only from in-memory session state.
- Added loading, empty, and actionable error states; labelled inputs, semantic sections/lists, live announcements, visible keyboard focus, reduced-motion styling, and responsive layouts.
- Verification: `npm run build` and `npm run lint` passed. Browser checks against the local Supabase-backed app showed a changing live score and feed; 390px mobile and 1365px desktop had no horizontal overflow. Mocked browser flows verified login, chat, Ask, and prediction UI without writing test accounts or messages to Supabase. Mocked health failure and empty-match responses showed their expected UI states.
- Restarting the local API caused the client to reconnect using its last ball cursor (`since=2062`); the feed resumed with ordered increasing sequences and the live status returned to connected.
- During the initial catch-up of an older seeded match, local API requests intermittently hit the configured two-connection SQLAlchemy pool timeout and returned HTTP 500. After clock catch-up completed, requests returned 200 and the feed recovered. Investigate this under load testing before live deployment.

## Phase 6 - Tests, load test, and documentation

- Added database insertion timestamps to ball REST/WebSocket events and typed client parsing. The timestamp lets the load test measure insertion-to-client delivery rather than a proxy such as client-to-client spread.
- Added `scripts/loadtest.py`: 50 WebSocket clients by default, per-client sequence-gap/duplicate checks, measured latency against each ball's database timestamp, and reconnect replay from the last observed sequence. It exits nonzero on threshold, continuity, missing delivery, or replay failure. Its optional dependency is listed in `scripts/requirements-loadtest.txt`.
- Final local isolated SQLite smoke run: 50 clients for 15 seconds, 6 new balls (seq 53–58), maximum insertion-to-client latency 987.81 ms, p95 986.83 ms, zero missing deliveries, and reconnect replay passed at the default 1-second threshold. This does **not** validate Supabase/Postgres locking, Vercel fan-out, or production capacity; SQLite timestamp precision is lower.
- A separate attempt against the configured Supabase-backed local API returned HTTP 500 because the pooler hostname could not resolve and the small SQLAlchemy pool timed out. The Vercel live-link test remains outstanding for phase 7; no live result is claimed.
- Added setup, test/load-test instructions, deployment/AI status, and AI usage log to `README.md`; documented the event flow, data model, retention, trade-offs, and 100,000-fan limitations in `ARCHITECTURE.md`.
- Verification: `python -m pytest` passed (39 tests); backend and load-test compilation passed; `npm run build` and `npm run lint` passed; Pylance reported no errors in the modified Python schema/load-test or TypeScript API client.

## Phase 7 - Vercel deployment and live validation (in progress)

- The user provided a Vercel project URL. The frontend returned HTTP 200 and `GET /api/health` returned the exact `{"status":"ok"}` contract.
- Live 50-client load-test attempt failed: 13 balls observed, maximum insertion-to-client latency 684.99 ms, p95 579.13 ms, 11 missing client-ball deliveries, repeated sequence-gap reports at seq 3653, and reconnect replay failed.
- After the load run, `GET /api/matches` returned 200, but `GET /api/matches/demo/balls?since=0` returned HTTP 500; a request with a shorter cursor did not return within 40 seconds and was stopped. A separate one-client replay check could not proceed because its initial ball-list request returned HTTP 500.
- Sanitized Vercel logs confirmed PostgreSQL statement timeouts while waiting for the `matches` row lock, SQLAlchemy `QueuePool` exhaustion at the configured size of 2, and WebSocket pollers stopping after database errors. This is lock/pool contention under concurrency, not evidence of an invalid database URL; no secret or environment value was displayed.
- Mitigation: polling and ball replay no longer take a row lock when no delivery is due; due Postgres advancement uses a transaction-scoped, non-blocking advisory try-lock before taking the row lock. Read-only leaderboard and Ask routes also avoid locking the match row. Row-locked mutations refresh the match state before advancing.
- Commit `9ce35f0` containing that mitigation was pushed to `master`. After the push, the public `/api/matches` endpoint returned HTTP 200.
- The next 50-client run observed balls 4177–4187 with zero missing deliveries and successful reconnect replay, but failed acceptance: maximum insertion-to-client latency 10,092.77 ms, p95 6,124.09 ms, and two clients reported skipping seq 4175 before 4176.
- Code tracing identified a manager cursor race that can cause the seq gap: a joining socket's replay advanced the shared poll cursor without delivering newly replayed balls to already-connected sockets. `connect()` now broadcasts those unseen replay balls to existing sockets and preserves their chat/commentary cursors. The focused regression test, all four WebSocket tests, and the full API suite (43 tests) pass; Python compilation and `git diff --check` also pass. Commit `3ab010d` was pushed to `master`.
- After that push, one 50-client run observed no new balls during its 30-second window. A later run observed 13 balls (4942–4954), zero missing deliveries, no sequence errors, and successful reconnect replay, but still failed latency acceptance: maximum insertion-to-client latency 2,492.92 ms and p95 2,290.10 ms against the 1,000 ms limit.
- The latest live run therefore shows improved continuity and replay but does not pass the required latency threshold. The logs supplied cover 12:47–13:17 UTC; the user reports Production commit `3ab010d` was Ready by about 12:52 UTC. Those logs show a row-locking leaderboard query, while current source uses a non-locking read, so recheck deployment/log correlation and inspect sanitized logs from the next load-test window.
- The user reports Vercel Production is `3ab010d`/Ready. Their 13:10–13:14 UTC logs show `psycopg.errors.QueryCanceled` from a Postgres statement timeout while locking a `matches` row, SQLAlchemy `OperationalError` in WebSocket replay/polling, pool timeouts, and WebSocket function timeouts at 300 seconds. The traceback still shows `FOR UPDATE` in `get_leaderboard`, while current source has a non-locking read; recheck log/deployment correlation after the next deploy.
- Local follow-up: reduced each Postgres engine pool to one connection; commentary batch reservation no longer locks the match row; transient poll errors now log their SQLAlchemy/original cause and retry with capped exponential backoff instead of closing connected sockets. A failed initial replay closes with retryable code 1013, and server-initiated sockets rotate at 270 seconds for client replay/reconnect. Gemini 429 responses now trigger a per-process exponential cooldown (honoring numeric `Retry-After` headers) and immediately fall through to Groq when configured.
- Verification for these follow-ups: `python -m pytest -q` passes 49 tests; Python compilation and `git diff --check` pass; `npm run build` and `npm run lint` pass. Commit `6468e90` is pushed; live verification is pending.
- Vercel confirmed `6468e90` as Production/Ready. Its logs identified `QueuePool limit of size 1 overflow 0` in `list_matches` and `list_balls`; commit `89c74b2` restored pool size two, pushed to `master`, and passed the full 49-test suite.
- The user confirms Production is `89c74b2`/Ready and says the supplied logs belong to that deployment. The latest supplied `list_matches` traceback nevertheless reports `QueuePool limit of size 1 overflow 0`, an unexplained discrepancy with the deployed source configuration.
- The post-push 50-client run observed balls 6460–6473, zero missing deliveries, no sequence errors, and successful reconnect replay. The load-test script reported max/p95 `created_at`-to-client latency of 13,475.60/9,361.08 ms. Those values compare database and client wall clocks, so they are not reliable latency acceptance measurements. Replay correctness was checked separately; replay latency was not measured. The user confirms Vercel dashboard timestamps are IST (UTC+5:30).
- No single-clock end-to-end measurement or poll/query/broadcast durations have been collected. The required 1-second latency target is unverified. Per user direction, stop performance tuning; keep Phase 7 open and Phase 8 deferred.
- Live feature smoke checks: frontend and exact health contract returned HTTP 200; local test-fan login returned HTTP 200 as role `fan`; prediction returned HTTP 201 after retrying with a short cursor/current target. Blocklist moderation rejected a phrase with HTTP 422. A neutral chat moderation call timed out after 45.45 seconds (not retried because its commit outcome is unknown), and Ask timed out after 75.14 seconds without an answer. AI-backed chat moderation and Ask remain unverified/unhealthy; credentials and tokens were not printed.
- Gemini HTTP 429 responses and an Ask function reaching Vercel's 300-second timeout were observed in logs. The local cooldown/fallback and socket rotation have unit coverage but still need deployed verification.

## Delivery notes

- Commit and push completed phases. Do not claim deployment, live WebSocket, provider, or load-test success until actually verified.
- Keep this checklist current with implementation, test results, and any external blockers.
