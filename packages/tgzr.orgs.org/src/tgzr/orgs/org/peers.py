"""What this org reads from other orgs: their installed modules, and the keys with which they sign
their calls (V3-D90) and their modules' statements (V3-D89). Both are published without
authentication, and kept a while. The key of an org linked with a code is the one kept with the
link: its address is never asked. Which org to believe is the caller's decision."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
from tgzr.orgs.org.service_tokens import ServiceTokenError, UnknownKey, public_jwk, verify_statement

MODULES_TTL = 60.0  # seconds
KEYS_TTL = 600.0
KEYS_RETRY = 10.0  # something signed with an unknown key reads the keys again, at most this often
# A link request makes this org call an address anyone may give (V3-D90): the answer is limited.
MAX_ANSWER = 1_000_000  # bytes
MAX_SECONDS = 10.0
MAX_KEPT = 1000  # addresses


class OrgUnreachable(Exception):
    """Another org did not answer (or not as an org does)."""


class PeerFacts:
    def __init__(self, org: Any) -> None:
        self._org = org
        self._lock = threading.Lock()
        self._modules: dict[str, tuple[float, dict[str, str]]] = {}
        self._keys: dict[str, tuple[float, dict[str, Any]]] = {}

    def _get(self, url: str) -> dict[str, Any]:
        deadline, content = time.monotonic() + MAX_SECONDS, b""
        try:
            with self._org.links.http.stream("GET", url, timeout=MAX_SECONDS) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes():
                    content += chunk
                    if len(content) > MAX_ANSWER or time.monotonic() > deadline:
                        raise OrgUnreachable(f"{url} cannot be read: its answer is too long")
            body = json.loads(content)
        except (httpx.HTTPError, ValueError) as e:
            raise OrgUnreachable(f"{url} cannot be read: {e}") from e
        if not isinstance(body, dict):
            raise OrgUnreachable(f"{url} did not answer as an org does")
        return body

    def modules(self, url: str) -> dict[str, str]:
        url = url.rstrip("/")
        with self._lock:
            hit = self._modules.get(url)
        if hit is not None and time.monotonic() - hit[0] < MODULES_TTL:
            return dict(hit[1])
        found = {str(m["namespace"]): str(m.get("version", "")) for m in self._get(url + "/info").get("modules") or []}
        with self._lock:
            self._modules[url] = (time.monotonic(), found)
        return dict(found)

    def _jwks(self, url: str, max_age: float) -> dict[str, Any]:
        with self._lock:
            hit = self._keys.get(url)
        if hit is not None and time.monotonic() - hit[0] < max_age:
            return hit[1]
        keys = self._get(url + "/.well-known/jwks.json")
        with self._lock:
            self._keys.pop(url, None)
            self._keys[url] = (time.monotonic(), keys)
            while len(self._keys) > MAX_KEPT:
                del self._keys[next(iter(self._keys))]  # the oldest read
        return keys

    def check(self, url: str, verify: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
        """``verify`` with the keys at the address ``url``, read again when it finds its key is
        not among them (:class:`UnknownKey`)."""
        try:
            return verify(self._jwks(url, KEYS_TTL))
        except UnknownKey:  # replaced since the keys were read
            return verify(self._jwks(url, KEYS_RETRY))

    def verify(self, token: str, *, org: str, module: str) -> dict[str, Any]:
        from tgzr.orgs.org.modules.api import CommandRejected

        own, org = self._org.links.own_url, org.rstrip("/")

        def verify(keys: dict[str, Any]) -> dict[str, Any]:
            return verify_statement(token, keys, issuer=org, audience=own, module=module)

        try:
            if org == own:
                return verify({"keys": [self._org.service_tokens.jwk()]})
            link = self._org.link_book.established_with(org)
            if link is not None and link.peer_key:
                return verify({"keys": [public_jwk(link.peer_key)]})
            return self.check(org, verify)
        except ServiceTokenError as e:
            raise CommandRejected(str(e), reason="invalid_statement") from e
