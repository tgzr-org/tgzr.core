"""``app.context.agent`` (client API 3): what an app asks of the local agent.

Wraps :class:`tgzr.edge.agent.client.AgentClient` (the per-process secret the
agent gave this client at spawn, ``TGZR_AGENT_URL`` / ``TGZR_AGENT_SECRET``)
for this client's org::

    agent = app.context.agent
    agent.run(app.context.entity, "python", ["-c", "print('hello')"])
    agent.environments()                       # the environment store
    agent.context(app.context.entity, "python")  # the org's answer: lock hash, env, explain

The protocol with the agent is ``tgzr.edge.agent``'s ``CLIENT_PROTOCOL.md``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from tgzr.edge.agent.client import AgentClient, AgentError
from tgzr.edge.nice_client.context import EntityRef

if TYPE_CHECKING:
    from tgzr.edge.nice_client.session import ClientSession

__all__ = ["AgentError", "AgentUnavailable", "ClientAgent", "host_target"]


class AgentUnavailable(AgentError):
    """This client was not started by the agent (development without ``tgzr``)."""


def host_target() -> dict[str, str]:
    """This computer's target, as the ``environments.context`` query takes it."""
    from tgzr.edge.agent.agent import host_target as agent_target

    return {**agent_target(), "python_version": f"{sys.version_info.major}.{sys.version_info.minor}"}


def _entity_id(entity: EntityRef | str | None) -> str | None:
    if entity is None:
        return None
    return entity if isinstance(entity, str) else entity.id


class ClientAgent:
    """The agent, as one org's client sees it."""

    def __init__(self, client: AgentClient, org_url: str, session: ClientSession | None = None) -> None:
        self.client = client
        self.org_url = org_url
        self.session = session  # for context(): the org answers it

    @classmethod
    def from_env(cls, org_url: str, environ: Mapping[str, str] | None = None) -> ClientAgent | None:
        env = os.environ if environ is None else environ
        try:
            return cls(AgentClient.from_env(env), org_url)
        except AgentError:
            return None

    # -- client API 3 ----------------------------------------------------------------

    def run(
        self,
        entity: EntityRef | str | None,
        profile: str = "python",
        argv: Sequence[str] = (),
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        dcc: str | None = None,
        background: bool = False,
        entry: str | None = None,
    ) -> dict[str, Any]:
        """Start ``argv`` in ``entity``'s environment for ``profile`` (detached).
        Returns the agent's process record (``id``, ``pid``, ``note``...).

        For a ``dcc:`` profile ``argv`` are files to open; ``background`` starts
        the DCC without its window. ``entry`` (``package.module:function``,
        V3-D52) is called inside the DCC after its plugins load, or instead of a
        command in the ``python`` profile. Follow the run with :meth:`process`."""
        entity_id = _entity_id(entity)
        if entity_id is None:
            raise ValueError("pick a context first: run needs an entity")
        body = {
            "org": self.org_url,
            "entity_id": entity_id,
            "profile": profile,
            "argv": list(argv),
            "cwd": cwd,
            "env": dict(env or {}),
            "dcc": dcc,
            "background": background,
            "entry": entry,
            "detach": True,
        }
        return self.client.run(body)

    def environments(self) -> list[dict[str, Any]]:
        """The agent's environment store (hash, kind, size, pinned, last used...)."""
        return self.client.environments()

    def context(self, entity: EntityRef | str | None, profile: str = "python") -> Any:
        """The org's ``environments.context`` answer for this computer
        (``EnvContextResult``: lock hash, env, requirements, explain)."""
        from tgzr.orgs.contract.builtins import environments

        if self.session is None:
            raise AgentUnavailable("no org session to ask the context")
        params = {"entity_id": _entity_id(entity), "profile": profile, "target": host_target()}
        return self.session.query(environments.context, params)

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
        link to ``org_url``. Calls use the user's own identity there, with no second sign-in.
        The agent refuses when the connection is not declared."""
        from tgzr.edge.agent.client import ServiceConnectionTokens
        from tgzr.orgs.connect import OrgSession

        return OrgSession(org_url, ServiceConnectionTokens(self.client, org_url, app))

    # -- the client's own calls ------------------------------------------------------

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
