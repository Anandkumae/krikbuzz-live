# Krikbuzz Live

Production-oriented foundation for a real-time cricket match centre. The backend includes async PostgreSQL connectivity, Alembic migrations, signup/login with JWT and role dependencies, a persistent live demo match, transactional scoring, replayable multi-instance WebSockets, and the prediction/leaderboard lifecycle. The frontend currently provides a live leaderboard view; chat, AI features, and the rest of the match centre remain future work.

The original assessment is retained at [docs/assessment_requirements.md](./docs/assessment_requirements.md). Its required API contracts and constraints are summarized in [docs/architecture.md](./docs/architecture.md), and the full engineering guide (architecture & ER diagrams, AI guardrails, security audit, benchmark results, deployment, and known limitations) is in [docs/engineering.md](./docs/engineering.md).

## Project layout

```text
krikbuzz-live/
  backend/          FastAPI project and backend tests
  frontend/         Next.js App Router project
  infrastructure/   Infrastructure notes; local services are in docker-compose.yml
  docs/             Assessment, architecture, and implementation plan
  load-tests/       Locust WebSocket latency scenario
  docker-compose.yml
  .env.example
```

## Prerequisites

- Python 3.12+
- Node.js 20.9+
- npm
- Docker Desktop with Docker Compose

## Configure and start PostgreSQL and Redis

Run these commands from the `krikbuzz-live` directory in PowerShell (skip the copy if `.env` already exists):

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d
docker compose ps
```

`.env.example` contains local-only values. Change secrets for any shared environment. Redis is intentionally unauthenticated only for local development; production deployment must use a protected Redis endpoint and production-grade secrets.

The Compose stack publishes PostgreSQL on host port `5434` and Redis on host port `6380` to avoid conflicts with common local services. The container-internal ports remain `5432` and `6379`; the sample backend URLs use the host ports.

## Install and run the backend

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

The backend validates its PostgreSQL connection at startup and exposes `GET /api/health`, returning exactly `{"status":"ok"}`. Swagger UI is at `http://localhost:8000/docs`.

Authentication is available at `POST /api/auth/signup` and `POST /api/auth/login`. Set `JWT_SECRET` in `.env` to a cryptographically random value of at least 32 bytes before starting the API:

```powershell
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
[Convert]::ToBase64String($bytes)
```

Copy the printed value into `.env` as `JWT_SECRET=<value>`. Do not commit `.env` or paste the generated secret into source files. To create the first admin, register a normal account, then from `backend/` run `python -m app.cli promote-admin --email admin@example.com` and confirm the email at the prompt. Log in again after promotion so the JWT contains the current role.

Run backend tests from `backend/`:

```powershell
pytest
```

Run these backend commands from `backend/`. Database model tests require PostgreSQL and an up-to-date migration.

Run the simulator in a separate PowerShell window from `backend/`; it is not started in Uvicorn workers:

```powershell
python -m app.simulator.engine
```

The API seeds the persistent `demo` match and first innings on startup. Inspect its score and replayable ball history at `http://localhost:8000/api/matches` and `http://localhost:8000/api/matches/demo/balls?since=0`. The demo ID is a unique slug backed by a UUID primary key. The simulator uses Redis to ensure only one process produces deliveries.

## Real-time WebSocket

Connect to `ws://localhost:8000/ws?matchId=demo&since=0`. The server registers the connection before reading the PostgreSQL replay high-water mark, replays through that mark in order, and drains buffered live notifications before continuing. Each ball frame includes the required top-level fields (`type`, `seq`, `matchId`, `innings`, `over`, `ball`, `runs`, `wicket`, and `timestamp`). The server also sends a `ready` control frame after replay and periodic `ping` control frames; reply with `{"type":"pong"}`. Reconnect using the last ball sequence the client successfully processed.

Ball writes add a PostgreSQL outbox row in the same transaction. The API's Redis-leader relay publishes committed rows to `match:{matchId}:balls`; each API instance subscribes and fans out locally. PostgreSQL replay and a periodic high-water catch-up remain authoritative if Redis Pub/Sub disconnects. A full outbound queue closes with code `1013` instead of silently dropping a ball.

## Predictions and leaderboard

An authenticated fan can submit one bucket prediction per innings/over before the first delivery:

```powershell
$headers = @{ Authorization = "Bearer YOUR_JWT_TOKEN" }
$body = @{ innings = 1; over = 12; bucket = "6-10" } | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8000/api/matches/demo/predictions" `
  -Headers $headers -ContentType "application/json" -Body $body
Invoke-RestMethod "http://localhost:8000/api/matches/demo/leaderboard"
```

The backend locks the match row shared with delivery insertion, so the first delivery closes that over's prediction window. It settles runs (including extras) once per over: exact bucket earns 10 points, an adjacent bucket earns 3, otherwise 0. Rankings sort by points, then exact predictions, then user UUID ascending. When points change, a transactional outbox publishes a full leaderboard snapshot to match WebSocket subscribers; the frontend refreshes the leaderboard automatically.

## Fan chat, moderation, Ask the Match, and AI commentary

All AI provider credentials (`GEMINI_API_KEY`) stay strictly on the backend. Configure:

```env
AI_PROVIDER=gemini
GEMINI_API_KEY=your_actual_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
```

- **Chat (`POST /api/matches/{id}/chat`, `GET /api/matches/{id}/chat`)**: requires a bearer JWT, sanitizes unsafe HTML/control characters, enforces a Redis rolling rate limit of **5 messages per 10 seconds per user** (`429`), moderates content for abuse/harassment/threats/hate speech (`422` when blocked, `503` fail-closed if moderation is unavailable), persists approved messages (`201`), and broadcasts a match-isolated WebSocket event:

```json
{
  "type": "chat",
  "message": {
    "id": "...",
    "user_id": "...",
    "name": "...",
    "text": "...",
    "created_at": "..."
  }
}
```

- **Ask the Match (`POST /api/matches/{id}/ask`)**: requires a bearer JWT. Uses deterministic question classification, predefined parameterized PostgreSQL queries, and numeric claim validation. Refuses unsupported/ungrounded questions with `"I don't have enough verified match data to answer that question."`.
- **AI Commentary**: enqueued in PostgreSQL (`commentary_jobs`) inside the delivery transaction with zero external API calls. A background worker processes jobs with bounded concurrency, timeouts, retries, and deterministic fallback text, then publishes a separate `commentary` WebSocket event. AI outages never block ball delivery.

## Admin simulator control

`POST /api/matches/{id}/simulate` requires an **admin** JWT (`401` unauthenticated, `403` fan, `404` missing match). It shares the distributed Redis leader lock (`krikbuzz:simulator:{match_slug}:leader`) with `python -m app.simulator.engine` so competing simulators cannot run (`409 Conflict` if already locked). Clients cannot submit sequence numbers (`extra="forbid"` returns `422`). Supported actions: `step` (default for empty body), `start`, `stop`, and `status`. All actions are logged.

```powershell
$headers = @{ Authorization = "Bearer YOUR_ADMIN_JWT_TOKEN" }
Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8000/api/matches/demo/simulate" `
  -Headers $headers -ContentType "application/json" -Body '{"action":"step"}'
```

## Complete API contract summary

| Method & path | Auth | Notes |
|---|---|---|
| `GET /api/health` | Public | Returns `{"status":"ok"}` |
| `POST /api/auth/signup` | Public | `{email, password, name}` -> `{token, user}` (`409` duplicate) |
| `POST /api/auth/login` | Public | `{email, password}` -> `{token, user}` (`401` invalid) |
| `GET /api/matches` | Public | Match list including `demo` with live scorecards |
| `GET /api/matches/{id}/balls?since={seq}&limit={n}` | Public | `{"balls":[...]}` with `seq > since` ascending; optional `limit` pagination |
| `WS /ws?matchId={id}&since={seq}` | Public | Emits `ball`, `leaderboard`, `commentary`, `chat`, `ready`, `ping` |
| `POST /api/matches/{id}/predictions` | Fan JWT | `{innings, over, bucket}` (`0-5`, `6-10`, `11+`) |
| `GET /api/matches/{id}/leaderboard` | Public | Deterministic ranked leaderboard array |
| `POST /api/matches/{id}/chat` | JWT | `{text}` -> `201` approved, `422` blocked, `429` rate limit, `503` unavailable |
| `POST /api/matches/{id}/ask` | JWT | `{question}` -> `{"answer":"..."}` |
| `POST /api/matches/{id}/simulate` | Admin JWT | Optional `{action}` (`step`/`start`/`stop`/`status`); `409` if already running |

## WebSocket load test

With PostgreSQL, Redis, the API, and simulator running, from the repository root install the load-test dependencies:

```powershell
python -m pip install -r load-tests\requirements.txt
locust -f load-tests\locustfile.py --host http://localhost:8000
```

In the Locust UI, set 50 users and start the run. The `ball delivery latency` metric measures from each persisted ball's UTC timestamp to client receipt; keep the load generator clock synchronized with the API host. For a headless 60-second run:

```powershell
locust -f load-tests\locustfile.py --host http://localhost:8000 --users 50 --spawn-rate 50 --run-time 60s --headless --csv load-tests\ws-results
```

## Install and run the frontend

In a second terminal, from `krikbuzz-live`:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open `http://localhost:3000` for the live demo-match leaderboard. Other match-centre features remain future work.

## Dependencies

- Backend: FastAPI, Uvicorn, SQLAlchemy 2, Alembic, asyncpg, Pydantic Settings, email-validator, Redis, PyJWT, pwdlib with Argon2, and Google's Gemini SDK.
- Frontend: Next.js App Router, React, TypeScript, Tailwind CSS, TanStack Query, and Zustand.
- Backend development: pytest, HTTPX, pytest-asyncio, and websockets for integration tests.
- Load testing: Locust and websocket-client, installed separately from `load-tests/requirements.txt`.

See [docs/implementation-plan.md](./docs/implementation-plan.md) for what remains.
