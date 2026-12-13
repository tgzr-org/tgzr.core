"""Calling the agent: :class:`AgentClient`, and :class:`BrokerTokenSource`,
the ``tgzr.orgs.connect`` token source of processes the agent started
(``OrgSession(url, BrokerTokenSource.from_env())``)."""

from __future__ import annotations

import json
import os
import urllib.parse
from collections.abc import Callable, Iterator, Mapping
from typing import Any

import httpx

__all__ = ["AgentClient", "AgentError", "BrokerTokenSource"]


class AgentError(Exception):
    def __init__(self, message: str, status: int = 0, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


class AgentClient:
    def __init__(self, url: str, secret: str, http: httpx.Client | None = None, timeout: float = 3600) -> None:
        self.url = url.rstrip("/")
        self.secret = secret
        self.http = http or httpx.Client(timeout=timeout)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> AgentClient:
        env = os.environ if environ is None else environ
        url, secret = env.get("TGZR_AGENT_URL"), env.get("TGZR_AGENT_SECRET")
        if not url or not secret:
            raise AgentError("not started by the TGZR agent (TGZR_AGENT_URL / TGZR_AGENT_SECRET are not set)")
        return cls(url, secret)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.secret}"}

    def _json(self, method: str, path: str, body: Any = None) -> Any:
        r = self.http.request(method, self.url + path, json=body, headers=self._headers())
        try:
            payload = r.json()
        except ValueError:
            payload = {"error": r.text.strip()}
        if r.status_code >= 400:
            message = payload.get("error") if isinstance(payload, dict) else None
            raise AgentError(str(message or r.text.strip() or r.status_code), r.status_code, payload)
        return payload

    def token(self, org: str, audience: str | None = None, for_app: str | None = None) -> str:
        """An access token for ``org``. ``for_app``: another org's token through a service
        connection that the calling client's org declares for that app (cross-org.md)."""
        params = {
            "org": org,
            **({"audience": audience} if audience else {}),
            **({"for_app": for_app} if for_app else {}),
        }
        slug = urllib.parse.quote(urllib.parse.urlparse(org).netloc or org, safe="")
        return self._json("GET", f"/tokens/{slug}?{urllib.parse.urlencode(params)}")["access_token"]

    def invalidate(self, org: str, token: str | None, for_app: str | None = None) -> None:
        self._json("POST", "/tokens/invalidate", {"org": org, "token": token or "", "for_app": for_app or ""})

    def health(self) -> dict[str, Any]:
        """``GET /health``: ``{ok, version, versions, python}``: ``versions`` maps the tgzr
        install's distributions to their versions, ``python`` is the agent's (both after
        0.336.2; no ``version`` before 0.306)."""
        return self._json("GET", "/health")

    def environments(self) -> list[dict[str, Any]]:
        return self._json("GET", "/environments")["environments"]

    def gc(self, budget_gb: float | None = None, dry_run: bool = False) -> dict[str, Any]:
        return self._json("POST", "/environments/gc", {"budget_gb": budget_gb, "dry_run": dry_run})

    def pin(self, lock_hash: str, pinned: bool = True) -> None:
        self._json("POST" if pinned else "DELETE", f"/environments/{lock_hash}/pin")

    def ensure(self, body: Mapping[str, Any], on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """``POST /environments/ensure``; with ``on_progress``, follows the SSE progress."""
        if on_progress is None:
            return self._json("POST", "/environments/ensure", dict(body))
        headers = {**self._headers(), "Accept": "text/event-stream"}
        with self.http.stream("POST", self.url + "/environments/ensure", json=dict(body), headers=headers) as r:
            if r.status_code >= 400:
                r.read()
                raise AgentError(r.text, r.status_code)
            for event, data in _sse(r.iter_lines()):
                if event == "progress":
                    on_progress(str(data.get("message", "")))
                elif event == "result":
                    return data
                elif event == "error":
                    raise AgentError(str(data.get("error")), 0, data)
        raise AgentError("the agent closed the progress stream without a result")

    def launchers(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /launchers``: the launcher catalog of a context or a lock (V3-D60)."""
        return self._json("POST", "/launchers", dict(body))

    def run(self, body: Mapping[str, Any]) -> dict[str, Any]:
        return self._json("POST", "/run", dict(body))

    def attach(self, run_id: str, pid: int) -> dict[str, Any]:
        return self._json("POST", f"/processes/{run_id}", {"pid": pid})

    def ended(self, run_id: str, exit_code: int) -> dict[str, Any]:
        """A run the caller spawned ended with ``exit_code``."""
        return self._json("POST", f"/processes/{run_id}", {"exit_code": exit_code})

    def process(self, run_id: str, *, wait: float = 0) -> dict[str, Any]:
        """One run's record (V3-D52); ``wait`` (seconds, at most 60) waits for its end."""
        suffix = f"?wait={wait:g}" if wait else ""
        return self._json("GET", f"/processes/{run_id}{suffix}")

    def processes(self) -> list[dict[str, Any]]:
        return self._json("GET", "/processes")["processes"]

    # -- generic runs (V3-D61) ----------------------------------------------------------

    def spawn(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /spawn``: ``{org, entity_id, argv, env_ops?, cwd?, label?, background?, entry?}``."""
        return self._json("POST", "/spawn", dict(body))

    def runs(self, org: str) -> list[dict[str, Any]]:
        """One org's runs, alive and ended, newest first."""
        return self._json("GET", "/processes?" + urllib.parse.urlencode({"org": org, "history": "1"}))["processes"]

    def terminate(self, run_id: str) -> dict[str, Any]:
        return self._json("POST", f"/processes/{run_id}/terminate")

    def output(self, run_id: str, start: int = 0) -> dict[str, Any]:
        """``{text, next, size, alive}``: the run's output from byte ``start``."""
        return self._json("GET", f"/processes/{run_id}/output?from={int(start)}")

    def sign_in(self, org: str) -> None:
        self._json("POST", "/signin", {"org": org})

    def sign_out(self, org: str) -> None:
        self._json("POST", "/signout", {"org": org})

    # -- managed org clients (the desktop; CLIENT_PROTOCOL.md) ------------------------

    @staticmethod
    def _org_path(org: str) -> str:
        return (
            urllib.parse.quote(urllib.parse.urlparse(org).netloc or org, safe="")
            + "?"
            + urllib.parse.urlencode({"org": org})
        )

    def clients(self) -> list[dict[str, Any]]:
        return self._json("GET", "/clients")["clients"]

    def start_client(self, org: str, **options: Any) -> dict[str, Any]:
        """``options``: ``window``, ``reload``, ``dev_repo``, ``desktop``. Answers the row and ``launch_url``."""
        path = self._org_path(org).replace("?", "/start?", 1)
        return self._json("POST", f"/clients/{path}", options)

    def stop_client(self, org: str) -> dict[str, Any]:
        return self._json("POST", "/clients/" + self._org_path(org).replace("?", "/stop?", 1))

    def client_link(self, org: str) -> str:
        return self._json("POST", "/clients/" + self._org_path(org).replace("?", "/link?", 1))["launch_url"]

    def client_shown(self, org: str, shown: bool) -> dict[str, Any]:
        return self._json("POST", "/clients/" + self._org_path(org).replace("?", "/shown?", 1), {"shown": shown})

    # -- the publisher policy (V3-D26) ------------------------------------------------

    def policy(self) -> dict[str, Any]:
        """``managed_by``, ``recorded``, ``accepted`` (the managing org's publishers), ``approvals``."""
        return self._json("GET", "/policy")

    def set_managed_by(self, org: str | None) -> dict[str, Any]:
        return self._json("POST", "/policy/managed-by", {"org": org})

    def approve(self, url: str, name: str = "") -> dict[str, Any]:
        return self._json("POST", "/policy/approve", {"url": url, "name": name})

    def revoke_approval(self, url: str) -> dict[str, Any]:
        return self._json("POST", "/policy/revoke", {"url": url})

    def client_settings(self) -> dict[str, Any]:
        return self._json("GET", "/clients/settings")

    def set_client_settings(self, **values: Any) -> dict[str, Any]:
        return self._json("POST", "/clients/settings", values)

    def host_reply(self, request_id: str, result: Any = None, error: str | None = None) -> None:
        self._json("POST", f"/clients/host/{request_id}/reply", {"result": result, "error": error})

    def shutdown(self, *, force: bool = False) -> None:
        """``POST /shutdown``: stop the org clients (``force``: kill them), then the agent.
        Returns at once; ``closing`` events on :meth:`client_events` follow it."""
        self._json("POST", "/shutdown", {"force": force})

    def desktop_open(self, link: str) -> bool:
        """Hand a deep link to the running desktop (an empty link only shows its window);
        False when none is attached."""
        try:
            self._json("POST", "/desktop/open", {"link": link})
        except AgentError as e:
            if e.status == 409:
                return False
            raise
        return True

    def client_events(self) -> Iterator[tuple[str, dict[str, Any]]]:
        """``GET /clients/events``: ``(event, payload)`` until the connection closes."""
        headers = {**self._headers(), "Accept": "text/event-stream"}
        with self.http.stream(
            "GET", self.url + "/clients/events", headers=headers, timeout=httpx.Timeout(10, read=None)
        ) as r:
            if r.status_code >= 400:
                r.read()
                raise AgentError(r.text, r.status_code)
            yield from _sse(r.iter_lines())


def _sse(lines: Iterator[str]) -> Iterator[tuple[str, dict[str, Any]]]:
    event, data = "message", ""
    for line in lines:
        if not line:
            if data:
                yield event, json.loads(data)
            event, data = "message", ""
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()


class BrokerTokenSource:
    """A :class:`tgzr.orgs.connect.TokenSource` asking the agent's broker."""

    def __init__(self, client: AgentClient, org: str) -> None:
        self.client = client
        self.org = org
        self._last: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> BrokerTokenSource:
        env = os.environ if environ is None else environ
        return cls(AgentClient.from_env(env), env.get("TGZR_ORG", ""))

    def access_token(self) -> str:
        self._last = self.client.token(self.org)
        return self._last

    def invalidate(self) -> None:
        """Tell the broker the org refused the last token: the next one is refreshed."""
        self.client.invalidate(self.org, self._last)
        self._last = None


class ServiceConnectionTokens:
    """A :class:`tgzr.orgs.connect.TokenSource` for another org through a service
    connection (cross-org.md): the user's own token for ``org``, handed by the broker to
    the client of an org that declares the connection for ``for_app``."""

    def __init__(self, client: AgentClient, org: str, for_app: str) -> None:
        if not for_app:
            raise ValueError("a service connection is declared for one app: give its name")
        self.client = client
        self.org = org
        self.for_app = for_app
        self._last: str | None = None

    def access_token(self) -> str:
        self._last = self.client.token(self.org, for_app=self.for_app)
        return self._last

    def invalidate(self) -> None:
        self.client.invalidate(self.org, self._last, for_app=self.for_app)
        self._last = None
