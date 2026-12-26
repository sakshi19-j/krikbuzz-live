# Krikbuzz Live progress

## Checklist

- [x] Phase 0 - Check workspace and tool versions; define the implementation and delivery plan.
- [x] Phase 1 - Create the project skeleton, configuration, and local development workflow.
- [ ] Phase 2 - Implement FastAPI, database schema, authentication, match scoring, and contract endpoints (in progress; awaiting a valid Supabase pooler connection).
- [ ] Phase 3 — Implement deterministic match advancement, WebSocket replay/live delivery, chat, predictions, and leaderboard.
- [ ] Phase 4 — Add Gemini/Groq integration, moderation, commentary, and question intent handling.
- [ ] Phase 5 — Build the mobile-first React + Vite client and reconnecting live experience.
- [ ] Phase 6 — Add focused unit/contract tests, load test, README, and architecture documentation.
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

## Phase 2 - API foundation (checkpoint)

- Added SQLAlchemy models and an Alembic schema migration, including the seeded `demo` match. The PostgreSQL engine requires a Supabase pooler hostname and disables psycopg prepared statements for pooler compatibility.
- Added database-backed signup/login with Argon2 password hashes, signed Bearer tokens, fan-only self-signup, admin authorization helper, match listing, and ordered ball replay.
- Added scoring primitives for legal deliveries, wides/no-balls, runs, wickets, legal-ball overs, run rate, and batter rotation.
- Verification so far: `pytest` passed 19 tests; `npm run build`, `npm run lint`, `alembic upgrade head` on a temporary SQLite database, and `alembic check` passed. Tests use SQLite and do not establish Supabase connectivity.
- The user configured `.env` privately and selected Vercel region `dub1` to align with Supabase `eu-west-1`. The first Supabase connection attempt failed during host resolution because the URI authority was malformed; no connection was established and no migration was applied. Added validation that rejects malformed pooler URIs before connecting.
- Blocked before phase completion: correct the local pooler URI (percent-encode reserved password characters) before applying the migration and verifying the endpoints against Supabase. The URL must remain in the ignored `.env` file, never in chat.

## Delivery notes

- Commit and push completed phases. Do not claim deployment, live WebSocket, provider, or load-test success until actually verified.
- Keep this checklist current with implementation, test results, and any external blockers.
