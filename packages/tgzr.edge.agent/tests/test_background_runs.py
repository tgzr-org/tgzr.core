"""Run records (V3-D52): their folders survive an agent restart, unknown runs are refused,
and the GC trims them."""

from __future__ import annotations

import os
import sys
import time

import pytest
from agent_fakes import FakeBuilder
from tgzr.edge.agent import Agent, TokenBroker
from tgzr.orgs.connect import MemoryTokenStore, Tokens


def test_a_run_record_survives_an_agent_restart(agent, fake_org, tmp_path):
    record = agent.spawn_command(fake_org.url, "e", [sys.executable, "-c", "import time; time.sleep(1)"])
    # another agent on the same home (the first one restarted): it never spawned the run
    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
    other = Agent(
        tmp_path / "home",
        broker=TokenBroker(tmp_path / "home" / "agent" / "locks", store=store),
        builder=FakeBuilder(),
        url="http://127.0.0.1:2",
    )
    seen = other.process(record.id)
    assert seen.ended_at is None and seen.entity_id == "e" and seen.argv[0] == sys.executable
    deadline = time.monotonic() + 30
    while other.process(record.id).ended_at is None:
        assert time.monotonic() < deadline, "the run did not end"
        time.sleep(0.1)
    agent.wait_all()


def test_unknown_runs_and_bad_entries_are_refused(agent, fake_org):
    with pytest.raises(KeyError):
        agent.process("0123456789abcdef")  # well formed, unknown
    with pytest.raises(KeyError):
        agent.process("../escape")
    with pytest.raises(ValueError, match="expected 'package.module:function'"):
        agent.spawn_command(fake_org.url, "e", [sys.executable, "-V"], entry="not an entry")


def test_the_gc_removes_old_run_folders_and_trims_long_logs(agent, tmp_path):
    from tgzr.edge.agent.gc import collect_runs

    long_ago = time.time() - 40 * 86400
    old = agent.runs_dir / "old"
    old.mkdir(parents=True)
    (old / "record.json").write_text("{}")
    os.utime(old / "record.json", (long_ago, long_ago))
    young = agent.runs_dir / "young"
    young.mkdir()
    (young / "output.log").write_bytes(b"a" * 3 * 1024**2 + b"THE END")
    running = agent.runs_dir / "running"
    running.mkdir()
    (running / "output.log").write_bytes(b"b" * 3 * 1024**2)
    os.utime(running / "output.log", (long_ago, long_ago))
    assert collect_runs(agent.runs_dir, running={"running"}, log_max_mb=1) == ["old"]
    log = (young / "output.log").read_bytes()
    assert log.startswith(b"[tgzr: the start of this log was removed") and log.endswith(b"THE END")
    assert len(log) < 1.1 * 1024**2 and (running / "output.log").stat().st_size == 3 * 1024**2
