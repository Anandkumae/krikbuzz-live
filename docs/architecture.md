# Architecture and API contracts

## Scope and decisions

- **Modular monolith:** one FastAPI backend, divided into authentication, matches, innings, scoring, simulator, realtime, predictions, leaderboard, chat, moderation, and AI domains. Domain services own business rules; API routers validate and translate HTTP/WebSocket input and output.
- **Next.js client:** App Router with TypeScript and Tailwind. TanStack Query owns server-state fetching/cache; use Zustand only for genuinely shared client-only state. Realtime connections use the browser WebSocket API.
- **Persistence:** PostgreSQL is the source of truth. Redis is for ephemeral fan-out/rate-limit coordination, not durable match history. SQLAlchemy 2 and Alembic manage models and migrations.
- **Delivery history:** each delivery is immutable and stored with a unique, increasing match-level sequence number, enforced by a database constraint. Scorecards are reproducible from deliveries; only legal balls advance the over count. Simulator restarts must not delete existing demo deliveries.
- **Transactions and predictions:** persist a delivery and its sequence atomically. Enforce one prediction per fan/match/innings/over with a unique constraint, and lock predictions when that over begins. Use database constraints and transactions in addition to request validation.
- **Realtime:** a reconnecting client supplies its last sequence. Replay durable deliveries in ascending sequence order before joining live fan-out. A Redis pub/sub adapter can carry events between backend instances; the single-instance hub must not be treated as horizontally scalable.
- **AI:** provider-neutral service boundary, initially backed by Gemini. Ball commentary is queued asynchronously after durable ball persistence and cannot block delivery/fan-out. Match questions are answered from stored match data only; refuse unsupported questions rather than inventing facts. Keep provider credentials on the backend.
- **Authentication and moderation:** fan/admin roles are checked server-side. Passwords use Argon2; protected HTTP endpoints use bearer JWTs. Chat moderation runs before persistence/broadcast, and the specified rate limit is 5 messages per 10 seconds per fan.
- **Database foundation:** async SQLAlchemy sessions use PostgreSQL via asyncpg, with pool pre-ping and environment-configured pool limits. Alembic manages the initial schema migration; startup checks connectivity with `SELECT 1`. Database constraints enforce unique match delivery sequences, per-over prediction uniqueness, valid roles and prediction buckets, and nonnegative delivery runs.
- **Demo scoring:** match UUIDs remain database primary keys; stable unique slugs are accepted by the HTTP routes, with the permanent demo slug `demo`. `matches.last_ball_seq` and a row lock allocate sequences transactionally. Innings striker state is persisted for simulator restarts. The simulator runs as `python -m app.simulator.engine`, publishes committed ball events to Redis, and renews a token-owned Redis lease; Uvicorn does not launch simulator workers.

## Assessment API contract

Base HTTP prefix: `/api`. The assessment requires the following routes. Only explicitly specified request/response fields are treated as fixed contracts; where it gives no schema, the implementation must confirm and document it before feature work rather than fabricate one.

| Method and path | Request | Required response/behavior |
|---|---|---|
| `GET /api/health` | None | `200` with `{"status":"ok"}`. Implemented as the foundation smoke endpoint; application startup validates PostgreSQL connectivity. |
| `POST /api/auth/signup` | JSON: `{"email":"...","password":"...","name":"..."}` | `200` with `{"token":"...","user":{"id":"...","email":"...","name":"...","role":"fan"}}`; unknown fields such as `role` are rejected. Duplicate email is `409`. |
| `POST /api/auth/login` | JSON: `{"email":"...","password":"..."}` | `200` with the same token/user response shape; invalid credentials are `401`. |
| `GET /api/matches` | None | Match collection with string `id` (`demo` for the seeded match), status, current innings/cycle, and a scorecard containing runs, wickets, legal balls, overs, run rate, extras, batter stats, bowler stats, and current-over runs. |
| `GET /api/matches/{id}/balls?since={seq}` | `since` is the last known sequence | `{"balls":[...]}` containing every ball after `since`, in increasing sequence order, with innings/cycle numbers and a `"type":"ball"` field. |
| `WS /ws?matchId={id}&since={seq}` | Match ID and last known sequence in query parameters | Each ball is a JSON message with `"type":"ball"` and an increasing integer `"seq"`. Reconnect replay delivers every missed ball in order before live events. |
| `POST /api/matches/{id}/predictions` | JSON: `{"innings":...,"over":...,"bucket":...}`; bucket is `0-5`, `6-10`, or `11+` | One prediction per fan for a specific innings/over, submitted before that over starts. Locked when the over starts. Score 10 for the correct bucket and 3 for the adjacent bucket, after the over. Response schema is not specified. |
| `GET /api/matches/{id}/leaderboard` | None | Live prediction leaderboard. Exact response schema is not specified. |
| `POST /api/matches/{id}/chat` | JSON: `{"text":"..."}` | Match-scoped chat; at most 5 messages per fan per 10 seconds. AI moderation blocks abusive content with HTTP `422`. Success response schema is not specified. |
| `POST /api/matches/{id}/ask` | JSON: `{"question":"..."}` | `{"answer":"..."}`. Answers must be grounded in stored data and refuse questions the data cannot answer. |
| `POST /api/matches/{id}/simulate` | Request body is not specified | Admin-only; role enforcement is server-side. Response schema is not specified. |

### Data and validation constraints

- Users have `fan` or `admin` roles.
- A match has innings; an innings has deliveries.
- Deliveries have a unique increasing match-level sequence, timestamps, and foreign keys. Add indexes for match/sequence replay and common match/innings/over queries.
- Predictions reference user, match, innings, and over; chat messages reference user and match.
- Enforce uniqueness and role/ownership rules in the backend/database, not only in the UI.
- Define meaningful HTTP errors for invalid input, unauthorized/forbidden access, missing resources, rate limits, and moderation rejection. `422` is specifically required for blocked abuse.

## Authentication and admin provisioning

Passwords are Argon2-hashed. JWT access tokens are signed with HS256, include `sub`, `role`, `iat`, and `exp`, and are checked against the current database user and role on protected requests. Missing/invalid/expired tokens return `401`; insufficient role returns `403`. Signup always writes `fan`; it does not accept a role field. There is no public admin signup endpoint.

To provision the first admin, create a normal account through signup, then from `backend/` run `python -m app.cli promote-admin --email admin@example.com` and type the exact email when prompted. The CLI locks and updates the existing account; after promotion, log in again to get a token with the current role.

## Environment variables

See the root `.env.example`. `POSTGRES_*` configure the local database container; `DATABASE_URL` and `REDIS_URL` are backend connection strings; `JWT_SECRET` and `GEMINI_API_KEY` are backend-only secrets; `CORS_ORIGINS` configures backend browser origins; `NEXT_PUBLIC_API_BASE_URL` is a public URL and must never contain a secret.
