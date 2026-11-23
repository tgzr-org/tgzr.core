"""Benchmark (recorded, not a gate): appends per second, 1 and 8 writers.

Run from the root: ``uv run pytest -m slow -s packages/tgzr.orgs.eventstore/tests/test_benchmark.py``.
Each append is one command: one event in its own new stream, one transaction.
"""

from __future__ import annotations

import threading
import time

import pytest
from es_db import Db
from es_domain import ctx, task_stream
from tgzr.orgs.eventstore import AppendBatch

APPENDS = 400  # in total, split across the writers


def _run(db: Db, writers: int) -> float:
    store = db.store(db.engine(pool_size=writers + 2))
    per_writer = APPENDS // writers
    errors: list[BaseException] = []
    barrier = threading.Barrier(writers + 1)

    def writer(w: int) -> None:
        barrier.wait()
        try:
            for i in range(per_writer):
                store.append(AppendBatch((task_stream(f"b{writers}-{w}-{i}", 0, "x"),), ctx()))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(w,)) for w in range(writers)]
    for t in threads:
        t.start()
    barrier.wait()
    t0 = time.perf_counter()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0
    assert not errors, errors
    return per_writer * writers / elapsed


@pytest.mark.slow
@pytest.mark.parametrize("writers", [1, 8])
def test_appends_per_second(
    db: Db, writers: int, capsys: pytest.CaptureFixture[str], record_property: pytest.RecordProperty
) -> None:
    rate = _run(db, writers)
    record_property(f"appends_per_second_{db.backend}_{writers}", round(rate, 1))
    with capsys.disabled():
        print(f"\n[benchmark] {db.backend}: {writers} writer(s): {rate:,.0f} appends/s")
    assert rate > 0
