# Implementation plan

This sequence starts after the foundation phase. Features are not claimed complete until implemented and tested.

1. **Foundation (complete):** monorepo, project configs, local PostgreSQL/Redis compose stack, API-contract documentation, runnable app entrypoints, and health smoke test.
2. **Persistence and authentication (complete):** SQLAlchemy models, Alembic migrations, user fan/admin roles, Argon2 password hashing, JWT signup/login, server-side authorization dependencies, an interactive admin promotion CLI, and contract tests.
3. **Matches, innings, scoring, and demo simulator (complete):** persistent demo slug, match/innings/delivery schema, locked transactional sequences, replayable ball history, reproducible scorecards, two-innings cycle lifecycle, independent Redis-locked simulator, and scoring/simulator tests.
4. **Realtime WebSocket and replay (complete):** match-isolated FastAPI sockets, heartbeat/pong, bounded per-client queues, synchronized high-water replay/buffering, duplicate and gap recovery, transactional outbox with Redis-leader relay, per-instance Redis subscribers and database catch-up, 50-client latency test, and Locust scenario.
5. **Predictions and leaderboard (complete):** fan-only authenticated submissions with match-row locking against first-ball delivery, per-user/per-innings uniqueness, idempotent end-of-over settlement including extras, deterministic rankings, transactional leaderboard outbox and Redis/WebSocket broadcast, live frontend refresh, and API/concurrency/realtime tests.
6. **Chat and moderation:** match chat, 5-per-10-second rate limit, moderation provider/service, HTTP 422 rejection, and tests.
7. **AI:** asynchronous per-ball Gemini commentary via a provider abstraction; grounded match Q&A with explicit refusal for unsupported data; tests for non-blocking delivery and grounded answers.
8. **Frontend product:** responsive match centre, accessible loading/empty/error states, auth, live score and chat, and prediction entry. The live leaderboard view is implemented; the remaining match-centre features are future work.
9. **Scale and quality:** run the Locust scenario against the deployment topology, validate 50-client/1-second latency under target infrastructure, add operational monitoring for outbox age and relay health, and evaluate higher fan counts. Consider bonus features only after required behavior is reliable.

For each phase, add focused automated tests for introduced behavior. The final validation should include API contract tests, database integration tests, WebSocket replay/order tests, frontend build/type checks, and Locust load scenarios.
