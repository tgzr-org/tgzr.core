"""Security baseline middleware (spec: request size limits and rate limiting on)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any

Scope = dict[str, Any]


async def _send_json(send: Any, status: int, body: dict, headers: list | None = None) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
            + (headers or []),
        }
    )
    await send({"type": "http.response.body", "body": payload})


class BodySizeLimit:
    """Rejects bodies over ``max_bytes`` (declared or streamed) with 413."""

    def __init__(self, app: Any, max_bytes: int, path_limits: dict[str, int] | None = None):
        self.app = app
        self.max_bytes = max_bytes
        self.path_limits = path_limits or {}

    def _limit(self, path: str) -> int:
        for prefix, limit in self.path_limits.items():
            if path == prefix or path.startswith(prefix + "/"):
                return limit
        return self.max_bytes

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        max_bytes = self._limit(scope.get("path", ""))
        for k, v in scope.get("headers", []):
            if k == b"content-length" and v.isdigit() and int(v) > max_bytes:
                return await _send_json(send, 413, {"detail": "request body too large"})
        seen = 0

        class TooLarge(Exception):
            pass

        async def limited_receive() -> Any:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > max_bytes:
                    raise TooLarge
            return msg

        try:
            await self.app(scope, limited_receive, send)
        except TooLarge:
            await _send_json(send, 413, {"detail": "request body too large"})


class RateLimit:
    """Token buckets per credential AND per client address; a request must
    pass both. The address bucket (4x larger, for several users behind one
    NAT) stops clients from evading the limit by sending a new garbage token
    on every request. Behind the reverse proxy, uvicorn's proxy headers make
    the client address the real one. In-process only; an org is one service."""

    IP_FACTOR = 4

    def __init__(self, app: Any, per_minute: int):
        self.app = app
        self.rate = per_minute / 60.0
        self.capacity = float(per_minute)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def _keys(self, scope: Scope) -> list[tuple[str, float]]:
        client = scope.get("client") or ("?", 0)
        keys = [(f"ip:{client[0]}", float(self.IP_FACTOR))]
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                keys.append(("t:" + hashlib.sha256(v).hexdigest()[:32], 1.0))
                break
        return keys

    def _take(self, keys: list[tuple[str, float]]) -> bool:
        now = time.monotonic()
        with self._lock:
            updated = {}
            for key, factor in keys:
                cap, rate = self.capacity * factor, self.rate * factor
                tokens, last = self._buckets.get(key, (cap, now))
                tokens = min(cap, tokens + (now - last) * rate)
                if tokens < 1:
                    self._buckets[key] = (tokens, now)
                    return False
                updated[key] = (tokens - 1, now)
            self._buckets.update(updated)
            if len(self._buckets) > 100_000:  # bound memory
                self._buckets.clear()
            return True

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        # Admin UI assets and socket.io traffic are not API calls (D38).
        if scope["type"] == "http" and self.rate > 0 and path != "/health" and not path.startswith("/adminui/_nicegui"):
            if not self._take(self._keys(scope)):
                return await _send_json(send, 429, {"detail": "rate limit exceeded"}, [(b"retry-after", b"1")])
        return await self.app(scope, receive, send)
