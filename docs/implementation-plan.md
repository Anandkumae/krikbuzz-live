# Implementation plan

This sequence starts after the foundation phase. Features are not claimed complete until implemented and tested.

1. **Foundation (complete):** monorepo, project configs, local PostgreSQL/Redis compose stack, API-contract documentation, runnable app entrypoints, and health smoke test.
2. **Persistence and authentication (complete):** SQLAlchemy models, Alembic migrations, user fan/admin roles, Argon2 password hashing, JWT signup/login, server-side authorization dependencies, an interactive admin promotion CLI, and contract tests.
3. **Matches, innings, scoring, and demo simulator (complete):** persistent demo slug, match/innings/delivery schema, locked transactional sequences, replayable ball history, reproducible scorecards, two-innings cycle lifecycle, independent Redis-locked simulator, and scoring/simulator tests.
4. **Realtime fan-out:** authenticated WebSocket subscriptions, ordered replay-before-live reconnect behavior, and WebSocket tests. The simulator already publishes committed ball events to Redis for this phase.
5. **Predictions and leaderboard:** prediction validation/locking, database uniqueness, end-of-over scoring, and leaderboard tests.
6. **Chat and moderation:** match chat, 5-per-10-second rate limit, moderation provider/service, HTTP 422 rejection, and tests.
7. **AI:** asynchronous per-ball Gemini commentary via a provider abstraction; grounded match Q&A with explicit refusal for unsupported data; tests for non-blocking delivery and grounded answers.
8. **Frontend product:** responsive match centre, accessible loading/empty/error states, auth, live score and chat, predictions, and leaderboard.
9. **Scale and quality:** Redis pub/sub across two backend instances, 50-client/1-second realtime load test, operational documentation, and evaluation at higher fan counts. Consider bonus features only after required behavior is reliable.

For each phase, add focused automated tests for introduced behavior. The final validation should include API contract tests, database integration tests, WebSocket replay/order tests, frontend build/type checks, and Locust load scenarios.
