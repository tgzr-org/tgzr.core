"""GC rules and UI environments (current, previous, failing, pending)."""

from __future__ import annotations

import json
import time

import pytest
from agent_fakes import FakeBuilder
from tgzr.edge.agent import BuildRequest, ClientStartFailed, EnvStore, UiEnvironments, collect

LOCK = "iniconfig==2.0.0 --hash=sha256:00\n"


def h(n: int) -> str:
    return f"{n:02d}" + "f" * 62


def _age(store: EnvStore, lock_hash: str, days: float) -> None:
    info = store.get(lock_hash)
    assert info is not None
    data = info.to_json()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - days * 86400))
    data["last_used_at"] = data["created_at"] = stamp
    (info.path / "env.json").write_text(json.dumps(data))


def test_gc_keeps_in_use_pinned_recent_and_ui(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=FakeBuilder())
    for n in range(1, 7):
        store.ensure(BuildRequest(h(n), LOCK))
    for n in (1, 2, 3, 4, 5):
        _age(store, h(n), 40 + n)  # older than ENV_KEEP_DAYS; 5 is the oldest
    store.pin(h(2))
    result = collect(store, in_use={h(1)}, ui={h(3)}, budget_gb=0)
    assert result.kept[h(1)] == ["in use"]
    assert result.kept[h(2)] == ["pinned"]
    assert result.kept[h(3)] == ["UI environment"]
    assert result.kept[h(6)] == ["recent"]
    assert result.removed == [h(5), h(4)]  # least recently used first
    assert store.get(h(4)) is None and not store.folder(h(4)).exists()


def test_gc_respects_the_budget(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=FakeBuilder())
    for n in (1, 2, 3):
        store.ensure(BuildRequest(h(n), LOCK))
        _age(store, h(n), 100 - n)  # 1 is the oldest
    size = store.get(h(1)).size  # type: ignore[union-attr]
    budget_gb = (2 * size + 1) / 1024**3  # room for two
    result = collect(store, budget_gb=budget_gb)
    assert result.removed == [h(1)]
    assert sorted(result.kept) == [h(2), h(3)]
    assert collect(store, budget_gb=20, dry_run=True).removed == []


def test_gc_removes_failed_builds(tmp_path):
    builder = FakeBuilder()
    store = EnvStore(tmp_path / "envs", builder=builder)
    builder.fail = "boom"
    with pytest.raises(Exception):  # noqa: B017
        store.ensure(BuildRequest(h(1), LOCK))
    assert collect(store).removed == [h(1)]


@pytest.fixture
def ui(tmp_path):
    store = EnvStore(tmp_path / "envs", builder=FakeBuilder())
    return UiEnvironments(tmp_path / "agent" / "ui", store)


ORG = "https://org.example"


def test_a_client_starts_from_a_lock_hash_environment(ui):
    ui.set_current(ORG, BuildRequest(h(1), LOCK))
    started = []
    result, fell_back = ui.start(ORG, lambda env: started.append(env) or env.lock_hash)
    assert result == h(1) and not fell_back
    assert started[0].path == ui.store.folder(h(1)) and started[0].python is not None
    assert ui.protected() == {h(1)}


def test_a_failing_new_environment_falls_back_to_the_previous_one(ui):
    ui.set_current(ORG, BuildRequest(h(1), LOCK))
    ui.set_current(ORG, BuildRequest(h(2), LOCK))
    assert ui.chain(ORG).current == h(2) and ui.chain(ORG).previous == h(1)

    def starter(env):
        if env.lock_hash == h(2):
            raise ClientStartFailed("--check failed")
        return env.lock_hash

    assert ui.start(ORG, starter) == (h(1), True)
    chain = ui.chain(ORG)
    assert chain.current == h(1) and chain.previous is None and chain.failing == [h(2)]
    assert ui.prefetch(ORG, BuildRequest(h(2), LOCK)) is None  # a failing hash is not offered again
    # Falls back once only: with no previous left, the failure is reported.
    with pytest.raises(ClientStartFailed, match="no previous"):
        ui.start(ORG, lambda env: (_ for _ in ()).throw(ClientStartFailed("broken")))


def test_first_sign_in_does_not_force_a_restart(ui):
    # Before sign-in: the client alone.
    ui.set_current(ORG, BuildRequest(h(1), LOCK))
    running, _ = ui.start(ORG, lambda env: env.lock_hash)
    # At first sign-in: the org's UI lock builds in the background.
    done = []
    ui.prefetch_in_background(ORG, BuildRequest(h(2), LOCK), lambda info, err: done.append((info, err))).join(5)
    info, err = done[0]
    assert err is None and info is not None and info.ready
    chain = ui.chain(ORG)
    assert chain.current == h(1) == running  # nothing switched under the running client
    assert chain.pending == h(2)  # offered
    assert ui.protected() == {h(1), h(2)}
    # The user accepts: the next start uses it.
    assert ui.accept_pending(ORG) == h(2)
    assert ui.start(ORG, lambda env: env.lock_hash) == (h(2), False)
    assert ui.chain(ORG).previous == h(1)
