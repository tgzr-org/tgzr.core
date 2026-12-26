"""The desktop token broker (identity.md "Desktop token broker", V3-D14).

The agent is the only owner of refresh tokens:

* **Sign-in:** PKCE with a loopback redirect, by ``tgzr.orgs.connect``'s
  :class:`~tgzr.orgs.connect.OrgConnection`. Tokens go to the OS keyring,
  one entry per org and home (``connect``'s :class:`KeyringTokenStore`: service
  ``tgzr.orgs.org``, key ``<org URL> home:<home folder>``, V3-D87): two homes of one
  OS user sign in to an org separately, as different people if need be.
* **Access tokens** are cached in memory per org and refreshed under **one
  lock per org** that holds across processes: a thread lock for this process,
  then a file lock in ``<home>/agent/locks``. Whoever gets the lock second
  reloads the keyring entry and finds the token the first one stored, so two
  processes asking at the same moment cause one refresh. The keyring entry
  therefore also carries the latest access token: that is how a second
  process sees it without the home holding a secret.
* Signing out removes the keyring entry and the cached token.
"""

from __future__ import annotations

import hashlib
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from filelock import FileLock
from tgzr.orgs.connect import KeyringTokenStore, LoginError, OrgConnection, Tokens, TokenStore

from .org_api import OrgUnreachable

__all__ = ["NotSignedIn", "TokenBroker"]


class NotSignedIn(LoginError):
    pass


def _key(org: str) -> str:
    return org.rstrip("/")


class TokenBroker:
    def __init__(
        self,
        locks_dir: Path,
        *,
        store: TokenStore | None = None,
        http: httpx.Client | None = None,
        connection_factory: Callable[[str], OrgConnection] | None = None,
        lock_timeout: float = 60,
        signed_in_ttl: float = 30,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.locks_dir = locks_dir
        self.store: TokenStore = store if store is not None else KeyringTokenStore()
        self.http = http or httpx.Client(timeout=15)
        self._factory = connection_factory
        self._connections: dict[str, OrgConnection] = {}
        self._memory: dict[str, Tokens] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self.lock_timeout = lock_timeout
        # signed_in answers (org -> (answer, when)): GET /clients asks for every org on each
        # poll, and a keyring read can take tens of ms. This broker's own sign in, sign out
        # and token reads update it; changes made elsewhere (another program, an expired
        # session) show within signed_in_ttl seconds.
        self._signed_in: dict[str, tuple[bool, float]] = {}
        self._pending: dict[str, threading.Event] = {}  # org -> the cancel of its waiting browser sign-in
        self.signed_in_ttl = signed_in_ttl
        self.clock = clock
        self.refreshes = 0  # how many refreshes this broker made (diagnostics, tests)

    def connection(self, org: str) -> OrgConnection:
        org = _key(org)
        with self._guard:
            conn = self._connections.get(org)
            if conn is None:
                conn = (
                    self._factory(org) if self._factory else OrgConnection(org, token_store=self.store, http=self.http)
                )
                self._connections[org] = conn
            return conn

    def _thread_lock(self, org: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(org, threading.Lock())

    def _file_lock(self, org: str) -> FileLock:
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(org.encode()).hexdigest()[:24]
        return FileLock(str(self.locks_dir / f"token-{digest}.lock"), timeout=self.lock_timeout)

    # -- tokens ---------------------------------------------------------------

    def signed_in(self, org: str) -> bool:
        """Whether tokens are stored for ``org`` (cached, see ``signed_in_ttl``)."""
        org = _key(org)
        cached = self._signed_in.get(org)
        if cached is not None and self.clock() - cached[1] < self.signed_in_ttl:
            return cached[0]
        return self._remember(org, self.store.load(org) is not None)

    def _remember(self, org: str, signed_in: bool) -> bool:
        self._signed_in[org] = (signed_in, self.clock())
        return signed_in

    def access_token(self, org: str) -> str:
        """A valid access token for ``org`` (refreshed once across processes when expired)."""
        org = _key(org)
        cached = self._memory.get(org)
        if cached is not None and not cached.expired():
            return cached.access_token
        with self._thread_lock(org), self._file_lock(org):
            tokens = self.store.load(org)
            self._remember(org, tokens is not None)
            if tokens is None:
                raise NotSignedIn(f"not signed in to {org}: run `tgzr signin --org {org}`")
            if tokens.expired():
                if not tokens.refresh_token:
                    raise NotSignedIn(f"the session with {org} expired: sign in again")
                tokens = self._refresh(org, tokens.refresh_token)
                self.store.save(org, tokens)
                self.refreshes += 1
            self._memory[org] = tokens
            return tokens.access_token

    def _refresh(self, org: str, refresh_token: str) -> Tokens:
        """The refresh grant, under the org's lock. The IdP refusing the refresh token
        (expired, revoked, rotated by another program: a 4xx) ends the session: the dead
        tokens are removed and the caller is told to sign in again, instead of every call
        failing on the same token. The IdP out of reach, or asking to try later (429: it
        limits or blocks this IP, whatever the token), leaves the tokens alone."""
        try:
            conn = self.connection(org)
            return conn._token_request(  # pyright: ignore[reportPrivateUsage] - connect's refresh grant
                {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": conn.client_id}
            )
        except httpx.TransportError as e:
            raise OrgUnreachable(f"the sign-in service of {org} cannot be reached: {e}") from e
        except LoginError as e:
            if not 400 <= e.status < 500 or e.status in (408, 429):
                raise OrgUnreachable(f"the sign-in service of {org} failed: {e}") from e
            self.store.delete(org)
            self._memory.pop(org, None)
            self._remember(org, False)
            reason = f" ({e.error})" if e.error else ""
            raise NotSignedIn(f"the session with {org} expired{reason}: sign in again") from e

    def invalidate(self, org: str, token: str | None = None) -> None:
        """The org refused ``token`` (default: the cached one): the next call refreshes.
        A newer token another process stored meanwhile is left alone."""
        org = _key(org)
        with self._thread_lock(org), self._file_lock(org):
            refused = token or (self._memory[org].access_token if org in self._memory else None)
            self._memory.pop(org, None)
            tokens = self.store.load(org)
            if tokens is not None and tokens.access_token == refused:
                tokens.expires_at = 0.0
                self.store.save(org, tokens)

    def sign_in(self, org: str, open_browser: Callable[[str], Any] = webbrowser.open, timeout: float = 300) -> None:
        """Sign in through the browser. A newer sign-in to the same org cancels this one
        (:class:`SignInCancelled`), and so do :meth:`cancel_sign_in` and
        :meth:`cancel_sign_ins`: a provider that refuses the redirect never comes back.
        The browser wait holds no lock: token reads for the org go on meanwhile."""
        org = _key(org)
        cancel = threading.Event()
        with self._guard:
            previous = self._pending.get(org)
            if previous is not None:
                previous.set()
            self._pending[org] = cancel
        try:
            tokens = self.connection(org).login(open_browser=open_browser, timeout=timeout, cancel=cancel)
        finally:
            with self._guard:
                if self._pending.get(org) is cancel:
                    del self._pending[org]
        with self._thread_lock(org), self._file_lock(org):
            self._memory[org] = tokens
            self._remember(org, True)

    def cancel_sign_in(self, org: str) -> bool:
        """Stop waiting for ``org``'s browser sign-in; whether one was waiting."""
        with self._guard:
            pending = self._pending.pop(_key(org), None)
        if pending is not None:
            pending.set()
        return pending is not None

    def cancel_sign_ins(self) -> None:
        """Stop every browser sign-in (the agent stops: none may hold its server)."""
        with self._guard:
            pending, self._pending = list(self._pending.values()), {}
        for event in pending:
            event.set()

    def sign_out(self, org: str) -> None:
        org = _key(org)
        with self._thread_lock(org), self._file_lock(org):
            self._memory.pop(org, None)
            self.store.delete(org)
            self._remember(org, False)
