"""The context of a script the agent started in an entity's context (a native app's run, V3-D61).

::

    from tgzr.orgs.connect.script import current

    current.entity           # EntityRef: the context (type, code, path and name once the org answered)
    current.session          # OrgSession acting as the member, tokens from the agent's broker
    current.service(NamingService)  # with TGZR_SERVICES=1 (V3-D48)

The agent gives the context through the environment (``TGZR_ORG``,
``TGZR_CONTEXT``, ``TGZR_AGENT_URL``,
``TGZR_AGENT_SECRET``). A tool using this module depends on
``tgzr.orgs.connect`` like on any library: nothing is added to environments
automatically.

**Services** (``TGZR_SERVICES=1``): the service packages
of the ``tgzr.edge.services`` entry point group are resolved on the first
:meth:`ScriptContext.service` call, with a context giving their
implementations this script's ``session`` and ``entity``. The packages for the
runtime ``"script"``, or ``"app"`` inside a native app (``TGZR_NATIVE_APP``, set
by Native Apps: Blender's ``AppUI``, not the printing one, V3-D70).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any, TypeVar

from tgzr.libs.services import (
    PackageContext,
    PackageProvider,
    Service,
    ServiceMissing,
    ServiceRegistry,
    contract_name,
    load_service_packages,
)
from tgzr.orgs.contract.builtins.entities import EntityRef

from .agent import AgentLink, AgentTokens

__all__ = ["NATIVE_APP_VAR", "ScriptContext", "current", "service_runtime"]

S = TypeVar("S", bound=Service)


NATIVE_APP_VAR = "TGZR_NATIVE_APP"  # the app's name, set by Native Apps in every run of an app


def service_runtime() -> str:
    """The service runtime of this process: ``"app"`` inside a native app, else ``"script"``."""
    return "app" if os.environ.get(NATIVE_APP_VAR) else "script"


class ScriptContext:
    """What a script started in a context knows about it."""

    def __init__(
        self,
        *,
        org: str = "",
        entity_id: str = "",
        agent: AgentLink | None = None,
        services: bool = False,
        session: Any = None,
    ) -> None:
        self.org = org
        self.agent = agent
        self.services_enabled = services
        self.warnings: list[str] = []
        self._entity = EntityRef(entity_id) if entity_id else None
        self._resolved = False
        self._session = session
        self._services: ServiceRegistry | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ScriptContext:
        env = os.environ if environ is None else environ
        return cls(
            org=env.get("TGZR_ORG", ""),
            entity_id=env.get("TGZR_CONTEXT", ""),
            agent=AgentLink.from_env(env),
            services=env.get("TGZR_SERVICES", "") == "1",
        )

    def __repr__(self) -> str:
        return f"ScriptContext(org={self.org!r}, entity={self._entity!r})"

    @property
    def result_path(self) -> str | None:
        """Where the run writes its result (``TGZR_RUN_RESULT``), when the agent gave one."""
        return os.environ.get("TGZR_RUN_RESULT") or None

    @property
    def started_by_agent(self) -> bool:
        return self.agent is not None and bool(self.org)

    @property
    def session(self) -> Any:
        """``tgzr.orgs.connect.OrgSession`` on the context's org, acting as the member
        who started the script (tokens from the agent's broker)."""
        if self._session is None:
            if not self.started_by_agent:
                raise RuntimeError("not started by the TGZR agent in a context: no org session")
            from .session import OrgSession

            assert self.agent is not None
            self._session = OrgSession(self.org, AgentTokens(self.agent, self.org))
        return self._session

    @property
    def entity(self) -> EntityRef | None:
        """The context's entity; its type, code, path and name are read from the
        org once (``entities.path``), the id alone when the org cannot answer."""
        if self._entity is not None and not self._resolved:
            self._resolved = True
            try:
                from tgzr.orgs.contract.builtins import entities

                self._entity = EntityRef.from_path(self.session.query(entities.path, {"id": self._entity.id}))
            except Exception as e:  # noqa: BLE001 - the id is enough to go on
                self.warnings.append(f"could not read the context's path from the org: {e}")
        return self._entity

    def settings(self, ref: Any) -> Any:
        """A settings key's effective values for the script's entity, as its model (V3-D49)."""
        entity = self.entity
        return self.session.settings(ref, entity.id if entity is not None else None)

    # -- services (V3-D48) -------------------------------------------------------------------

    def service(self, contract: type[S]) -> S:
        """The implementation of ``contract`` given by a service package; raises
        ``ServiceMissing`` (also without ``TGZR_SERVICES=1``) or ``ServiceConflict``."""
        if not self.services_enabled:
            raise ServiceMissing(
                f"{contract_name(contract)}: services are not loaded in this script (start it with TGZR_SERVICES=1)"
            )
        if self._services is None:
            self._services = self._bind_services()
        return self._services.get(contract)

    def _bind_services(self) -> ServiceRegistry:
        found = load_service_packages(runtime=service_runtime())
        for name, reason in found.refused.items():
            self.warnings.append(f"service package {name} refused: {reason}")
        registry = ServiceRegistry(kind="service package")
        context = PackageContext(lambda: self.session, lambda: self.entity)
        providers = {p.name: PackageProvider(p, context) for p in found.packages}
        resolution = registry.resolve(
            providers,
            [v for p in found.packages for v in p.provisions()],
            {p.name: list(p.requires) for p in found.packages},
        )
        for name, reason in resolution.refused.items():
            self.warnings.append(f"service package {name} refused: {reason}")
        for name in resolution.order:
            registry.set_ready(name)
        return registry


current = ScriptContext.from_env()
