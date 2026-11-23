"""``WS /subscribe``: resumable, permission-filtered event stream (spec: Realtime, D13).

Protocol (JSON text frames):

client -> server, first frame::

    {"token": "<access token>", "after": 0,
     "event_types": [], "aggregate_types": [], "aggregate_ids": []}

    ("after": null starts at the current head: only new events are sent)

    (the token may instead be sent as an ``Authorization: Bearer`` header)

server -> client::

    {"type": "ready", "head": <current max position>}
    {"type": "event", "event": {...StoredEvent...}}
    {"type": "checkpoint", "position": N}   # everything <= N was delivered or filtered out
    {"type": "error", "detail": "..."}      # then the socket closes

To resume, reconnect with ``after`` = the last event position or checkpoint
received: nothing is missed and nothing is sent twice. The backlog and live
events take the same path (always read from the log; notifications are only
wake-ups). Each event is shown only if the principal may read its aggregate
type (``read_permission`` of the owning module); events of unknown types need
``org:events:read``. Expired tokens close the socket with code 4401, and so
do org API tokens (D40) found revoked when re-checked (every
``TOKEN_RECHECK_EVERY`` seconds). The same re-check closes the socket with
4403 when the member was suspended or removed (D52), and applies role changes.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import anyio
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from tgzr.orgs.eventstore import EventFilter, StoredEvent
from tgzr.orgs.org.auth import PERM_EVENTS_READ, AuthError, Forbidden, Principal
from tgzr.orgs.org.org import Org

BATCH = 200
CHECKPOINT_EVERY = 5.0
TOKEN_RECHECK_EVERY = 30.0  # tokens can be revoked, members suspended: re-validate this often


def _event_json(ev: StoredEvent) -> dict[str, Any]:
    """The event as JSON, with the module API 1 names kept for V2 clients
    (``aggregate_*``, ``timestamp``) until SSE replaces this endpoint (M2)."""
    data = ev.model_dump(mode="json")
    data.update(
        aggregate_type=ev.stream_type,
        aggregate_id=ev.stream_id,
        aggregate_version=ev.stream_version,
        timestamp=data["occurred_at"],
    )
    return data


class LogBroadcaster:
    """One thread follows the log head; subscribers await a shared asyncio.Event."""

    def __init__(self, org: Org):
        self.org = org
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.head = 0

    def ensure_started(self) -> None:
        if self._thread is not None:
            return
        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()
        self.head = self.org.store.max_position()
        self._thread = threading.Thread(target=self._run, name="ws-broadcaster", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.org.store.wait_for_new(self.head, timeout=0.5):
                    self.head = self.org.store.max_position()
                    assert self._loop is not None
                    self._loop.call_soon_threadsafe(self._pulse)
            except Exception:  # database hiccup: retry
                time.sleep(0.5)

    def _pulse(self) -> None:
        assert self._event is not None
        self._event.set()
        self._event = asyncio.Event()

    async def wait(self, after: int, timeout: float) -> None:
        if self.head > after:
            return
        assert self._event is not None
        ev = self._event
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except TimeoutError:
            pass

    def request_stop(self) -> None:
        self._stop.set()

    def join(self) -> None:
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def stop(self) -> None:
        """Called on app shutdown: the thread must not touch the store after
        the org closes it (a closed SQLite connection used from another
        thread can crash the process)."""
        self.request_stop()
        self.join()


def visible(org: Org, p: Principal, ev: StoredEvent) -> bool:
    spec = org.registry.aggregates.get(ev.aggregate_type)
    if spec is None:
        return p.allows(PERM_EVENTS_READ)
    return p.allows(spec.read_permission) or p.allows(PERM_EVENTS_READ)


def add_subscribe_route(app: FastAPI, org: Org) -> None:
    broadcaster = LogBroadcaster(org)
    app.state.broadcaster = broadcaster

    @app.websocket("/subscribe")
    async def subscribe(ws: WebSocket) -> None:
        await ws.accept()
        try:
            hello: dict[str, Any] = await asyncio.wait_for(ws.receive_json(), timeout=10)
            token = hello.get("token")
            auth = ws.headers.get("authorization", "")
            if not token and auth.lower().startswith("bearer "):
                token = auth[7:]
            if not token:
                raise AuthError("missing token")
            principal = await anyio.to_thread.run_sync(org.authenticator.authenticate, token)
            raw_after = hello.get("after", 0)
            after = None if raw_after is None else int(raw_after)
            flt = EventFilter(
                event_types=frozenset(hello.get("event_types") or ()),
                stream_types=frozenset(hello.get("aggregate_types") or ()),
                stream_ids=frozenset(hello.get("aggregate_ids") or ()),
            )
        except AuthError as e:
            await ws.send_json({"type": "error", "detail": f"unauthorized: {e}"})
            await ws.close(code=4401)
            return
        except Forbidden as e:  # NotAMember (D52)
            await ws.send_json({"type": "error", "detail": f"forbidden: {e}"})
            await ws.close(code=4403)
            return
        except (TimeoutError, ValueError, TypeError, KeyError) as e:
            await ws.send_json({"type": "error", "detail": f"bad subscribe request: {e}"})
            await ws.close(code=4400)
            return
        except WebSocketDisconnect:
            return

        broadcaster.ensure_started()
        if after is None:  # from now on
            after = await anyio.to_thread.run_sync(org.store.max_position)
        exp = principal.claims.get("exp")
        await ws.send_json({"type": "ready", "head": broadcaster.head})
        last_checkpoint_at = last_recheck_at = time.monotonic()
        # The client sends nothing after the hello (stray frames are ignored).
        # Watching for its disconnect lets an idle handler stop at once instead
        # of at its next send (otherwise server shutdown waits for it).
        gone = asyncio.create_task(_until_disconnect(ws))
        try:
            while True:
                if exp is not None and time.time() > float(exp) + org.settings.oidc_leeway_seconds:
                    await ws.send_json({"type": "error", "detail": "token expired"})
                    await ws.close(code=4401)
                    return
                # Revoked API tokens, suspended members and role changes (D52).
                if time.monotonic() - last_recheck_at > TOKEN_RECHECK_EVERY:
                    last_recheck_at = time.monotonic()
                    try:
                        principal = await anyio.to_thread.run_sync(org.authenticator.authenticate, token)
                    except AuthError as e:
                        await ws.send_json({"type": "error", "detail": f"unauthorized: {e}"})
                        await ws.close(code=4401)
                        return
                    except Forbidden as e:
                        await ws.send_json({"type": "error", "detail": f"forbidden: {e}"})
                        await ws.close(code=4403)
                        return
                # Read unfiltered pages so 'after' advances past filtered events.
                page = await anyio.to_thread.run_sync(org.store.read, after, BATCH)
                if page:
                    for ev in page:
                        if flt.matches(ev) and visible(org, principal, ev):
                            await ws.send_json({"type": "event", "event": _event_json(ev)})
                    after = page[-1].position
                    await ws.send_json({"type": "checkpoint", "position": after})
                    last_checkpoint_at = time.monotonic()
                    continue
                if time.monotonic() - last_checkpoint_at > CHECKPOINT_EVERY:
                    await ws.send_json({"type": "checkpoint", "position": after})
                    last_checkpoint_at = time.monotonic()
                pulse = asyncio.create_task(broadcaster.wait(after, timeout=1.0))
                await asyncio.wait({pulse, gone}, return_when=asyncio.FIRST_COMPLETED)
                if gone.done():
                    pulse.cancel()
                    return
        except (WebSocketDisconnect, RuntimeError):
            return
        finally:
            gone.cancel()


async def _until_disconnect(ws: WebSocket) -> None:
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return
