"""The few calls a process started by the TGZR agent makes to it (V3-D54).

The agent starts DCCs and scripts with ``TGZR_AGENT_URL`` and
``TGZR_AGENT_SECRET``: :class:`AgentLink` reads them, and :class:`AgentTokens`
is a :class:`~tgzr.orgs.connect.TokenSource` asking the agent's token broker
(V3-D14), so the process acts as the member who started it.
Used by ``tgzr.dcc.core`` (inside DCCs) and :mod:`tgzr.orgs.connect.script`.
"""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping
from typing import Any, cast

__all__ = ["AgentLink", "AgentTokens"]


class AgentLink:
    """The few agent calls a DCC makes (``TGZR_AGENT_URL`` / ``TGZR_AGENT_SECRET``):
    tokens from the broker, and runs (relaunch in another context)."""

    def __init__(self, url: str, secret: str, http: Any = None) -> None:
        self.url = url.rstrip("/")
        self.secret = secret
        self._http = http

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> AgentLink | None:
        env = os.environ if environ is None else environ
        url, secret = env.get("TGZR_AGENT_URL"), env.get("TGZR_AGENT_SECRET")
        return cls(url, secret) if url and secret else None

    @property
    def http(self) -> Any:
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=3600)
        return self._http

    def _json(self, method: str, path: str, body: Any = None) -> Any:
        r = self.http.request(method, self.url + path, json=body, headers={"Authorization": f"Bearer {self.secret}"})
        try:
            payload = r.json()
        except ValueError:
            payload = {"error": r.text.strip()}
        if r.status_code >= 400:
            message: Any = cast("dict[str, Any]", payload).get("error") if isinstance(payload, dict) else None
            raise RuntimeError(str(message or r.status_code))
        return payload

    def token(self, org: str) -> str:
        slug = urllib.parse.quote(urllib.parse.urlparse(org).netloc or org, safe="")
        return self._json("GET", f"/tokens/{slug}?{urllib.parse.urlencode({'org': org})}")["access_token"]

    def invalidate(self, org: str, token: str | None) -> None:
        self._json("POST", "/tokens/invalidate", {"org": org, "token": token or ""})

    def run(self, body: Mapping[str, Any]) -> dict[str, Any]:
        return self._json("POST", "/run", dict(body))


class AgentTokens:
    """A ``tgzr.orgs.connect.TokenSource`` asking the agent's broker."""

    def __init__(self, agent: AgentLink, org: str) -> None:
        self.agent = agent
        self.org = org
        self._last: str | None = None

    def access_token(self) -> str:
        self._last = self.agent.token(self.org)
        return self._last

    def invalidate(self) -> None:
        self.agent.invalidate(self.org, self._last)
        self._last = None
