# Krikbuzz Live handoff

## Current state

- Phase 7 is still in progress; Phase 8 must remain deferred until live acceptance passes.
- Chat/Ask fix was pushed in commits `4205672`, `94ab642`, `d684177`, and `628a4e3`. Gemini/Groq requests are bounded to 2 seconds each; Gemini retries exclude 429 so fallback is immediate; Ask uses keyword matching and database reads, not an LLM.
- Session/lock trace: chat authentication's user lookup is followed by `session.rollback()` before moderation. The former pre-moderation match-existence and rate-count queries were redundant because the route checks the rate under match/user locks before insertion; they have been removed. Poll/replay/commentary DB work uses context-managed sessions, each ending before socket idle/broadcast or an LLM request. Chat acquires its match/user locks only after moderation returns. A focused test asserts no DB connection is checked out when moderation begins.
- AI provider exhaustion remains fail-closed (HTTP 503) rather than accepting chat without moderation; the configured blocklist still rejects with HTTP 422 before provider calls.
- First production check after commit `4205672`, with eight WebSocket clients connected: score, run-rate, and top-scorer Ask requests each returned answers in 2.07–3.69 seconds. Normal chat exceeded the 5-second client deadline; blocklist still returned 422 in 2.44 seconds. The authoritative rate check already runs under the match/user locks before insertion, so redundant pre-moderation match-existence and rate-count queries were removed.
- After commit `94ab642` was reported Production/Ready, eight-WebSocket recheck returned the three Ask answers in 0.57–1.62 seconds and blocklist HTTP 422 in 1.24 seconds, but normal chat again exceeded 5 seconds. Sanitized Vercel logs showed Gemini HTTP 429 twice and a function timeout at 300 seconds, but no matching `/api/matches/demo/chat` request in the searched 30-minute window; they do not identify which request produced those provider/timeout lines.
- Added request-scoped timing logs for authenticated DB checkout and user lookup, post-moderation DB checkout, each chat match/user lock query, advancement, rate-limit queries, commit, chat moderation total, and each Gemini/Groq attempt. These logs avoid request text, tokens, and IDs.
- The exact 22:25:11 IST production request had DB checkout 3.0 ms and user lookup 6.8 ms, then Gemini returned 429. No Groq/moderation-complete/chat-DB timing appeared before the client timed out. This ruled out auth checkout for that request but left provider failover or later work unmeasured. Runtime inspection showed the Google SDK maps `HttpRetryOptions(attempts=1)` to one actual retry and retries 429 by default, honoring the long `Retry-After` before application failover. Gemini retry status is now overridden to 408 only; the SDK runtime config confirms 429 is excluded, so the application can immediately fall through to Groq.
- The user confirms Vercel Production is commit `89c74b2`/Ready. The public health endpoint returned HTTP 200.
- The latest 50-client run observed balls 6460–6473, zero missing deliveries, no sequence errors, and successful reconnect replay. The script reported max/p95 database-`created_at`-to-client latency of 13,475.60/9,361.08 ms. These are not reliable latency acceptance values because they subtract timestamps from different machines whose clocks were not established as aligned. Replay correctness was checked separately; replay latency was not measured.
- The user says Vercel dashboard times are IST (UTC+5:30) and the supplied logs belong to `89c74b2`. The supplied `list_matches` traceback still reports `QueuePool limit of size 1 overflow 0` even though this commit configures pool size 2. Record this as an unexplained runtime discrepancy; do not tune further.
- No one-clock end-to-end latency result or per-poll, per-query, and per-broadcast durations are available. The 1-second latency requirement is therefore unverified, not passed. Do not compare local, database, HTTP `Date`, request-ID, or dashboard wall-clock readings as if they shared a clock.

## Latest pushed changes and validation

- Bound each Postgres SQLAlchemy pool to two connections. WebSocket idle receive does not hold a `Session`; replay/poll operations use context-managed sessions. The one-connection experiment in `6468e90` produced `QueuePool limit of size 1` timeouts when the poller overlapped `/api/matches` or replay.
- Remove the unnecessary match-row lock from commentary reservation.
- Keep the single per-instance poller alive through transient SQLAlchemy errors using capped exponential backoff; log both wrapper and underlying error types. A failed initial replay uses retryable WebSocket close code 1013.
- Rotate server WebSockets after 270 seconds; the client reconnects with its latest ball sequence.
- Back off rate-limited AI providers per process, honor numeric `Retry-After`, and fall through to Groq immediately when Gemini returns 429.
- Preserve the WebSocket join-replay cursor fix from `3ab010d`.
- Commit `6468e90` was confirmed Production/Ready. Its one-connection pool caused `QueuePool limit of size 1 overflow 0` in `list_matches` and `list_balls`; commit `89c74b2` restores pool size 2 and passes the full 49-test suite. The latest supplied production trace still shows pool size 1.

## Local verification

- `python -m pytest -q`: 49 passed; one existing Starlette/httpx deprecation warning.
- Python compilation and `git diff --check`: passed.
- `npm run build` and `npm run lint`: passed.
- Production verification after pushing the Gemini 429 retry override: at 22:54:42 IST, eight WebSocket clients were connected. Ask (top scorer) returned HTTP 200 in 0.59 s; normal chat was accepted with HTTP 201 in 0.99 s, and its chat event was observed on a connected WebSocket. Test-fan login returned 200. Blocklist returned 422 in an earlier connected-socket run (1.24 s).
- Chat/Ask and AI focused tests pass (13 tests). Final full suite: 50 passed; one existing Starlette/httpx deprecation warning. Two earlier runs intermittently failed an unchanged 10-ms WebSocket lifetime test, which passed on isolated and final runs.

## Current verification requested

- User requested no further performance tuning. Keep the latency result and limitation above explicit.
- Live frontend and `/api/health` returned HTTP 200; health matched the exact `{"status":"ok"}` contract. Test-fan login returned HTTP 200 with role `fan`.
- A prediction first got HTTP 409 using a stale next-over target; after a short-cursor replay, a new prediction was accepted with HTTP 201 for target innings 1, over 2.
- A neutral chat moderation request timed out after 45.45 seconds. A blocklist test phrase was rejected with HTTP 422 in 0.41 seconds. The timed-out chat write was not retried because it may have committed despite the client timeout.
- Ask (`What is the score?`) timed out after 75.14 seconds without an answer. AI-backed chat moderation and Ask are therefore not verified healthy; prior logs also showed Ask reaching the Vercel 300-second timeout.
- Credentials and Bearer tokens were read from local `.env` and were not printed or shared.
- Any future trustworthy latency work requires a single-clock measurement, explicit separation of replay and live delivery, and poll/database-query/broadcast duration logging. The present raw metric does not satisfy the 1-second acceptance requirement.
