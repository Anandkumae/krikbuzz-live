# Krikbuzz Live — Engineering Documentation

This document consolidates the system architecture, database design, API and WebSocket contracts, AI hallucination guardrails, security posture, verified performance benchmark results, testing instructions, deployment guide, and known limitations.

## 1. System Architecture

```mermaid
flowchart LR
    subgraph Client["Next.js 15 Frontend (TypeScript + Tailwind)"]
        UI["Match Centre UI\n(Scorecard, Commentary, Predictions,\nLeaderboard, Chat, Ask AI)"]
        WSClient["useMatchWebSocket\n(seq tracking, dedup, gap recovery)"]
    end

    subgraph API["FastAPI Backend (Modular Monolith)"]
        Auth["Auth Router & Middleware\n(Argon2 + HS256 JWT + HttpOnly Cookie)"]
        Matches["Matches / Predictions / Chat /\nAsk / Admin Simulate Routers"]
        WSServer["WebSocket Hub & ConnectionManager\n(Bounded queues + committed ball cache)"]
        Relays["Ball & Leaderboard Outbox Relays\n(Redis leader lock)"]
        Sub["RedisEventSubscriber"]
        Worker["CommentaryWorker\n(SKIP LOCKED + Semaphore + Retry/Fallback)"]
        AI["AI Services (Provider-Neutral)\nCommentary · Match QA · Moderation"]
    end

    subgraph Workers["Independent Simulator"]
        Sim["python -m app.simulator.engine\n(Shared Redis leader lock)"]
    end

    subgraph Data["Data & Messaging"]
        PG[("PostgreSQL\n(Authoritative Source of Truth)")]
        Redis[("Redis\n(Pub/Sub · Leader Locks · Rate Limit)")]
        Gemini["Gemini API\n(Backend-only secret)"]
    end

    UI -- "REST (credentials: include)" --> Auth
    UI -- "REST" --> Matches
    WSClient <-- "WS /ws?matchId={id}&since={seq}" --> WSServer
    Auth --> PG
    Matches --> PG
    Matches --> Redis
    Matches --> AI
    Sim -- "Transactional Ball + Outbox + Job" --> PG
    Sim -- "Leader lock" --> Redis
    Relays -- "Poll pending outbox" --> PG
    Relays -- "Publish" --> Redis
    Redis -- "Pub/Sub fan-out" --> Sub
    Sub --> WSServer
    Worker -- "Claim & update" --> PG
    Worker --> AI
    Worker -- "Publish commentary" --> Redis
    AI --> Gemini
```

## 2. Database ER Diagram

```mermaid
erDiagram
    users ||--o{ predictions : submits
    users ||--o{ chat_messages : posts
    matches ||--o{ innings : contains
    matches ||--o{ balls : records
    matches ||--o{ predictions : scopes
    matches ||--o{ chat_messages : scopes
    matches ||--o{ over_results : settles
    matches ||--o{ ball_outbox : queues
    matches ||--o{ leaderboard_outbox : queues
    matches ||--o{ commentary_jobs : tracks
    innings ||--o{ balls : includes
    innings ||--o{ predictions : targets
    innings ||--o{ over_results : summarizes
    balls ||--|| commentary_jobs : generates
    over_results ||--|| leaderboard_outbox : publishes

    users {
        uuid id PK
        string email UK
        string password_hash
        string name
        string role "CHECK IN ('fan','admin')"
        timestamptz created_at
    }
    matches {
        uuid id PK
        string slug UK
        string name
        string team_a
        string team_b
        string status
        int current_innings
        int current_cycle
        int last_ball_seq
        timestamptz created_at
    }
    innings {
        uuid id PK
        uuid match_id FK
        int innings_number
        int cycle_number
        string batting_team
        string bowling_team
        string status
        int striker_index
        int non_striker_index
        int next_batter_index
    }
    balls {
        uuid id PK
        uuid match_id FK
        uuid innings_id FK
        int seq "UNIQUE(match_id, seq)"
        int over_number
        int ball_number "1..6"
        string batter
        string bowler
        int batter_runs
        int extras
        int total_runs "batter_runs + extras"
        string extra_type
        bool is_legal
        bool is_wicket
        string dismissal_type
        string commentary
        timestamptz created_at
    }
    predictions {
        uuid id PK
        uuid user_id FK
        uuid match_id FK
        uuid innings_id FK
        int over_number
        string bucket "0-5 | 6-10 | 11+"
        int points
        timestamptz created_at
    }
    over_results {
        uuid id PK
        uuid match_id FK
        uuid innings_id FK
        int seq
        int over_number
        int total_runs
        string actual_bucket
        timestamptz created_at
    }
    chat_messages {
        uuid id PK
        uuid user_id FK
        uuid match_id FK
        string text
        string moderation_status "pending | approved | blocked"
        timestamptz created_at
    }
    commentary_jobs {
        uuid id PK
        uuid match_id FK
        uuid ball_id FK UK
        string match_identifier
        int innings_number
        int seq
        jsonb ball_data
        string status "pending | processing | completed | fallback | failed"
        int attempts
        int max_attempts
        string commentary
        string source
        string last_error
        timestamptz created_at
        timestamptz updated_at
        timestamptz completed_at
        timestamptz published_at
    }
    ball_outbox {
        uuid id PK
        uuid match_id FK
        int seq
        jsonb payload
        timestamptz created_at
        timestamptz published_at
    }
    leaderboard_outbox {
        uuid id PK
        uuid match_id FK
        uuid over_result_id FK UK
        jsonb payload
        timestamptz created_at
        timestamptz published_at
    }
```

### Key Database Design Guarantees

- **Transactional sequences**: Delivery writes lock the `matches` row (`SELECT ... FOR UPDATE`), allocate `last_ball_seq + 1`, insert into `balls`, `ball_outbox`, and `commentary_jobs` atomically.
- **Unique constraints**: `uq_balls_match_seq`, `uq_predictions_user_match_innings_over`, `uq_over_results_innings_over`, `uq_ball_outbox_match_seq`, `uq_leaderboard_outbox_over_result`, `uq_commentary_jobs_ball_id`.
- **Check constraints**: Valid roles (`fan`, `admin`), valid prediction buckets (`0-5`, `6-10`, `11+`), nonnegative runs/extras/points, `total_runs = batter_runs + extras`, valid `ball_number BETWEEN 1 AND 6`.
- **Idempotent over settlement**: `over_results` enforces one settlement per innings/over using `INSERT ... ON CONFLICT DO NOTHING`.

## 3. REST API Contract

| Method | Path | Auth | Request | Response / Errors |
|---|---|---|---|---|
| `GET` | `/api/health` | Public | — | `200 {"status": "ok"}` |
| `POST` | `/api/auth/signup` | Public | `{email, password, name}` | `200 {token, user}` + HttpOnly cookie; `409` duplicate; `422` invalid |
| `POST` | `/api/auth/login` | Public | `{email, password}` | `200 {token, user}` + HttpOnly cookie; `401` invalid |
| `POST` | `/api/auth/logout` | Public | — | `200 {"status": "logged_out"}` (clears cookie) |
| `GET` | `/api/auth/me` | JWT / Cookie | — | `200 UserRead`; `401` unauthorized |
| `GET` | `/api/matches` | Public | — | `200 MatchRead[]` (includes `demo` and live scorecard) |
| `GET` | `/api/matches/{id}/balls` | Public | `?since={seq}&limit={n}` | `200 {"balls": BallRead[]}` (`seq > since`, ascending); `404` missing match |
| `POST` | `/api/matches/{id}/predictions` | Fan JWT / Cookie | `{innings, over, bucket}` | `201 PredictionRead`; `403` admin; `404` missing; `409` duplicate/locked; `422` invalid |
| `GET` | `/api/matches/{id}/predictions/me` | JWT / Cookie | — | `200 PredictionRead[]` for current cycle |
| `GET` | `/api/matches/{id}/leaderboard` | Public | — | `200 LeaderboardEntry[]` |
| `POST` | `/api/matches/{id}/chat` | JWT / Cookie | `{text}` | `201 ChatMessageRead`; `401` unauth; `422` blocked/invalid; `429` rate limit; `503` moderation unavailable |
| `GET` | `/api/matches/{id}/chat` | Public | `?limit={n}` | `200 ChatMessageRead[]` (approved only) |
| `POST` | `/api/matches/{id}/ask` | JWT / Cookie | `{question}` | `200 {"answer": "..."}`; `401` unauth; `404` missing match |
| `POST` | `/api/matches/{id}/simulate` | Admin JWT / Cookie | Optional `{action}` (`step`/`start`/`stop`/`status`) | `200 SimulateResponse`; `401` unauth; `403` fan; `404` missing; `409` already running; `422` unknown field |

Swagger UI is generated dynamically at `http://localhost:8000/docs`.

## 4. WebSocket Protocol

Endpoint: `WS /ws?matchId={id}&since={seq}`

Browser connections must send an `Origin` header matching `CORS_ORIGINS`; disallowed origins are rejected before accepting with HTTP `403`.

### Server-to-Client Frames

- **`ready`** (sent once after replay/buffering handoff): `{"type": "ready", "seq": 12}`
- **`ping`** (heartbeat; client must respond `{"type": "pong"}`): `{"type": "ping", "timestamp": 1234.5}`
- **`ball`** (strictly increasing `seq` per match):
  `{"type": "ball", "seq": 13, "matchId": "demo", "innings": 1, "over": 3, "ball": 1, "runs": 4, "wicket": false, "timestamp": "2026-12-24T...Z"}`
- **`leaderboard`**:
  `{"type": "leaderboard", "eventId": "...", "matchId": "demo", "seq": 18, "leaderboard": [...]}`
- **`commentary`** (asynchronous AI/fallback enrichment):
  `{"type": "commentary", "eventId": "...", "matchId": "demo", "ballId": "...", "seq": 13, "innings": 1, "over": 3, "ball": 1, "commentary": "...", "source": "ai", "timestamp": "..."}`
- **`chat`** (match-isolated, approved messages only):
  `{"type": "chat", "message": {"id": "...", "user_id": "...", "name": "...", "text": "...", "created_at": "..."}}`

### Delivery Guarantees & Fast Path

- **Committed ball cache**: `RedisEventSubscriber` caches the most recent 128 committed `RealtimeBallEvent` frames per match in `ConnectionManager`. Live subscribers receive sequential balls directly from memory (zero per-client DB queries), eliminating connection-pool contention under fan-out spikes.
- **Authoritative replay**: Initial connection replay (`since`), cache misses, and gap recovery always read deterministically from PostgreSQL.
- **Slow consumers**: Ball/leaderboard queue overflow closes with code `1013` so clients reconnect from `last_seq`. Ephemeral `commentary` and `chat` queues drop oldest items instead of killing the ball stream.
- **Close codes**: `1001` heartbeat timeout, `1003` invalid control frame, `1008` unknown match or `since` ahead of high-water mark, `1011` sequence gap error, `1013` outbound buffer overflow.

## 5. AI Guardrails & Provider Abstraction

All AI features go through `backend/app/services/ai/base_provider.py` (`AIProvider`). Only `gemini_provider.py` imports `google-genai` (verified by automated test).

- **AI Commentary (`commentary_service.py`)**:
  - `BallCommentaryInput` (`extra="forbid"`) passes only single-ball fields (`batter`, `bowler`, `batter_runs`, `extras`, `total_runs`, `extra_type`, `is_wicket`, `dismissal_type`, `over_number`, `ball_number`).
  - Rejects any numeric token absent from the ball data.
  - Enqueued inside the DB delivery transaction with zero external API calls.
  - Background `CommentaryWorker` uses `FOR UPDATE SKIP LOCKED`, bounded `asyncio.Semaphore` concurrency, retries with exponential backoff, logs errors, persists deterministic fallback text on failure/timeout, and records status (`completed` / `fallback`) and `last_error` in `commentary_jobs`.
- **Ask the Match (`match_qa_service.py`)**:
  - Deterministic classifier maps questions to 9 predefined categories (`top_scorer`, `most_wickets`, `batter_runs`, `current_score`, `current_run_rate`, `wickets_fallen`, `previous_over`, `latest_ball`, `current_bowler`).
  - Executes predefined parameterized SQLAlchemy queries only (zero LLM-generated SQL).
  - Validates every numeric token in the LLM answer against the retrieved JSON facts (`validate_answer_numbers`).
  - Refuses unsupported questions, empty data, numeric hallucinations, and provider failures with `"I don't have enough verified match data to answer that question."`.
- **Chat Moderation (`moderation_service.py`)**:
  - Runs auth → input sanitization (strips HTML tags & control chars) → Redis Lua sliding-window rate limit (5 msgs / 10s, with in-memory fallback) → AI moderation in JSON mode (`abuse`, `harassment`, `threats`, `hate_speech`).
  - Fail-closed policy: provider error, timeout, or malformed JSON returns HTTP `503` without persisting or broadcasting. Disallowed content returns HTTP `422` without persisting or broadcasting.

## 6. Security Audit Summary

| Area | Control |
|---|---|
| Password hashing | Argon2 via `pwdlib` |
| Auth & session | HS256 JWT (required `exp`, `iat`, `sub`, `role` claims) checked against live DB user & role; stored in `HttpOnly; SameSite=Lax` cookie (`krikbuzz_access_token`) for browsers (never `localStorage`) |
| Role enforcement | Server-side `require_role("fan")` on predictions, `require_role("admin")` on `/simulate`; public signup always sets `fan` |
| CORS & WS Origin | `CORSMiddleware` restricted to `CORS_ORIGINS`; `/ws` rejects disallowed `Origin` headers before handshake (HTTP `403`) |
| HTTP headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin` |
| Input validation | Pydantic `extra="forbid"` across request schemas; chat text sanitized before moderation |
| SQL injection | Strictly parameterized SQLAlchemy ORM queries; zero raw string SQL interpolation |
| XSS | React auto-escaping (no `dangerouslySetInnerHTML`), HTML tag stripping on chat input, HttpOnly cookies |
| Rate limiting | Distributed Redis Lua sliding window (5 messages / 10s per user) with local in-memory fallback |
| Secrets | `GEMINI_API_KEY` and `JWT_SECRET` read via `SecretStr` on backend only; zero occurrences in `frontend/` |

## 7. Verified Performance Benchmark (50 Concurrent WebSocket Clients)

Measured on local Windows host with Docker PostgreSQL (`localhost:5434`) and Redis (`localhost:6380`) using `load-tests/benchmark_ws.py --clients 50 --balls 5`:

| Metric | Before Fast-Path Cache | After Fast-Path Cache | Target |
|---|---|---|---|
| Clients | 50 | 50 | 50 |
| Balls generated | 5 | 5 | — |
| Total events received | 250 / 250 | 250 / 250 | 100% |
| Missing events | 0 | 0 | 0 |
| Duplicate events | 0 | 0 | 0 |
| Reconnection replay OK | `true` | `true` | `true` |
| Average latency | 859.65 ms | **236.63 ms** | < 1000 ms |
| p95 latency | 1469.68 ms | **498.07 ms** | < 1000 ms |
| p99 latency | 1601.99 ms | **543.98 ms** | < 1000 ms |
| Max latency | 1611.00 ms | **558.67 ms** | < 1000 ms |

## 8. Testing Instructions

```powershell
# Backend (85 automated tests: unit, DB integration, API contract, WS, AI, E2E, concurrency, failure resilience)
cd backend
.\.venv\Scripts\python.exe -m pytest -v

# Repeatable 50-client WebSocket benchmark
.\.venv\Scripts\python.exe ..\load-tests\benchmark_ws.py --clients 50 --balls 5

# Frontend lint, typecheck, and production build
cd ..\frontend
npm run lint
npm run typecheck
npm run build
```

Note: Automated tests disable live Gemini calls via an `autouse` fixture in `backend/app/tests/conftest.py` so tests run deterministically with zero paid API usage.

## 9. Deployment Notes

1. Set strong production secrets (`JWT_SECRET` ≥ 32 random bytes, `GEMINI_API_KEY`, `GEMINI_MODEL`).
2. Set `AUTH_COOKIE_SECURE=true` and HTTPS origins in `CORS_ORIGINS`.
3. Run `alembic upgrade head` before starting API workers.
4. Run FastAPI behind a TLS reverse proxy (Uvicorn/Gunicorn workers) with WebSocket upgrade headers enabled.
5. Run exactly one or more instances of `python -m app.simulator.engine` (distributed Redis leader lock ensures only one active delivery producer per match).
6. Build and serve the Next.js frontend with `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_WS_URL` pointing to the public API domain.

## 10. Known Limitations

- **Chat history display names**: `GET /api/matches/{id}/chat` returns `user_id` without joining `users.name`; historical messages loaded on page refresh show `Fan <short-id>` while live WebSocket messages show the exact `name` field.
- **Ask the Match scope**: Questions evaluate the currently active innings. Immediately after an innings transition before ball 1 of the new innings is bowled, Q&A intentionally returns the insufficient-data refusal rather than crossing innings boundaries.
- **WebSocket authentication**: Public spectators can subscribe to `/ws` (match feeds are public); authenticated mutations use HttpOnly cookies or Bearer JWTs. Origin validation protects browser WebSocket handshakes against cross-site hijacking.
- **Single-host benchmark**: The 50-client benchmark above ran on a single local machine; re-run `load-tests/locustfile.py` against staging/production infrastructure for realistic network latency validation.
- **Future AI providers**: `groq` and `openrouter` are stubbed cleanly behind `AIProvider` and raise explicit configuration errors until implemented.
