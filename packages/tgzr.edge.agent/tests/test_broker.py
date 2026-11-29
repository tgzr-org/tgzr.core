"""The token broker: one refresh per org, across threads and processes."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from agent_fakes import FakeOrg, FileTokenStore
from tgzr.edge.agent import NotSignedIn, TokenBroker
from tgzr.orgs.connect import MemoryTokenStore, Tokens

HERE = Path(__file__).parent


@pytest.fixture
def slow_org():
    org = FakeOrg(refresh_delay=0.5)
    yield org
    org.stop()


def _expired() -> Tokens:
    return Tokens(access_token="old", expires_at=0, refresh_token="refresh-0")


def test_two_processes_asking_at_the_same_moment_cause_one_refresh(tmp_path, slow_org):
    """The regression test for the cross-process refresh race (M4 acceptance)."""
    store_file = tmp_path / "tokens.json"
    FileTokenStore(store_file).save(slow_org.url, _expired())
    go = tmp_path / "go"
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                str(HERE / "agent_broker_proc.py"),
                str(tmp_path / "locks"),
                str(store_file),
                slow_org.url,
                str(go),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    for p in procs:
        assert p.stdout is not None and p.stdout.readline().strip() == "ready"
    go.touch()
    outputs = []
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        outputs.append(out.strip())
    assert slow_org.refreshes == 1
    assert outputs == ["access-1", "access-1"]
    assert FileTokenStore(store_file).load(slow_org.url).refresh_token == "refresh-1"  # type: ignore[union-attr]


def test_threads_share_one_refresh_and_the_memory_cache(tmp_path, slow_org):
    store = MemoryTokenStore()
    store.save(slow_org.url, _expired())
    broker = TokenBroker(tmp_path / "locks", store=store)
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(broker.access_token(slow_org.url))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == ["access-1"] * 4 and slow_org.refreshes == 1 and broker.refreshes == 1
    started = time.monotonic()
    assert broker.access_token(slow_org.url + "/") == "access-1"  # from memory: no lock, no refresh
    assert time.monotonic() - started < 0.4


def test_invalidate_refreshes_once_and_keeps_newer_tokens(tmp_path, fake_org):
    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="a", expires_at=9e12, refresh_token="r"))
    broker = TokenBroker(tmp_path / "locks", store=store)
    assert broker.access_token(fake_org.url) == "a"
    broker.invalidate(fake_org.url, "stale-token-of-someone-else")
    assert broker.access_token(fake_org.url) == "a" and fake_org.refreshes == 0
    broker.invalidate(fake_org.url, "a")
    assert broker.access_token(fake_org.url) == "access-1"
    assert fake_org.refreshes == 1


def test_not_signed_in_and_sign_out(tmp_path, fake_org):
    store = MemoryTokenStore()
    now = [0.0]
    broker = TokenBroker(tmp_path / "locks", store=store, clock=lambda: now[0])
    with pytest.raises(NotSignedIn, match="tgzr signin"):
        broker.access_token(fake_org.url)
    store.save(fake_org.url, Tokens(access_token="a", expires_at=9e12, refresh_token="r"))  # another program
    assert not broker.signed_in(fake_org.url)  # the cached answer, for signed_in_ttl seconds
    now[0] += broker.signed_in_ttl
    assert broker.signed_in(fake_org.url)
    broker.access_token(fake_org.url)
    broker.sign_out(fake_org.url)
    assert not broker.signed_in(fake_org.url)
    with pytest.raises(NotSignedIn):
        broker.access_token(fake_org.url)


def test_refresh_tokens_live_in_the_keyring_one_entry_per_org(tmp_path, fake_org, memory_keyring):
    broker = TokenBroker(tmp_path / "locks")  # the real KeyringTokenStore, over the fake keyring
    broker.store.save(fake_org.url, _expired())
    assert broker.access_token(fake_org.url) == "access-1"
    assert list(memory_keyring.data) == [("tgzr.orgs.org", fake_org.url)]
    assert not list((tmp_path / "locks").glob("*.json"))  # no token on disk


class CountingStore(MemoryTokenStore):
    def __init__(self):
        super().__init__()
        self.loads = 0

    def load(self, org_url):
        self.loads += 1
        return super().load(org_url)


def test_signed_in_is_cached_and_follows_this_brokers_sign_in_and_out(tmp_path, fake_org):
    store = CountingStore()
    now = [0.0]
    broker = TokenBroker(tmp_path / "locks", store=store, clock=lambda: now[0])
    assert [broker.signed_in(fake_org.url) for _ in range(5)] == [False] * 5
    assert store.loads == 1  # one keyring read for the poll's repeated questions
    store.save(fake_org.url, Tokens(access_token="a", expires_at=9e12, refresh_token="r"))
    broker.access_token(fake_org.url)  # reading the tokens refreshes the answer
    assert broker.signed_in(fake_org.url)
    broker.sign_out(fake_org.url)
    loads = store.loads
    assert not broker.signed_in(fake_org.url) and store.loads == loads  # known without a read


def test_a_refused_refresh_token_ends_the_session(tmp_path, fake_org):
    """The IdP refusing the refresh token (expired, revoked): not signed in, the dead
    tokens removed, instead of an unexpected error behind every call (an agent 500)."""
    store = MemoryTokenStore()
    store.save(fake_org.url, _expired())
    broker = TokenBroker(tmp_path / "locks", store=store)
    fake_org.refuse_refresh = (400, {"error": "invalid_grant", "error_description": "The refresh token is malformed"})
    with pytest.raises(NotSignedIn, match=r"expired \(invalid_grant\): sign in again"):
        broker.access_token(fake_org.url)
    assert store.load(fake_org.url) is None and not broker.signed_in(fake_org.url)
    with pytest.raises(NotSignedIn, match="tgzr signin"):
        broker.access_token(fake_org.url)


def test_the_sign_in_service_failing_keeps_the_session(tmp_path, fake_org):
    from tgzr.edge.agent.org_api import OrgUnreachable

    store = MemoryTokenStore()
    store.save(fake_org.url, _expired())
    broker = TokenBroker(tmp_path / "locks", store=store)
    fake_org.refuse_refresh = (503, {"error": "temporarily_unavailable"})
    with pytest.raises(OrgUnreachable, match="sign-in service"):
        broker.access_token(fake_org.url)
    assert store.load(fake_org.url) is not None
    fake_org.refuse_refresh = None
    assert broker.access_token(fake_org.url) == "access-1"
