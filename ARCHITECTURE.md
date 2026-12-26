# Architecture

## Request and live-feed flow

```mermaid
flowchart LR
    Browser[React + Vite browser]
    Vercel[Vercel Services<br/>single project]
    API[FastAPI function<br/>per-instance live manager]
    DB[(Supabase Postgres<br/>pooler)]
    Gemini[Gemini Interactions API]
    Groq[Groq API]

    Browser -->|REST /api/*| Vercel
    Browser <-->|WebSocket /ws| Vercel
    Vercel -->|API and WebSocket routes| API
    Vercel -->|other paths| Browser
    API <-->|transactions, replay, chat, scores| DB
    API -->|moderation, intent, commentary| Gemini
    API -->|fallback| Groq
```

`vercel.json` pins the Vercel function region to `dub1`, near the selected Supabase region, and sets the Python function duration to 300 seconds. Each WebSocket is closed by the app at 270 seconds so the client can reconnect with its last sequence before Vercel's function deadline.

## Match advancement and replay

- Postgres is the source of truth. No ball cursor, lock, or broadcast state is shared between Vercel instances.
- `advance_locked()` computes the deliveries due from `started_at` and inserts increasing sequence numbers within a transaction holding the match row lock. On Postgres, `advance_if_due()` first checks the clock without a row lock and obtains a transaction-scoped advisory try-lock before advancing. A busy poller skips the lock and reads committed events; it catches up on the next poll. This avoids queuing every Vercel instance on the hot match row while keeping advancement serialized. `(match_id, seq)` is the ball primary key.
- One in-process `LiveMatchManager` poll task services that instance's connected matches about every 300 ms. It calls `poll_match()`, which advances only when a delivery is due and reads balls, chat, and cached AI commentary before broadcasting to that instance's sockets. Transient SQLAlchemy errors are logged and retried with bounded exponential backoff; connected sockets stay open. An initial replay failure closes only the new socket with a retryable status.
- Database work uses short-lived context-managed sessions. The WebSocket receive/idle loop holds no SQLAlchemy `Session`; sessions close before broadcasting or awaiting more client input. Each serverless instance has a small two-connection SQLAlchemy pool for the Supabase transaction pooler: one poller operation can overlap one normal request without multiplying unbounded overflow connections.
- A new socket replays all retained balls with `seq > since` in sequence order before joining live broadcasts. The client ignores duplicates, repairs a detected ball gap from the REST replay endpoint, responds to retention resets, and reconnects with its last sequence.
- Catch-up after idle time is capped at 120 deliveries per `advance_locked()` call. Repeated calls continue catch-up; there is no unbounded single transaction.
- `created_at` on each ball records database insertion time and is included in ball responses for delivery-latency measurement. It is not the scheduled due time for a ball inserted during catch-up.
- The load-test script currently subtracts this database timestamp from the client machine's wall-clock receive time. Since these are clocks on different machines, its reported insertion-to-client values are not trustworthy unless clock alignment is independently established. It filters the initial sequence snapshot out of live-arrival metrics and checks reconnect replay separately for correctness, but does not measure replay latency. No single-clock end-to-end metric or per-poll, per-query, and per-broadcast durations are currently available.

## Data model

| Table | Purpose |
| --- | --- |
| `users` | Normalized email, Argon2 password hash, fan/admin role, and creation time. Public signup can only create fans. |
| `matches` | Match metadata, loop number, clock start, ball/chat sequence cursors, and cached-commentary cursor. The `demo` match is seeded. |
| `balls` | Match sequence, loop/innings/over, delivery outcome, template/AI commentary, AI claim/retry metadata, and creation time. |
| `predictions` | One prediction per fan, match, loop, innings, and over; points and scoring time are written once an over completes. |
| `chat_messages` | Ordered chat events, loop number, user and text. User-row locking serializes the five-message-per-ten-second limit. |

Ball, chat, and prediction rows older than the current loop and the preceding 19 loops are deleted during advancement. Only the **latest 20 loops per match** are retained. A reconnect cursor older than the retained ball range receives a `reset` event and then the retained replay.

## Feature decisions

- **Scoring:** runs include bat and extra runs. Wides/no-balls do not count as legal balls; strike rotation comes from completed runs and odd totals. Run rate uses legal balls only.
- **Predictions:** accepted for the next over before its first delivery; one fan entry per over per loop. Exact bucket scores 10 points, an adjacent bucket 3, and all others 0. The score transaction only processes predictions whose points are still `NULL`.
- **Chat:** the blocklist runs before the AI provider. Provider moderation failure is fail-closed. A database user-row lock and database time enforce the message rate limit across instances.
- **AI commentary:** template commentary is stored with the ball immediately. AI commentary uses locked, expiring claims and persisted results so workers can retry after a crash without blocking delivery. Provider execution itself cannot be made transactionally exactly-once across a process crash.
- **Ask:** the LLM is an intent classifier, not a source of match facts. The backend computes numeric results from database rows and refuses unsupported intents.
- **Credentials:** Bearer tokens are held in client memory, not browser persistent storage. Passwords are Argon2 hashes; secrets are provided through environment variables.

## Trade-offs and 100,000-fan limits

This is a small-demo architecture, not a 100,000-concurrent-fan deployment design:

1. Each Vercel instance with sockets polls Postgres and broadcasts only to its own in-memory socket set. Autoscaling multiplies database polling; there is no shared pub/sub broker to fan one poll result across instances.
2. WebSocket connections consume function capacity and rotate at 270 seconds; reconnect/replay handles this, but a large reconnect wave can amplify database reads.
3. Prediction and chat mutations still serialize on the match row, which can become hot under a write burst. Polling uses a non-blocking transaction-scoped lock for due deliveries, but database reads still scale with the number of Vercel instances. Two-connection pools are configured to allow a poller and one request to overlap; transient poll failures back off and retry. The user confirms Production is `89c74b2`/Ready and says the supplied logs are from that deployment, but a `list_matches` traceback still reports a one-connection pool. The latest 50-client run had no sequence gaps and reconnect replay passed; its reported max/p95 values (13,475.60/9,361.08 ms) use database and client wall clocks and therefore are not reliable latency acceptance measurements. A one-clock measurement and per-poll, per-query, and per-broadcast timings have not been collected.
4. Chat writes and moderation-provider calls add per-message database and external-service work. AI provider rate limits, latency, and cost are not sized for viral traffic.
5. Leaderboard aggregation is database-backed and periodically refreshed by clients; very high read volume would need caching/materialized aggregates.

Before targeting 100,000 fans, load-test the deployed topology and move live fan-out to a managed WebSocket/pub-sub service or durable event broker; shard feed workers by match; cache score/leaderboard snapshots; control reconnect bursts; use a globally coordinated chat limiter; and size Postgres/pooler connections against actual per-instance scaling. These are follow-on trade-offs, not features currently implemented.
