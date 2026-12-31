"""``app.context.agent``: what an app asks of the local agent.

Wraps :class:`tgzr.edge.agent.client.AgentClient` (the per-process secret the
agent gave this client at spawn, ``TGZR_AGENT_URL`` / ``TGZR_AGENT_SECRET``)
for this client's org::

    agent = app.context.agent
    agent.environments()   # the environment store (the org clients' UI environments)
    agent.processes()      # the runs the agent started

The protocol with the agent is ``tgzr.edge.agent``'s ``CLIENT_PROTOCOL.md``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from tgzr.edge.agent.client import AgentClient, AgentError
from tgzr.edge.nice_client.context import EntityRef

if TYPE_CHECKING:
    from tgzr.edge.nice_client.session import ClientSession
    from tgzr.orgs.connect import TokenSource

__all__ = ["AgentError", "AgentUnavailable", "ClientAgent", "another_person", "host_target", "needs_connect"]


class AgentUnavailable(AgentError):
    """This client was not started by the agent (development without ``tgzr``)."""


def host_target() -> dict[str, str]:
    """This computer's Python target (version and platform), as the org's edge requirements take it."""
    from tgzr.edge.agent.agent import host_target as agent_target

    return {**agent_target(), "python_version": f"{sys.version_info.major}.{sys.version_info.minor}"}


def _entity_id(entity: EntityRef | str | None) -> str | None:
    if entity is None:
        return None
    return entity if isinstance(entity, str) else entity.id


def needs_connect(e: Exception) -> bool:
    """Whether a call to another org failed because the user is not signed in to it, or somebody
    else is (:func:`another_person`): see :meth:`ClientAgent.connect`."""
    return isinstance(e, AgentError) and e.code in ("not_signed_in", "signed_in_as_another")


def another_person(e: Exception) -> bool:
    """Whether a call to another org failed because the sign-in to it, on this home, is not the one
    of the person signed in to this org."""
    return isinstance(e, AgentError) and e.code == "signed_in_as_another"


class ClientAgent:
    """The agent, as one org's client sees it."""

    def __init__(self, client: AgentClient, org_url: str, session: ClientSession | None = None) -> None:
        self.client = client
        self.org_url = org_url
        self.session = session
        # What checks that the tokens an app gets are this client's person's (person.py).
        self.guard: Callable[[TokenSource], TokenSource] = lambda tokens: tokens

    @classmethod
    def from_env(cls, org_url: str, environ: Mapping[str, str] | None = None) -> ClientAgent | None:
        env = os.environ if environ is None else environ
        try:
            return cls(AgentClient.from_env(env), org_url)
        except AgentError:
            return None

    def environments(self) -> list[dict[str, Any]]:
        """The agent's environment store (hash, kind, size, pinned, last used...)."""
        return self.client.environments()

    def processes(self) -> list[dict[str, Any]]:
        return self.client.processes()

    def process(self, run_id: str, *, wait: float = 0) -> dict[str, Any]:
        """One run's record: ``ended_at``, ``exit_code``, ``output`` (the log file),
        ``result`` (the file the entry writes); ``wait`` (seconds, at most 60)
        answers as soon as it ended. Blocking: call it with ``io_bound``."""
        return self.client.process(run_id, wait=wait)

    def connection(self, org_url: str, *, app: str) -> Any:
        """An ``OrgSession`` on another org through a service connection (cross-org.md): this
        org declares it for ``app`` (its ``edge_requirements`` answer) and has an established
        link to ``org_url``. Calls use the user's own identity there, never
        the one of somebody else who shares this home. They are signed in to it
        right after this org; when they are not (a link made since, an expired session), a call
        fails with :func:`needs_connect`: offer a button that calls :meth:`connect`.
        The agent refuses when the connection is not declared."""
        from tgzr.edge.agent.client import ServiceConnectionTokens
        from tgzr.orgs.connect import OrgSession

        return OrgSession(org_url, self.guard(ServiceConnectionTokens(self.client, org_url, app)))

    def connect(self, org_url: str) -> None:
        """Sign the user in to an org reached by :meth:`connection`. Blocking: it opens the
        browser, which usually asks nothing. Only from a click: a browser that opens by itself
        surprises."""
        self.client.sign_in(org_url, connected=False)

    # -- the client's own calls ------------------------------------------------------

    def restart(self) -> None:
        """Start this client again (the agent does it, once this call was answered)."""
        self.client._json("POST", "/clients/restart", {"org": self.org_url})  # noqa: SLF001

    def ask_approval(self) -> dict[str, Any]:
        """``POST /policy/ask-approval``: the desktop asks the user to approve the package
        indexes this client's update waits for. Blocking until they answer: ``approved``, and
        the ``lock_hash`` now being built. ``AgentError`` 409: no desktop window is attached."""
        return self.client._json("POST", "/policy/ask-approval", {"org": self.org_url})  # noqa: SLF001

    def ready(self, port: int, version: str, client_api: str) -> None:
        self.client._json(  # noqa: SLF001 - the protocol's endpoint, not wrapped by AgentClient
            "POST", "/clients/ready", {"port": port, "pid": os.getpid(), "client_api": client_api, "version": version}
        )

    def failed(self, error: str) -> None:
        try:
            self.client._json("POST", "/clients/failed", {"error": error})  # noqa: SLF001
        except Exception:  # noqa: BLE001 - we are failing anyway
            pass

    def host(self, op: str, **args: Any) -> Any:
        """``POST /clients/host`` (DesktopHost). Raises ``AgentError`` with
        status 409 when no desktop window is attached."""
        return self.client._json("POST", "/clients/host", {"op": op, "args": args}).get("result")  # noqa: SLF001

    def sign_in(self) -> None:
        self.client.sign_in(self.org_url)

    def cancel_sign_in(self) -> None:
        self.client.cancel_sign_in(self.org_url)

    def sign_out(self) -> None:
        self.client.sign_out(self.org_url)

    def clients(self) -> list[dict[str, Any]]:
        """``GET /clients``: every org of the home, with its client's state."""
        return self.client._json("GET", "/clients").get("clients", [])  # noqa: SLF001

    def start_client(self, org: str, window: str = "browser") -> dict[str, Any]:
        """``POST /clients/{org}/start``: add the org if new, start its client;
        the answer has ``launch_url``."""
        return self.client._json("POST", f"/clients/{_slug(org)}/start", {"window": window, "wait": True})  # noqa: SLF001

    def stop_client(self, org: str) -> None:
        self.client._json("POST", f"/clients/{_slug(org)}/stop")  # noqa: SLF001


def _slug(org: str) -> str:
    import urllib.parse

    return urllib.parse.quote(org, safe="")
