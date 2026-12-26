# Krikbuzz Live handoff

## Current state

- Phase 7 is still in progress; Phase 8 must remain deferred until live acceptance passes.
- Vercel reports commit `3ab010d` as Production/Ready. The public health endpoint returned HTTP 200.
- The latest valid 50-client run observed balls 4942–4954, zero missing deliveries, no sequence errors, and successful reconnect replay. Max insertion-to-client latency was 2,492.92 ms and p95 was 2,290.10 ms, exceeding the required 1,000 ms limit. An intervening 30-second run observed no new balls.
- The supplied Vercel traceback identifies `psycopg.errors.QueryCanceled`: Postgres canceled a statement waiting for a tuple lock in `matches`. Logs also report SQLAlchemy pool timeouts, WebSocket poll/replay failures, a 300-second function timeout, and Gemini HTTP 429. The traceback shows the old `FOR UPDATE` leaderboard query, unlike current source; recheck deployment/log correlation after the next push.

## Latest pushed changes and validation

- Bound each Postgres SQLAlchemy pool to two connections. WebSocket idle receive does not hold a `Session`; replay/poll operations use context-managed sessions. The one-connection experiment in `6468e90` produced `QueuePool limit of size 1` timeouts when the poller overlapped `/api/matches` or replay.
- Remove the unnecessary match-row lock from commentary reservation.
- Keep the single per-instance poller alive through transient SQLAlchemy errors using capped exponential backoff; log both wrapper and underlying error types. A failed initial replay uses retryable WebSocket close code 1013.
- Rotate server WebSockets after 270 seconds; the client reconnects with its latest ball sequence.
- Back off rate-limited AI providers per process, honor numeric `Retry-After`, and fall through to Groq immediately when Gemini returns 429.
- Preserve the WebSocket join-replay cursor fix from `3ab010d`.
- Commit `6468e90` is deployed as Production/Ready. Its one-connection pool caused `QueuePool limit of size 1 overflow 0` in `list_matches` and `list_balls`; current local source restores pool size 2. The correction passes the full 49-test suite but is not yet pushed.

## Local verification

- `python -m pytest -q`: 49 passed; one existing Starlette/httpx deprecation warning.
- Python compilation and `git diff --check`: passed.
- `npm run build` and `npm run lint`: passed.

## Next steps

1. Push the corrective two-connection pool change.
2. Wait for Vercel and confirm the new Production deployment commit.
3. Rerun `python scripts\loadtest.py https://krikbuzz-live-ten-sepia.vercel.app` with its default 50 clients and 1,000 ms threshold.
4. Do not claim acceptance until balls arrive, there are zero gaps/missing deliveries, reconnect replay succeeds, and max latency is at or below 1,000 ms.
5. Recheck Gemini-to-Groq behavior and Ask latency on the deployed version. Start Phase 8 only after all earlier acceptance checks pass.
