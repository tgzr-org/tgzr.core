"""The token broker: one refresh per org, across threads and processes."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from agent_fakes import FakeOrg, FileTokenStore
from tgzr.edge.agent import NotSignedIn, TokenBroker
from tgzr.orgs.connect import LoginError, MemoryTokenStore, Tokens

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


def test_each_home_keeps_its_own_sign_in_to_an_org(tmp_path, fake_org, memory_keyring):
    """V3-D87: two homes of one OS user, signed in to one org as two people, keep both."""
    from tgzr.edge.agent import Agent

    first, second = Agent(tmp_path / "home-a"), Agent(tmp_path / "home-b")
    first.broker.store.save(fake_org.url, Tokens(access_token="alice", expires_at=9e12, refresh_token="ra"))
    assert not second.broker.signed_in(fake_org.url)
    second.broker.store.save(fake_org.url, Tokens(access_token="ben", expires_at=9e12, refresh_token="rb"))
    assert first.broker.access_token(fake_org.url) == "alice"
    assert second.broker.access_token(fake_org.url) == "ben"
    assert sorted(memory_keyring.data) == [
        ("tgzr.orgs.org", f"{fake_org.url} home:{(tmp_path / 'home-a').resolve()}"),
        ("tgzr.orgs.org", f"{fake_org.url} home:{(tmp_path / 'home-b').resolve()}"),
    ]
    second.broker.sign_out(fake_org.url)
    assert first.broker.access_token(fake_org.url) == "alice"  # signing out of one home only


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


@pytest.mark.parametrize("status", [503, 429])  # 429: the IdP limits or blocks this IP
def test_the_sign_in_service_failing_keeps_the_session(tmp_path, fake_org, status):
    from tgzr.edge.agent.org_api import OrgUnreachable

    store = MemoryTokenStore()
    store.save(fake_org.url, _expired())
    broker = TokenBroker(tmp_path / "locks", store=store)
    fake_org.refuse_refresh = (status, {"error": "temporarily_unavailable"})
    with pytest.raises(OrgUnreachable, match="sign-in service"):
        broker.access_token(fake_org.url)
    assert store.load(fake_org.url) is not None
    fake_org.refuse_refresh = None
    assert broker.access_token(fake_org.url) == "access-1"


class _WaitingConnection:
    """A browser sign-in that never comes back (the provider refused the redirect URI),
    except the ``answer_from``-th one and later, which sign in at once."""

    def __init__(self, answer_from: int = 2) -> None:
        self.answer_from = answer_from
        self.calls = 0
        self.waiting = threading.Event()

    def login(self, open_browser, timeout, cancel):
        from tgzr.orgs.connect import SignInCancelled

        self.calls += 1
        if self.calls >= self.answer_from:
            return Tokens(access_token="signed-in", expires_at=9e12, refresh_token="r")
        self.waiting.set()
        if cancel.wait(10):
            raise SignInCancelled("sign-in cancelled")
        raise AssertionError("never cancelled")


def _sign_in_in_thread(broker, org):
    errors: list[Exception] = []

    def run():
        try:
            broker.sign_in(org)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=run)
    t.start()
    return t, errors


def test_a_newer_sign_in_replaces_a_waiting_one_and_token_reads_do_not_wait(tmp_path):
    from tgzr.orgs.connect import SignInCancelled

    org = "https://org.test"
    conn = _WaitingConnection()
    broker = TokenBroker(tmp_path / "locks", store=MemoryTokenStore(), connection_factory=lambda _o: conn)
    first, errors = _sign_in_in_thread(broker, org)
    assert conn.waiting.wait(5)
    started = time.monotonic()
    with pytest.raises(NotSignedIn):  # the waiting sign-in holds no lock
        broker.access_token(org)
    assert time.monotonic() - started < 1
    broker.sign_in(org)  # the second click
    first.join(5)
    assert not first.is_alive() and len(errors) == 1 and isinstance(errors[0], SignInCancelled)
    assert broker.access_token(org) == "signed-in"


def test_cancel_sign_in_and_cancel_sign_ins_stop_the_wait(tmp_path):
    from tgzr.orgs.connect import SignInCancelled

    conn = _WaitingConnection(answer_from=99)
    broker = TokenBroker(tmp_path / "locks", store=MemoryTokenStore(), connection_factory=lambda _o: conn)
    assert broker.cancel_sign_in("https://a.test") is False  # nothing waits
    t, errors = _sign_in_in_thread(broker, "https://a.test")
    assert conn.waiting.wait(5)
    assert broker.cancel_sign_in("https://a.test/") is True
    t.join(5)
    assert isinstance(errors[0], SignInCancelled)
    conn.waiting.clear()
    t, errors = _sign_in_in_thread(broker, "https://b.test")
    assert conn.waiting.wait(5)
    broker.cancel_sign_ins()  # the agent stops
    t.join(5)
    assert isinstance(errors[0], SignInCancelled)


class _KnownUser:
    """Connections of a user the provider knows; ``refuses``: the orgs where it does not work."""

    def __init__(self, *refuses: str) -> None:
        self.refuses = refuses
        self.store: MemoryTokenStore | None = None
        self.calls: list[tuple[str, bool]] = []
        self.release = threading.Event()  # the orgs the apps use wait for it

    def __call__(self, org: str):
        def login(cancel, open_browser, timeout, tab=None, silent=False):
            self.calls.append((org, silent))
            if silent:
                assert self.release.wait(10)
            if org in self.refuses:
                raise LoginError("login_required")
            tokens = Tokens(access_token=f"token of {org}", expires_at=9e12)
            if self.store is not None:  # as OrgConnection.login does
                self.store.save(org, tokens)
            return tokens

        return SimpleNamespace(login=login)


def test_the_orgs_the_apps_use_are_signed_in_to_as_well(tmp_path):
    home, points, down, known = (f"https://{n}.test" for n in ("home", "points", "down", "known"))
    user, store = _KnownUser(down), MemoryTokenStore()
    user.store = store
    broker = TokenBroker(tmp_path / "locks", store=store, connection_factory=user)
    broker.connected_orgs = lambda org: [down, points + "/", known, points, home]
    store.save(known, Tokens(access_token="already", expires_at=9e12))
    broker.sign_in(home)
    assert broker.access_token(home) == f"token of {home}"  # at once: the others come after
    with pytest.raises(NotSignedIn):
        broker.access_token(points)
    user.release.set()
    deadline = time.monotonic() + 10
    while store.load(points) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert broker.access_token(points) == f"token of {points}" and broker.access_token(known) == "already"
    assert user.calls == [(home, False), (down, True), (points, True)]  # one that fails stops nothing
    # Connecting to such an org goes no further.
    user.calls.clear()
    broker.sign_in(points, connected=False)
    assert user.calls == [(points, False)]


def test_a_home_org_that_does_not_tell_its_connections_is_signed_in_to_all_the_same(tmp_path):
    user = _KnownUser()
    broker = TokenBroker(tmp_path / "locks", store=MemoryTokenStore(), connection_factory=user)

    def fails(_org: str) -> list[str]:
        raise RuntimeError("the org is down")

    broker.connected_orgs = fails
    broker.sign_in("https://home.test")
    assert broker.access_token("https://home.test") and user.calls == [("https://home.test", False)]
