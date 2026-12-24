import json
import os
import time
from datetime import datetime, timezone

from gevent import monkey  # type: ignore[reportMissingImports, reportMissingModuleSource]

monkey.patch_all()

import websocket  # type: ignore[reportMissingImports]
from locust import User, constant_pacing, task  # type: ignore[reportMissingImports]


class MatchFan(User):
    host = os.getenv("TARGET_HOST", "http://localhost:8000")
    wait_time = constant_pacing(0.005)

    def on_start(self) -> None:
        self.last_seq = int(os.getenv("WS_SINCE", "0"))
        base = self.host.rstrip("/")
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
        self.url = (
            f"{base}/ws?matchId=demo&since={self.last_seq}"
        )
        self.socket = websocket.create_connection(
            self.url,
            timeout=1,
            enable_multithread=True,
        )
        self.ready = False
        deadline = time.monotonic() + 15
        while not self.ready and time.monotonic() < deadline:
            self._receive_one()
        if not self.ready:
            raise TimeoutError("WebSocket did not send its ready control message")

    @task
    def receive_live_message(self) -> None:
        try:
            self._receive_one()
        except websocket.WebSocketTimeoutException:
            return
        except websocket.WebSocketConnectionClosedException as error:
            self._record_failure("connection closed before a ball arrived", error)

    def _receive_one(self) -> None:
        raw_message = self.socket.recv()
        if not raw_message:
            self._record_failure(
                "server closed the WebSocket",
                RuntimeError("empty WebSocket response"),
            )
            return
        message = json.loads(raw_message)
        if message.get("type") == "ping":
            self.socket.send(json.dumps({"type": "pong"}))
            return
        if message.get("type") == "ready":
            if message["seq"] != self.last_seq:
                self._record_failure(
                    f"ready sequence {message['seq']} does not match replayed {self.last_seq}",
                    AssertionError("replay high-water mismatch"),
                )
            self.ready = True
            return
        if message.get("type") != "ball":
            return

        seq = message["seq"]
        if seq != self.last_seq + 1:
            self._record_failure(
                f"expected seq {self.last_seq + 1}, received {seq}",
                AssertionError("ball sequence was missing or duplicated"),
            )
        self.last_seq = seq
        if self.ready:
            self._record_ball_latency(raw_message, message)

    def _record_ball_latency(self, raw_message: str, message: dict) -> None:
        try:
            timestamp = datetime.fromisoformat(
                message["timestamp"].replace("Z", "+00:00")
            )
            if timestamp.tzinfo is None:
                raise ValueError("ball timestamp must include a timezone")
            latency_ms = (
                datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)
            ).total_seconds() * 1000
            if latency_ms < 0:
                raise ValueError("ball timestamp is ahead of the load-test clock")
        except (KeyError, TypeError, ValueError) as error:
            self._record_failure("invalid ball timestamp", error)
            return
        self.environment.events.request.fire(
            request_type="WS",
            name="ball delivery latency",
            response_time=latency_ms,
            response_length=len(raw_message),
            exception=None,
            context={},
            start_time=time.time(),
            url=self.url,
        )

    def _record_failure(self, message: str, error: Exception) -> None:
        self.environment.events.request.fire(
            request_type="WS",
            name="ball delivery latency",
            response_time=0,
            response_length=0,
            exception=RuntimeError(f"{message}: {error}"),
            context={},
            start_time=time.time(),
            url=self.url,
        )

    def on_stop(self) -> None:
        if hasattr(self, "socket"):
            self.socket.close()
