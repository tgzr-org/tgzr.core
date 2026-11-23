"""The library is synchronous; the org is async (FastAPI). Commands run in
worker threads via ``anyio.to_thread``. This checks that concurrent commands
all succeed on both backends and that the event loop stays responsive."""

from __future__ import annotations

import asyncio
import time

import anyio
from org_spike.task import Task
from org_testing import command_context

N = 60


async def test_concurrent_commands_through_thread_bridge(store, ctx):
    def create(i: int) -> int:
        with command_context(ctx):
            t = Task(title=f"a{i}")
            t.rename(f"b{i}")
            return store.save(t)

    lags: list[float] = []
    stop = asyncio.Event()

    async def heartbeat() -> None:
        while not stop.is_set():
            t0 = time.monotonic()
            await asyncio.sleep(0.005)
            lags.append(time.monotonic() - t0 - 0.005)

    hb = asyncio.create_task(heartbeat())
    limiter = anyio.CapacityLimiter(20)
    started = time.monotonic()
    positions = await asyncio.gather(*(anyio.to_thread.run_sync(create, i, limiter=limiter) for i in range(N)))
    elapsed = time.monotonic() - started
    stop.set()
    await hb

    assert len(set(positions)) == N, "each command got its own last position"
    events = store.read(after=0, limit=10_000)
    assert len(events) == 2 * N
    assert [e.position for e in events] == sorted(e.position for e in events)
    # The loop was never blocked by database work: a blocked loop lags by the
    # whole run. Short stalls happen when many threads share the GIL (a full test
    # session on Windows), so the bound is relative to the run's length.
    assert max(lags) < max(0.25, 0.5 * elapsed), (max(lags), elapsed)
