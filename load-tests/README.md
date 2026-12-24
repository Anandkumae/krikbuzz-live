# WebSocket load test

Install dependencies from the repository root with `python -m pip install -r load-tests\requirements.txt`. Start PostgreSQL, Redis, the API, and the simulator, then run `locust -f load-tests\locustfile.py --host http://localhost:8000`.

The `MatchFan` user opens a native WebSocket to `/ws`, validates contiguous sequence numbers, replies to heartbeat pings, and records each live ball's end-to-end delay from the ball's persisted UTC timestamp to receipt. Use synchronized clocks when the load generator and API run on different machines. In the UI choose 50 users; the automated backend integration test independently asserts that all 50 connected clients receive a committed ball within one second.

For a headless run, use `locust -f load-tests\locustfile.py --host http://localhost:8000 --users 50 --spawn-rate 50 --run-time 60s --headless --csv load-tests\ws-results`.

For a fast, self-contained 50-client latency & replay benchmark (no manual simulator startup required), run from `backend/`:

```powershell
.\.venv\Scripts\python.exe ..\load-tests\benchmark_ws.py --clients 50 --balls 5
```
