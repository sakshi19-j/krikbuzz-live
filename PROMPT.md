You are building my hackathon project "Krikbuzz Live" from start to finish.
First save this whole message to PROMPT.md and keep a checklist in PROGRESS.md.

HOW TO WORK
- Check for Git, Python 3.12+ and Node 22. Install what is missing, asking before system-wide installs.
- Work phase by phase. After each: run it, test it, fix errors, update PROGRESS.md, commit and push.
- When you need me (GitHub/Vercel login, database URL, API keys), STOP, give exact click-by-click steps and wait. Have me type secrets into .env or Vercel myself, never into chat. Never commit or print secrets.
- Check current official docs for Vercel Python, Vercel WebSockets, Gemini and Groq before using them.
- Never claim something works unless you ran it. Explain each phase to me in simple words.

STACK
FastAPI (Python), React + Vite, Supabase Postgres (pooler connection), Gemini API with Groq fallback, one Vercel Hobby project for frontend and backend, function and database in nearby regions, maxDuration 300.

CONTRACT (keep exactly)
GET /api/health -> {"status":"ok"}
POST /api/auth/signup {email,password,name}, POST /api/auth/login {email,password} -> {token,user}; Bearer auth
GET /api/matches
GET /api/matches/{id}/balls?since=<seq> -> {"balls":[...]}
WebSocket /ws?matchId=<id>&since=<seq>; each ball is JSON with "type":"ball" and increasing integer "seq"
POST /api/matches/{id}/predictions {innings,over,bucket}; bucket "0-5", "6-10" or "11+"
GET /api/matches/{id}/leaderboard
POST /api/matches/{id}/chat {text}
POST /api/matches/{id}/ask {question} -> {"answer":"..."}
POST /api/matches/{id}/simulate (admin only)

VERCEL DESIGN (no reliance on background processes or shared memory between instances)
- Demo match id "demo": seeded, repeatable T20, loops forever, one ball every 2.5s.
- advance() works out from the clock which balls are due and inserts them idempotently under a database lock. Backfill after idle time is capped, with no duplicate or missing seq.
- Each instance with open sockets runs ONE poller (about every 300ms) that calls advance(), reads new balls and chat, and broadcasts to its sockets.
- On connect send all balls with seq > since in order, then live ones, no gaps or duplicates.
- Client reconnects automatically (Vercel closes sockets at 300s) with its last seq.
- Keep only the last 20 match loops and document it.

FEATURES
1. Roles fan and admin enforced on server; signup is always fan; hashed passwords; seeded admin and test fan.
2. Scoreboard: runs, wickets, overs (legal balls only), run rate; wides, no-balls, strike rotation correct.
3. Predictions for the next over, locked at its first delivery, one per fan per over per loop, 10 points exact, 3 adjacent, scored once, live leaderboard.
4. Chat: max 5 messages per 10s per user (429, enforced in database); blocklist plus AI moderation with timeout; abuse returns 422.
5. AI commentary: template line per ball immediately; AI lines for the seeded match generated once in batches from ball data only, cached and reused. Never blocks the feed.
6. Ask the match: the LLM only classifies the question into a fixed list of intents; code reads the database and writes every number; unsupported questions are refused.
7. Mobile-first UI with loading, empty, error and reconnecting states, keyboard and screen-reader basics.

QUALITY AND DELIVERY
- pytest unit and contract tests for scoring, locking, auth, replay.
- scripts/loadtest.py: 50 WebSocket clients against a given URL, every ball within 1s, plus reconnect replay. Run it against the live link and report real numbers.
- Deploy to Vercel, verify WebSockets on the live link; if they fail, show me the error and options.
- README.md (setup, .env.example, test logins, honest feature status, AI usage log) and ARCHITECTURE.md (diagram, data model, trade-offs, what breaks at 100,000 fans).
- Only after all pass: PWA offline scorecard and voice Ask.

Start with phase 0 (checks and plan) now.
