"""What this org reads from other orgs for its modules (module API 3.1, V3-D89): their installed
modules and the keys their statements are signed with. Both are published without authentication,
and kept a while. Which org to believe is the module's decision."""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx
from tgzr.orgs.org.service_tokens import ServiceTokenError, UnknownKey, verify_statement

MODULES_TTL = 60.0  # seconds
KEYS_TTL = 600.0
KEYS_RETRY = 10.0  # a statement signed with an unknown key reads the keys again, at most this often


class OrgUnreachable(Exception):
    """Another org did not answer (or not as an org does)."""


class PeerFacts:
    def __init__(self, org: Any) -> None:
        self._org = org
        self._lock = threading.Lock()
        self._modules: dict[str, tuple[float, dict[str, str]]] = {}
        self._keys: dict[str, tuple[float, dict[str, Any]]] = {}

    def _get(self, url: str) -> dict[str, Any]:
        try:
            r = self._org.links.http.get(url, timeout=10)
            r.raise_for_status()
            body = r.json()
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
            self._keys[url] = (time.monotonic(), keys)
        return keys

    def verify(self, token: str, *, org: str, module: str) -> dict[str, Any]:
        from tgzr.orgs.org.modules.api import CommandRejected

        own, org = self._org.links.own_url, org.rstrip("/")

        def check(keys: dict[str, Any]) -> dict[str, Any]:
            return verify_statement(token, keys, issuer=org, audience=own, module=module)

        try:
            if org == own:
                return check({"keys": [self._org.service_tokens.jwk()]})
            try:
                return check(self._jwks(org, KEYS_TTL))
            except UnknownKey:  # replaced since the keys were read
                return check(self._jwks(org, KEYS_RETRY))
        except ServiceTokenError as e:
            raise CommandRejected(str(e), reason="invalid_statement") from e
