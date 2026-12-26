# Krikbuzz Live

A real-time, production-oriented cricket match centre built with **FastAPI**, **PostgreSQL**, **Redis**, **WebSockets**, **Gemini AI**, and a dual-theme **Next.js 15** frontend.

Features include JWT + HttpOnly cookie authentication with fan/admin roles, an auto-starting Redis-locked ball simulator, transactional scoring & outbox relays, replayable multi-instance WebSockets (verified < 1s across 50 concurrent clients), over-by-over predictions & live leaderboard, distributed rate-limited & AI-moderated fan chat, grounded **Ask the Match** Q&A, selective budget-managed **AI commentary**, optional **CricAPI** live international scores with strict free-tier quota guardrails, and all bonus features (**Wicket Push Notifications**, **Offline Scorecard PWA**, **Voice Ask the Match**, and **AI Innings Summaries**).

- Original assessment: [docs/assessment_requirements.md](./docs/assessment_requirements.md)
- API contracts summary: [docs/architecture.md](./docs/architecture.md)
- Engineering documentation (diagrams, ER schema, security audit, benchmark & deployment): [docs/engineering.md](./docs/engineering.md)

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Project Layout](#project-layout)
3. [Prerequisites](#prerequisites)
4. [Quick Start (Local Development)](#quick-start-local-development)
5. [Environment Variables Reference](#environment-variables-reference)
6. [Database Schema & Migrations](#database-schema--migrations)
7. [Authentication & Admin Provisioning](#authentication--admin-provisioning)
8. [Live Ball Simulator & Auto-Start](#live-ball-simulator--auto-start)
9. [Real-Time WebSocket Protocol](#real-time-websocket-protocol)
10. [Complete REST API Contract](#complete-rest-api-contract)
11. [Predictions & Leaderboard Rules](#predictions--leaderboard-rules)
12. [Fan Chat, Rate Limiting & AI Moderation](#fan-chat-rate-limiting--ai-moderation)
13. [AI Architecture, Hallucination Guardrails & Quota Planning](#ai-architecture-hallucination-guardrails--quota-planning)
14. [Real-World Cricket Feed (CricAPI Free-Tier Integration)](#real-world-cricket-feed-cricapi-free-tier-integration)
15. [Frontend Features & Design System](#frontend-features--design-system)
16. [Bonus Features](#bonus-features)
17. [Testing & Verification](#testing--verification)
18. [Performance Benchmark (50 Concurrent Clients)](#performance-benchmark-50-concurrent-clients)
19. [Security Summary](#security-summary)
20. [Deployment Checklist](#deployment-checklist)
21. [Known Limitations](#known-limitations)

---

## Architecture Overview

```text
Next.js 15 Frontend (Light/Dark, TypeScript, Tailwind, TanStack Query, Zustand)
   │  REST (HttpOnly Cookie / Bearer JWT)       ▲  WS /ws?matchId={id}&since={seq}
   ▼                                            │
FastAPI Modular Monolith (Uvicorn) ─────────────┤
   ├── Auth (Argon2 + HS256 JWT + HttpOnly)     ├── ConnectionManager (128-ball cache)
   ├── Matches, Balls, Predictions, Leaderboard ├── RedisEventSubscriber (Pub/Sub)
   ├── Chat (Sanitize → 5/10s Redis → AI Mod)   ├── Outbox Relays (Ball + Leaderboard)
   ├── Ask the Match (SQL Facts + Validator)    ├── CommentaryWorker (SKIP LOCKED)
   ├── Admin Simulate (Shared Redis Lock)       ├── Auto-Simulator (SIMULATOR_AUTO_START)
   ├── Live Cricket Feed (CricAPI Cached)       └── Wicket Push Notifier (Deduped)
   │
   ├──► PostgreSQL (Authoritative source of truth, transactional outbox, jobs)
   ├──► Redis (Pub/Sub fan-out, leader locks, rate limits, API/AI caches & budgets)
   ├──► Gemini API (Backend-only SecretStr, provider-neutral AIProvider)
   └──► CricAPI (Optional backend-only /cricScore feed, 80/100 safe daily cap)
```

---

## Project Layout

```text
krikbuzz-live/
  backend/
    alembic/versions/          # Database schema migrations
    app/
      core/                    # config.py, database.py, security.py, exceptions.py
      dependencies/            # auth.py (Bearer + HttpOnly cookie), database.py
      models/                  # SQLAlchemy 2 ORM models
      realtime/                # manager.py, redis_transport.py
      repositories/            # realtime.py, users.py
      routers/                 # auth.py, matches.py, live_cricket.py, websockets.py
      schemas/                 # Pydantic request/response & WS event contracts
      services/
        ai/                    # base_provider.py, gemini_provider.py, budget.py,
                               # commentary_service.py, match_qa_service.py,
                               # moderation_service.py, innings_summary_service.py, prompts.py
        auth.py, matches.py, scoring.py, predictions.py,
        simulator_control.py, notifications.py, live_cricket.py
      simulator/               # delivery_engine.py, engine.py, lock.py, teams.py
      tests/                   # 90+ automated unit, integration, contract, E2E & bonus tests
      cli.py                   # Interactive admin promotion CLI
      main.py                  # FastAPI entrypoint & lifespan background workers
    .env.example
    pyproject.toml
    requirements.txt
  frontend/
    app/                       # /, /login, /signup, /matches/[id], layout, globals, providers
    components/                # AppHeader, ThemeToggle, MatchHeader, LiveScoreboard,
                               # RecentDeliveries, BallCommentaryFeed, PredictionPanel,
                               # LeaderboardTable, FanChatPanel, AskMatchPanel,
                               # InningsSummaryCard, RealMatchesSection, WicketNotificationToggle,
                               # ConnectionStatus, MatchCard, ServiceWorkerRegistrar
    hooks/                     # useMatchWebSocket.ts
    lib/                       # config.ts, types.ts, api.ts, offlineScorecard.ts
    stores/                    # authStore.ts (non-sensitive profile metadata only)
    public/                    # manifest.webmanifest, sw.js, icons/icon.svg
    .env.example
    package.json
  load-tests/
    locustfile.py              # Locust 50-client WebSocket scenario
    benchmark_ws.py            # Self-contained 50-client latency & replay benchmark
    README.md
  docs/
    architecture.md
    assessment_requirements.md
    engineering.md
    implementation-plan.md
  docker-compose.yml           # PostgreSQL (host 5434) + Redis (host 6380)
  .env.example
```

---

## Prerequisites

- **Python** 3.12+
- **Node.js** 20.9+ and **npm**
- **Docker Desktop** with Docker Compose

---

## Quick Start (Local Development)

Run each step in a **separate PowerShell window**:

### 1. Start PostgreSQL and Redis

```powershell
cd d:\acciojob_assign\krikbuzz-live
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d
docker compose ps
```

Docker Compose exposes:
- **PostgreSQL:** `localhost:5434` (container port `5432`)
- **Redis:** `localhost:6380` (container port `6379`)

> `.env.example` contains local development defaults only. Replace all secrets before any shared or production deployment.

### 2. Generate a strong `JWT_SECRET` (required, ≥ 32 bytes)

```powershell
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
[Convert]::ToBase64String($bytes)
```

Paste the printed value into `.env` as `JWT_SECRET=<value>`.

### 3. Start the Backend API (includes Auto-Simulator & AI Worker)

```powershell
cd d:\acciojob_assign\krikbuzz-live\backend
.\.venv\Scripts\Activate.ps1
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

If creating the virtual environment for the first time:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

- Health check: `http://localhost:8000/api/health` → `{"status":"ok"}`
- Swagger UI: `http://localhost:8000/docs`
- Match API: `http://localhost:8000/api/matches`

Because `SIMULATOR_AUTO_START=true` by default, live deliveries automatically begin arriving for the `demo` match under the distributed Redis leader lock — no second simulator terminal is required. (If you prefer to run it separately, set `SIMULATOR_AUTO_START=false` and run `python -m app.simulator.engine`.)

### 4. Start the Frontend

```powershell
cd d:\acciojob_assign\krikbuzz-live\frontend
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm install
npm run dev
```

- Match List (real CricAPI + simulated match): `http://localhost:3000`
- Live Demo Match Centre: `http://localhost:3000/matches/demo`

---

## Environment Variables Reference

### Backend / Root `.env`

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://...@localhost:5434/krikbuzz` | Async PostgreSQL connection string |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `10` | SQLAlchemy connection pool sizing |
| `REDIS_URL` | `redis://localhost:6380/0` | Redis Pub/Sub, locks, rate limits & caches |
| `JWT_SECRET` | *(required, ≥ 32 bytes)* | HS256 signing key (`SecretStr`) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | JWT expiry duration |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed browser & WS origins |
| `AUTH_COOKIE_NAME` | `krikbuzz_access_token` | HttpOnly auth cookie name |
| `AUTH_COOKIE_SECURE` | `false` (`true` in prod) | Enforce HTTPS-only cookie transmission |
| `AUTH_COOKIE_SAMESITE` | `lax` | Cookie SameSite policy |
| `SIMULATOR_AUTO_START` | `true` | Auto-run demo simulator inside API lifespan |
| `SIMULATOR_INTERVAL_SECONDS` | `2` | Seconds between simulated deliveries (`0 < x ≤ 3`) |
| `SIMULATOR_LOCK_TTL_SECONDS` | `15` | Redis leader-lock lease TTL |
| `SIMULATOR_MAX_OVERS` | `20` | Overs per simulated innings |
| `WEBSOCKET_OUTBOUND_QUEUE_SIZE` | `256` | Bounded per-client queue capacity |
| `WEBSOCKET_HEARTBEAT_SECONDS` | `20` | Ping interval (`2×` without pong closes `1001`) |
| `WEBSOCKET_CATCHUP_SECONDS` | `0.25` | Periodic DB catch-up fallback interval |
| `OUTBOX_POLL_INTERVAL_SECONDS` | `0.1` | Ball & leaderboard outbox relay poll interval |
| `OUTBOX_LOCK_TTL_SECONDS` | `15` | Relay leader-lock TTL |
| `CHAT_RATE_LIMIT_MAX_MESSAGES` | `5` | Max chat messages per user per window |
| `CHAT_RATE_LIMIT_WINDOW_SECONDS` | `10` | Rolling sliding window in seconds |
| `AI_PROVIDER` | `gemini` | Active AI backend (`groq`/`openrouter` stubbed) |
| `GEMINI_API_KEY` | *(optional)* | Backend-only Gemini API key (`SecretStr`) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Supported Gemini model identifier |
| `AI_TIMEOUT_SECONDS` | `8` | Per-request AI provider timeout |
| `AI_MAX_RETRIES` | `1` | Retry limit for transient non-429 errors |
| `AI_RETRY_BACKOFF_SECONDS` | `0.2` | Base backoff between retries |
| `AI_RATE_LIMIT_COOLDOWN_SECONDS` | `60` | Base cooldown after first HTTP `429` |
| `AI_RATE_LIMIT_MAX_COOLDOWN_SECONDS` | `1800` | Maximum escalated cooldown (30 min) |
| `AI_DAILY_BUDGET` | `100` | Total safe daily AI calls (Redis-persisted) |
| `AI_COMMENTARY_DAILY_BUDGET` | `60` | Commentary cap (reserves 40/day for interactive AI) |
| `AI_COMMENTARY_MIN_INTERVAL_SECONDS` | `15` | Min seconds between AI commentary calls (max 4/min) |
| `AI_COMMENTARY_ONLY_KEY_EVENTS` | `true` | Call Gemini only for wickets, fours, and sixes |
| `AI_COMMENTARY_CONCURRENCY` | `1` | Max concurrent background commentary jobs |
| `AI_COMMENTARY_POLL_SECONDS` | `0.5` | Commentary worker poll interval |
| `AI_COMMENTARY_WORKER_ENABLED` | `true` | Toggle background commentary worker |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` | *(optional)* | Web Push keys for external wicket notifications |
| `VAPID_SUBJECT` | `mailto:admin@krikbuzz.local` | VAPID contact claim |
| `CRICKET_API_KEY` | *(optional)* | Backend-only CricAPI (`cricapi.com`) key |
| `CRICKET_API_BASE_URL` | `https://api.cricapi.com/v1` | CricAPI REST base URL |
| `CRICKET_API_DAILY_LIMIT` | `80` | Safe daily cap (keeps 20/100 free hits spare) |
| `CRICKET_API_CACHE_TTL_SECONDS` | `120` | Auto-refresh interval on normal reads |
| `CRICKET_API_SYNC_COOLDOWN_SECONDS` | `60` | Cooldown between manual **Sync Live** clicks |
| `CRICKET_API_AUTO_POLL` | `false` | Optional background CricAPI poller |

### Frontend (`frontend/.env.local`)

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_WS_URL=ws://localhost:8000
```

> **Never** place `GEMINI_API_KEY`, `JWT_SECRET`, `CRICKET_API_KEY`, or `VAPID_PRIVATE_KEY` in `NEXT_PUBLIC_*` variables.

---

## Database Schema & Migrations

Core PostgreSQL tables managed by Alembic (`alembic upgrade head`):

- `users` — accounts with `fan`/`admin` check constraint and unique email.
- `matches` — UUID primary key, unique string `slug` (`demo`), current innings/cycle, and row-locked `last_ball_seq`.
- `innings` — batting/bowling team state, striker/non-striker/next-batter indices for restart continuity.
- `balls` — immutable deliveries with `UNIQUE(match_id, seq)`, check constraints (`ball_number BETWEEN 1 AND 6`, `total_runs = batter_runs + extras`, nonnegative values).
- `ball_outbox` — transactional outbox committed alongside each ball (`UNIQUE(match_id, seq)`).
- `predictions` — `UNIQUE(user_id, match_id, innings_id, over_number)`, bucket check (`0-5`, `6-10`, `11+`), points.
- `over_results` — idempotent settlement ledger (`UNIQUE(innings_id, over_number)`).
- `leaderboard_outbox` — full ranked snapshot committed atomically when points change.
- `chat_messages` — fan chat messages with moderation status check (`pending`, `approved`, `blocked`).
- `commentary_jobs` — durable async queue (`UNIQUE(ball_id)`) tracking `status`, `attempts`, `source`, and `last_error`.
- `push_subscriptions` — wicket notification endpoints (`UNIQUE(match_id, endpoint)`) with atomic `last_notified_seq` deduplication.
- `innings_summaries` — verified 3-highlight innings summaries (`UNIQUE(innings_id)`).

---

## Authentication & Admin Provisioning

- Passwords are hashed with **Argon2** (`pwdlib`).
- Access tokens are **HS256 JWTs** requiring `sub`, `role`, `iat`, and `exp`, verified against the live PostgreSQL user & role on every protected request.
- Browsers authenticate via **`HttpOnly; SameSite=Lax` cookie** (`krikbuzz_access_token`) — JWTs are **never stored in `localStorage`**.
- API clients may also pass `Authorization: Bearer <token>`.
- Public signup **always creates a `fan`** (unknown fields such as `role` are rejected with `422`).

### Promote a User to Admin

Sign up normally first, then run from `backend/`:

```powershell
python -m app.cli promote-admin --email admin@example.com
```

Confirm the email when prompted, then log in again to receive a token reflecting the `admin` role.

---

## Live Ball Simulator & Auto-Start

- **Default:** `SIMULATOR_AUTO_START=true` runs the simulator automatically inside FastAPI's lifespan under the Redis leader lock `krikbuzz:simulator:demo:leader`.
- **Single-leader guarantee:** Multiple API workers or a separate `python -m app.simulator.engine` process safely detect the existing lock and never produce duplicate balls.
- **Persistence:** Restarting the server or simulator never resets `demo`; sequences continue monotonically across innings and 2-innings cycles.
- **Admin endpoint (`POST /api/matches/{id}/simulate`):** Admin-only (`401` unauth, `403` fan, `404` missing, `409` already running, `422` invalid/unknown fields like `seq`). Supports optional `{"action": "step" | "start" | "stop" | "status"}`.

```powershell
$headers = @{ Authorization = "Bearer YOUR_ADMIN_JWT_TOKEN" }
Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8000/api/matches/demo/simulate" `
  -Headers $headers -ContentType "application/json" -Body '{"action":"step"}'
```

---

## Real-Time WebSocket Protocol

Connect to: `ws://localhost:8000/ws?matchId=demo&since=0`

- Browser handshakes must send an `Origin` header present in `CORS_ORIGINS` (disallowed origins are rejected before accept with HTTP `403`).
- Registers client before reading the PostgreSQL high-water mark so zero balls are lost during replay/live handoff.
- Serves live contiguous balls from a bounded in-memory committed ball cache (128 balls/match), falling back to PostgreSQL for initial catch-up, cache misses, and gap recovery.
- Heartbeat `ping` frames expect `{"type":"pong"}`.

### Frame Schemas

- `ready`: `{"type":"ready","seq":12}`
- `ping`: `{"type":"ping","timestamp":1234.5}`
- `ball`: `{"type":"ball","seq":13,"matchId":"demo","innings":1,"over":3,"ball":1,"runs":4,"wicket":false,"timestamp":"2026-12-26T...Z"}`
- `leaderboard`: `{"type":"leaderboard","eventId":"...","matchId":"demo","seq":18,"leaderboard":[...]}`
- `commentary`: `{"type":"commentary","eventId":"...","matchId":"demo","ballId":"...","seq":13,"innings":1,"over":3,"ball":1,"commentary":"...","source":"ai","timestamp":"..."}`
- `chat` (match-isolated, approved only): `{"type":"chat","message":{"id":"...","user_id":"...","name":"...","text":"...","created_at":"..."}}`

Close codes: `1001` heartbeat timeout · `1003` invalid control frame · `1008` unknown match or invalid `since` · `1011` gap error · `1013` outbound buffer overflow (reconnect from last processed `seq`).

---

## Complete REST API Contract

| Method & Path | Auth | Notes |
|---|---|---|
| `GET /api/health` | Public | Returns `{"status":"ok"}` |
| `POST /api/auth/signup` | Public | `{email, password, name}` → `{token, user}` + HttpOnly cookie (`409` duplicate) |
| `POST /api/auth/login` | Public | `{email, password}` → `{token, user}` + HttpOnly cookie (`401` invalid) |
| `POST /api/auth/logout` | Public | Clears HttpOnly auth cookie |
| `GET /api/auth/me` | JWT / Cookie | Current authenticated user profile |
| `GET /api/matches` | Public | Match list including `demo` and live scorecard |
| `GET /api/matches/{id}/balls?since={seq}&limit={n}` | Public | `{"balls":[...]}` (`seq > since`, ascending, optional cursor pagination) |
| `POST /api/matches/{id}/predictions` | Fan JWT / Cookie | `{innings, over, bucket}` (`0-5`, `6-10`, `11+`); `403` admin, `409` locked/dup |
| `GET /api/matches/{id}/predictions/me` | JWT / Cookie | Current user's predictions & points for the active cycle |
| `GET /api/matches/{id}/leaderboard` | Public | Deterministic ranked array |
| `POST /api/matches/{id}/chat` | JWT / Cookie | `{text}` → `201` approved, `422` blocked/invalid, `429` rate limit, `503` mod down |
| `GET /api/matches/{id}/chat?limit={n}` | Public | Recent approved chat messages |
| `POST /api/matches/{id}/ask` | JWT / Cookie | `{question}` → `{"answer":"..."}` (strictly grounded) |
| `POST /api/matches/{id}/simulate` | Admin JWT / Cookie | Optional `{action}` (`step`/`start`/`stop`/`status`) |
| `GET /api/matches/{id}/push/vapid-public-key` | Public | VAPID public key for Web Push |
| `POST /api/matches/{id}/push/subscribe` | Public | Register wicket push subscription |
| `DELETE /api/matches/{id}/push/subscribe` | Public | Remove wicket push subscription |
| `GET /api/matches/{id}/summaries` | Public | Completed innings summaries |
| `POST /api/matches/{id}/summaries` | Public | Idempotently generate/persist completed innings summaries |
| `GET /api/live-cricket/matches` | Public | Cached CricAPI live/upcoming matches (auto-refreshes after TTL) |
| `POST /api/live-cricket/sync` | Public | Cooldown + daily-cap protected refresh (`1` hit max) |
| `GET /api/live-cricket/quota` | Public | Daily CricAPI hit counter (`0` hits) |

---

## Predictions & Leaderboard Rules

- Only `fan` accounts can submit (`admin` receives `403`).
- One prediction per fan/match/innings/over in the active cycle.
- **Race-safe lock:** Both prediction creation and delivery insertion lock the same `matches` row; the first delivery of an over immediately closes that over (`409 Conflict`).
- **Scoring (all extras included):** Exact bucket = **10 pts** · Adjacent bucket = **3 pts** · Otherwise = **0 pts**.
- **Ranking:** Total points desc → exact predictions desc → user UUID asc.
- Settlement commits `over_results`, point updates, and `leaderboard_outbox` atomically, broadcasting a live WebSocket snapshot.

---

## Fan Chat, Rate Limiting & AI Moderation

Order of execution on `POST /api/matches/{id}/chat`:
1. Auth check (`401`).
2. Match existence check (`404`).
3. Input validation & sanitization (strips control chars & HTML tags; blank/tag-only → `422`).
4. Distributed Redis Lua sliding-window rate limit (**5 messages / 10s per user** → `429`; falls back to in-memory window if Redis is down).
5. AI moderation for `abuse`, `harassment`, `threats`, and `hate_speech` in strict JSON mode.
   - Disallowed → `422` (never persisted or broadcast).
   - Provider error/timeout/malformed JSON → **fail-closed `503`** (never persisted or broadcast).
6. Persist approved message (`201`) and publish match-isolated `chat` event to `match:{id}:chat`.

---

## AI Architecture, Hallucination Guardrails & Quota Planning

- **Provider abstraction (`services/ai/base_provider.py`):** Only `gemini_provider.py` imports `google-genai` (verified by unit test). Future providers (`groq`, `openrouter`) plug cleanly behind `AIProvider`.
- **AI Commentary (`commentary_service.py`):**
  - Strictly single-ball input (`BallCommentaryInput`, `extra="forbid"`).
  - Enqueued inside the DB delivery transaction (`commentary_jobs`) with **zero external AI calls** in the scoring path.
  - Background `CommentaryWorker` claims rows with `FOR UPDATE SKIP LOCKED`, validates every numeric claim, and publishes a separate `commentary` WebSocket event.
  - Deterministic fallback ensures balls are never blocked or lost.
- **Ask the Match (`match_qa_service.py`):**
  - Deterministic classifier covering 9 supported categories (`top_scorer`, `most_wickets`, `batter_runs`, `current_score`, `current_run_rate`, `wickets_fallen`, `previous_over`, `latest_ball`, `current_bowler`).
  - Predefined parameterized SQLAlchemy queries only (zero LLM-generated SQL).
  - Numeric validator rejects any number not present in the verified DB facts.
  - Refuses unsupported/empty/hallucinated/failed queries with: `"I don't have enough verified match data to answer that question."`
- **Smart Quota Manager (`services/ai/budget.py`):**
  - **Selective AI commentary:** Calls Gemini only on wickets, fours, and sixes (~75% fewer calls); routine deliveries use instant deterministic text.
  - **RPM pacing:** Minimum `15s` between AI commentary calls (max 4/min).
  - **Daily budget reservation:** Redis-persisted counters cap commentary at `60/day` and total usage at `100/day`, keeping `40/day` reserved for **Ask the Match**, **Chat Moderation**, and **Innings Summaries**.
  - **Escalating exponential backoff on `429`:** `60s → 180s → 540s → 1800s` max (no retry storm, no log spam); resets immediately on first success.

---

## Real-World Cricket Feed (CricAPI Free-Tier Integration)

Displays live international matches (e.g., **India vs Sri Lanka**) above the Simulated Match Centre on `/`, using `api.cricapi.com/v1/cricScore`:

- **1 hit fetches all matches** (never wastes paginated `currentMatches` calls).
- **Redis cache** serves all page loads/refreshes inside `CRICKET_API_CACHE_TTL_SECONDS` (120s) with **0 hits**.
- **Auto-refreshes once TTL expires** on normal reads while respecting `CRICKET_API_DAILY_LIMIT` (default `80/100`).
- **Manual Sync cooldown** (`60s`) prevents accidental click spam.
- Syncs with CricAPI's authoritative `info.hitsToday` counter.
- Automated tests disable `CRICKET_API_KEY` so `pytest` consumes **0 real hits**.

> *Note:* CricAPI's free-tier feed can lag several overs behind live TV on international matches; our app surfaces the exact upstream timestamp and quota counter.

---

## Frontend Features & Design System

Built with **Next.js 15 App Router**, **TypeScript**, **Tailwind CSS**, **TanStack Query**, **Zustand**, **`next-themes`**, and **Lucide React** icons:

- **Dual theme (Light & Dark):** Independent semantic RGB tokens (`canvas`, `surface`, `subtle`, `line`, `fg`, `accent` cricket green, `live` broadcast red), `next-themes` (`defaultTheme="system"`, `enableSystem`, `attribute="class"`, persisted in `krikbuzz-theme`, zero initial theme flash via `suppressHydrationWarning`).
- **Broadcast UI:** Clean hairline-separated tables and feeds (no generic rounded card clutter, no gradients/blurs, no emojis as UI icons).
- **Reusable components:** `AppHeader`, `ThemeToggle`, `MatchHeader`, `LiveScoreboard`, `RecentDeliveries`, `BallCommentaryFeed`, `PredictionPanel`, `LeaderboardTable`, `FanChatPanel`, `AskMatchPanel`, `InningsSummaryCard`, `RealMatchesSection`, `WicketNotificationToggle`, `ConnectionStatus`, `MatchCard`.
- **Responsive:** Mobile drawer + fixed bottom tab bar (`Feed`, `Predict`, `Ranks`, `Chat`, `Ask`) on phones; 12-column broadcast grid on desktop (360px → 1440px).
- **Resilient `useMatchWebSocket` hook:** Tracks last successfully processed `seq`, deduplicates frames, detects gaps and recovers via `/balls?since={seq}`, auto-reconnects with exponential backoff, handles `online`/`offline` events, zero `setInterval` polling.

---

## Bonus Features

1. **Wicket Push Notifications:** Permission toggle, VAPID Web Push subscription storage (`push_subscriptions`), atomic deduplication per `(subscription, seq)`, and browser `Notification` fallback.
2. **Offline Scorecard PWA:** `manifest.webmanifest`, `sw.js` (caches app shell; never caches `/api/*` or `/ws` as live data), **IndexedDB** scorecard snapshots, explicit **"Offline snapshot (not live)"** banner, and auto-sync on reconnect.
3. **Voice Ask the Match:** Browser `SpeechRecognition` / `webkitSpeechRecognition` microphone capture → `POST /api/matches/{id}/ask`, optional `SpeechSynthesis` **Speak** toggle, and seamless text fallback.
4. **AI Innings Summaries:** Generates and persists **3 verified key highlights** per completed innings with numeric validation and deterministic fallback on failure/hallucination.

---

## Testing & Verification

Automated tests disable live Gemini and CricAPI calls via `backend/app/tests/conftest.py` so tests run deterministically with zero paid/quota API hits.

```powershell
# Backend full suite (unit, DB, API contract, WS, predictions, AI, budget, CricAPI, E2E, bonus)
cd d:\acciojob_assign\krikbuzz-live\backend
.\.venv\Scripts\python.exe -m pytest -v

# Self-contained 50-client WebSocket latency & replay benchmark
.\.venv\Scripts\python.exe ..\load-tests\benchmark_ws.py --clients 50 --balls 5

# Frontend checks & production build
cd d:\acciojob_assign\krikbuzz-live\frontend
npx eslint app components hooks lib stores
npm run typecheck
npm run build
```

Locust load test (against running API & simulator):

```powershell
python -m pip install -r load-tests\requirements.txt
locust -f load-tests\locustfile.py --host http://localhost:8000 --users 50 --spawn-rate 50 --run-time 60s --headless --csv load-tests\ws-results
```

---

## Performance Benchmark (50 Concurrent Clients)

Measured locally via `load-tests/benchmark_ws.py --clients 50 --balls 5` (Docker PostgreSQL + Redis):

| Metric | Before Ball Cache | After Ball Cache | Target |
|---|---:|---:|---:|
| Clients / Balls | 50 / 5 | 50 / 5 | 50 |
| Events received | 250 / 250 | **250 / 250** | 100% |
| Missing / Duplicate | 0 / 0 | **0 / 0** | 0 / 0 |
| Reconnection replay | `true` | **`true`** | `true` |
| Average latency | 859.65 ms | **236.63 ms** | < 1000 ms |
| p95 latency | 1469.68 ms | **498.07 ms** | < 1000 ms |
| p99 latency | 1601.99 ms | **543.98 ms** | < 1000 ms |
| Max latency | 1611.00 ms | **558.67 ms** | < 1000 ms |

---

## Security Summary

- **Argon2** password hashing & **HS256 JWT** checked against live DB user & role.
- **`HttpOnly; SameSite=Lax` cookies** for browsers (no JWT in `localStorage`).
- **Server-side RBAC** (`fan` predictions, `admin` simulator control).
- **CORS & WebSocket `Origin` validation** (disallowed WS origins rejected with HTTP `403`).
- **Security headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`.
- **SQL injection / XSS protection:** Parameterized SQLAlchemy ORM queries, Pydantic `extra="forbid"`, chat HTML/control-char sanitization, React auto-escaping (no `dangerouslySetInnerHTML`).
- **Secrets isolation:** `GEMINI_API_KEY`, `CRICKET_API_KEY`, `JWT_SECRET`, and `VAPID_PRIVATE_KEY` remain strictly on the backend.

---

## Deployment Checklist

1. Generate strong `JWT_SECRET` (≥ 32 random bytes) and configure production `DATABASE_URL` / authenticated `REDIS_URL`.
2. Set `AUTH_COOKIE_SECURE=true` and HTTPS origins in `CORS_ORIGINS`.
3. Set backend-only `GEMINI_API_KEY`, `GEMINI_MODEL`, and (optionally) `CRICKET_API_KEY` & `VAPID_*` keys.
4. Run `alembic upgrade head` before starting FastAPI workers.
5. Serve FastAPI behind TLS with WebSocket upgrade headers enabled.
6. Keep `SIMULATOR_AUTO_START=true` on API (leader-locked) or set `false` and run `python -m app.simulator.engine` as a dedicated worker.
7. Build and deploy Next.js (`npm run build && npm start`) with `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_WS_URL`.

---

## Known Limitations

- **Historical chat display names:** `GET /api/matches/{id}/chat` returns `user_id` without joining `users.name`; historical messages on page reload show `Fan <short-id>`, while live WebSocket messages show the exact `name`.
- **Ask the Match scope:** Queries evaluate the active innings only and refuse cleanly right after an innings transition before ball 1 is bowled.
- **CricAPI free-tier lag:** Upstream CricAPI free-tier data can lag behind live TV by several overs; for sub-minute international updates, swap in a paid low-latency cricket feed.
- **Single-host benchmark:** The 50-client benchmark ran locally; re-run Locust against staging/production infrastructure for network-realistic validation.
- **Browser E2E tests:** End-to-end 16-step coverage runs at the HTTP/WebSocket integration layer (`test_e2e_hardening.py`); Playwright browser automation is not included.
- **Additional AI providers:** `groq` and `openrouter` are stubbed behind `AIProvider` and raise configuration errors until implemented.
