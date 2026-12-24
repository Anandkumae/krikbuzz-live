# Krikbuzz Live

Foundation for a production-oriented real-time cricket match centre. The backend now includes async PostgreSQL connectivity, Alembic migrations, signup/login with JWT and role dependencies, and a persistent live demo match with scoring and a separately run simulator. WebSocket fan-out, predictions, chat, AI features, and the frontend match centre remain future work.

The original assessment is retained at [docs/assessment_requirements.md](./docs/assessment_requirements.md). Its required API contracts and constraints are summarized in [docs/architecture.md](./docs/architecture.md).

## Project layout

```text
krikbuzz-live/
  backend/          FastAPI project and backend tests
  frontend/         Next.js App Router project
  infrastructure/   Infrastructure notes; local services are in docker-compose.yml
  docs/             Assessment, architecture, and implementation plan
  load-tests/       Locust setup notes for the later realtime phase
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

## Install and run the frontend

In a second terminal, from `krikbuzz-live`:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open `http://localhost:3000`. The current page is a foundation screen, not the finished match centre.

## Dependencies

- Backend: FastAPI, Uvicorn, SQLAlchemy 2, Alembic, asyncpg, Pydantic Settings, email-validator, Redis, PyJWT, pwdlib with Argon2, and Google's Gemini SDK.
- Frontend: Next.js App Router, React, TypeScript, Tailwind CSS, TanStack Query, and Zustand.
- Backend development: pytest, HTTPX, and pytest-asyncio.
- Load testing: Locust, installed separately from `load-tests/requirements.txt`.

See [docs/implementation-plan.md](./docs/implementation-plan.md) for what remains.
