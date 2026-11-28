"""What runs inside the DCC once the bootstrap put the package folder on
``sys.path`` (dcc.md "Inside the DCC", "One context per process").

* :class:`DccContext`: ``session`` (an ``OrgSession`` whose tokens come from
  the agent's broker), ``entity``, ``agent``, ``lock_hash``, plus the helpers
  plugins use (menu entries, cleanups undone at unregister).
* :func:`decide_open`: the one-context-per-process rule for a file being opened.
* :func:`start`: imports the integration ``tgzr.dcc.<name>`` and loads the
  plugins of ``tgzr.dcc.<name>.plugins``, with the services they declare and
  those of the ``tgzr.edge.services`` packages (V3-D48): ``ctx.service(contract)``.

The integration module may define ``CONTEXT_CLASS`` (a :class:`DccContext`
subclass), ``PLUGIN_BASE`` (a :class:`~.plugins.DccPlugin` subclass),
``PROVIDES`` (its default services, ``Provide(...)`` declarations) and the
functions ``install(runtime)`` (before plugins), ``refresh(runtime)`` (after
plugins load or change), ``uninstall(runtime)``, and for entry points
(V3-D52) ``is_background()``, ``schedule(fn)`` (run ``fn`` once the GUI is
ready) and ``exit(runtime, code)`` (end a background process with ``code``).

**Entry points (V3-D52):** with ``TGZR_DCC_ENTRY=package.module:function``
(``tgzr run --entry``), :func:`start` calls ``function(runtime)`` after the
plugins load. In background mode the process then ends with its code; in GUI
mode the entry runs once the GUI is ready and the session stays open.
"""

from __future__ import annotations

import importlib
import json
import os
import urllib.parse
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

from tgzr.libs.services import Service, ServiceMissing, ServiceRegistry, contract_name, load_service_packages
from tgzr.orgs.connect.agent import AgentLink, AgentTokens  # shared with scripts (V3-D54)
from tgzr.orgs.connect.entry import RESULT_VAR, STATUS_VAR, call_entry
from tgzr.orgs.contract.builtins.entities import EntityRef  # one class for clients and DCCs (V3-D51)

from .plugins import DccPlugin, PluginRecord, load_plugins, unload_plugins

S = TypeVar("S", bound=Service)

__all__ = [
    "AgentLink",
    "AgentTokens",
    "ContextStamp",
    "DccContext",
    "DccRuntime",
    "EntityRef",
    "MenuItem",
    "OpenDecision",
    "current",
    "decide_open",
    "start",
]

CONTEXT_PROPERTY = "tgzr_context"  # the key integrations store the stamp under in work files


@dataclass(frozen=True)
class ContextStamp:
    """What a work file records about the context it was saved in."""

    org: str
    entity_id: str
    lock_hash: str
    entity_label: str = ""

    def to_json(self) -> str:
        return json.dumps(
            {"org": self.org, "entity_id": self.entity_id, "lock_hash": self.lock_hash, "entity": self.entity_label},
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, raw: str | Mapping[str, Any] | None) -> ContextStamp | None:
        if not raw:
            return None
        try:
            data = json.loads(raw) if isinstance(raw, str) else dict(raw)
            return cls(str(data["org"]), str(data["entity_id"]), str(data["lock_hash"]), str(data.get("entity") or ""))
        except (ValueError, KeyError, TypeError):
            return None


@dataclass(frozen=True)
class OpenDecision:
    """What opening a work file means for this process.

    ``same``: same lock hash (even another entity): nothing to do.
    ``unstamped``: the file has no context: nothing to do.
    ``relaunch``: another lock hash: offer "Relaunch in <entity>" (or "Open anyway").
    """

    kind: Literal["same", "unstamped", "relaunch"]
    stamp: ContextStamp | None = None
    message: str = ""

    @property
    def offers_relaunch(self) -> bool:
        return self.kind == "relaunch"

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "stamp": json.loads(self.stamp.to_json()) if self.stamp else None,
        }


def decide_open(current_lock_hash: str, file_stamp: ContextStamp | None) -> OpenDecision:
    if file_stamp is None:
        return OpenDecision("unstamped")
    if file_stamp.lock_hash == current_lock_hash:
        return OpenDecision("same", file_stamp)
    where = file_stamp.entity_label or file_stamp.entity_id
    return OpenDecision(
        "relaunch",
        file_stamp,
        f"This file belongs to {where}, which uses another environment "
        f"({file_stamp.lock_hash[:12]}, this program runs {current_lock_hash[:12]}). Relaunch in {where}?",
    )


@dataclass
class MenuItem:
    label: str
    operator: str
    owner: str = ""


@dataclass
class DccContext:
    dcc: str
    org: str
    entity: EntityRef
    lock_hash: str
    profile: str = ""
    agent: AgentLink | None = None
    warnings: list[str] = field(default_factory=list[str])
    menu_items: list[MenuItem] = field(default_factory=list[MenuItem])
    _owner: str = ""
    _cleanups: dict[str, list[Callable[[], None]]] = field(default_factory=dict[str, list[Callable[[], None]]])
    _session: Any = None
    _services: ServiceRegistry | None = None

    @classmethod
    def from_env(cls, dcc: str, environ: Mapping[str, str] | None = None, **kw: Any) -> DccContext:
        env = os.environ if environ is None else environ
        return cls(
            dcc=dcc,
            org=env.get("TGZR_ORG", ""),
            entity=EntityRef(env.get("TGZR_CONTEXT", "")),
            lock_hash=env.get("TGZR_LOCK_HASH", ""),
            profile=env.get("TGZR_PROFILE", f"dcc:{dcc}"),
            agent=AgentLink.from_env(env),
            **kw,
        )

    # -- the org --------------------------------------------------------------------

    @property
    def session(self) -> Any:
        """``tgzr.orgs.connect.OrgSession`` for the context's org, tokens from the agent."""
        if self._session is None:
            if self.agent is None or not self.org:
                raise RuntimeError("not started by the TGZR agent: no org session (start the DCC from TGZR)")
            from tgzr.orgs.connect import OrgSession

            self._session = OrgSession(self.org, AgentTokens(self.agent, self.org))
        return self._session

    def resolve_entity(self) -> EntityRef:
        """Fill the entity's type, code, name and readable path from the org
        (``entities.path``); kept as is offline."""
        try:
            from tgzr.orgs.contract.builtins import entities

            self.entity = EntityRef.from_path(self.session.query(entities.path, {"id": self.entity.id}))
        except Exception as e:  # noqa: BLE001 - the menu says it, the DCC still works
            self.warnings.append(f"could not read the context's path from the org: {e}")
        return self.entity

    def settings(self, ref: Any) -> Any:
        """A settings key's effective values for this context's entity, as its model
        (V3-D49), read from the org when called: ``ctx.settings(project).fps``."""
        return self.session.settings(ref, self.entity.id or None)

    # -- services (V3-D48) ------------------------------------------------------------------

    def bind_services(self, registry: ServiceRegistry | None) -> None:
        """Called by plugin loading: the services of this process."""
        self._services = registry

    def service(self, contract: type[S]) -> S:
        """The implementation bound to ``contract`` (a plugin's, the integration's
        default, or a service package's); raises ``ServiceMissing``,
        ``ServiceConflict`` or ``ServiceNotReady``. Declare it in the plugin's
        ``requires`` so the plugin is refused, not broken, when it is missing."""
        if self._services is None:
            raise ServiceMissing(f"{contract_name(contract)}: the plugins are not loaded yet")
        return self._services.get(contract)

    # -- one context per process ----------------------------------------------------------

    def stamp(self) -> ContextStamp:
        return ContextStamp(self.org, self.entity.id, self.lock_hash, self.entity.label)

    def decide_open(self, file_stamp: ContextStamp | None) -> OpenDecision:
        return decide_open(self.lock_hash, file_stamp)

    def relaunch(self, stamp: ContextStamp, files: Sequence[str] = ()) -> dict[str, Any]:
        """Ask the agent to start a new DCC process in ``stamp``'s context with ``files``."""
        if self.agent is None:
            raise RuntimeError("not started by the TGZR agent: cannot relaunch")
        return self.agent.run(
            {
                "org": stamp.org or self.org,
                "entity_id": stamp.entity_id,
                "profile": f"dcc:{self.dcc}",
                "dcc": self.dcc,
                "argv": [str(f) for f in files],
                "detach": True,
            }
        )

    def deep_link(self) -> str:
        """``tgzr://<org host>/context/<id>``: opens this context in the TGZR desktop."""
        host = urllib.parse.urlparse(self.org).netloc or self.org
        return f"tgzr://{host}/context/{urllib.parse.quote(self.entity.id, safe='')}"

    # -- plugin helpers ---------------------------------------------------------------

    @contextmanager
    def owned_by(self, owner: str) -> Iterator[None]:
        previous, self._owner = self._owner, owner
        try:
            yield
        finally:
            self._owner = previous

    def add_cleanup(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` when the current plugin unregisters."""
        self._cleanups.setdefault(self._owner, []).append(fn)

    def menu(self, label: str, operator: str) -> None:
        """Add an entry to the DCC's TGZR menu, running ``operator``."""
        item = MenuItem(label, operator, self._owner)
        self.menu_items.append(item)
        self.add_cleanup(lambda: self.menu_items.remove(item) if item in self.menu_items else None)

    def cleanup(self, owner: str) -> None:
        for fn in reversed(self._cleanups.pop(owner, [])):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self.warnings.append(f"{owner}: cleanup failed: {e}")


ENTRY_VAR = "TGZR_DCC_ENTRY"


@dataclass
class DccRuntime:
    ctx: DccContext
    integration: Any
    plugins: list[PluginRecord] = field(default_factory=list[PluginRecord])
    last_decision: OpenDecision | None = None
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    entry_exit_code: int | None = None  # set once an entry point ran (V3-D52)

    @property
    def session(self) -> Any:
        return self.ctx.session

    @property
    def entity(self) -> EntityRef:
        return self.ctx.entity

    @property
    def lock_hash(self) -> str:
        return self.ctx.lock_hash

    @property
    def result_path(self) -> str | None:
        """Where an entry point writes its result (``TGZR_RUN_RESULT``), when the agent gave one."""
        return self.environ.get(RESULT_VAR) or None

    def background(self) -> bool:
        is_background = getattr(self.integration, "is_background", None)
        return bool(is_background()) if callable(is_background) else True

    def run_entry(self, entry: str) -> int:
        """Call ``entry`` with this runtime; returns its exit code and writes the run's status."""
        code = call_entry(entry, self, status=self.environ.get(STATUS_VAR))
        self.entry_exit_code = code
        return code

    def start_entry(self, entry: str) -> None:
        """Background: run ``entry`` now, then end the process with its code (the
        integration's ``exit``). GUI: run it once the GUI is ready; the session stays."""
        if self.background():
            code = self.run_entry(entry)
            exit_hook = getattr(self.integration, "exit", None)
            if callable(exit_hook):
                exit_hook(self, code)
            return
        schedule = getattr(self.integration, "schedule", None)
        if callable(schedule):
            schedule(lambda: self.run_entry(entry))
        else:
            self.run_entry(entry)

    @property
    def group(self) -> str:
        return f"tgzr.dcc.{self.ctx.dcc}.plugins"

    def load_plugins(self, **kw: Any) -> list[PluginRecord]:
        """The plugins, the integration's ``PROVIDES`` and the service packages,
        resolved together (V3-D48); refused service packages are listed too."""
        base = getattr(self.integration, "PLUGIN_BASE", DccPlugin)
        refused: list[PluginRecord] = []
        if "packages" not in kw:
            found = load_service_packages(runtime="dcc")
            kw["packages"] = found.packages
            refused = [PluginRecord(n, "refused", f"service package: {r}") for n, r in found.refused.items()]
        kw.setdefault("defaults", tuple(getattr(self.integration, "PROVIDES", ())))
        kw.setdefault("integration", f"tgzr.dcc.{self.ctx.dcc}")
        self.plugins = refused + load_plugins(self.group, self.ctx, base, **kw)
        self._refresh()
        return self.plugins

    def unload_plugins(self) -> None:
        unload_plugins(self.plugins, self.ctx)
        self._refresh()

    def _refresh(self) -> None:
        refresh = getattr(self.integration, "refresh", None)
        if callable(refresh):
            refresh(self)

    def shutdown(self) -> None:
        self.unload_plugins()
        uninstall = getattr(self.integration, "uninstall", None)
        if callable(uninstall):
            uninstall(self)


_CURRENT: DccRuntime | None = None


def current() -> DccRuntime | None:
    return _CURRENT


def start(dcc: str, *, environ: Mapping[str, str] | None = None, resolve: bool = True) -> DccRuntime:
    """Import ``tgzr.dcc.<dcc>``, build the context, install the integration, load the
    plugins, then run the entry point when ``TGZR_DCC_ENTRY`` names one (V3-D52)."""
    global _CURRENT
    if _CURRENT is not None:
        return _CURRENT
    integration = importlib.import_module(f"tgzr.dcc.{dcc}")
    env = os.environ if environ is None else environ
    cls = getattr(integration, "CONTEXT_CLASS", DccContext)
    ctx = cls.from_env(dcc, env)
    if resolve and ctx.agent is not None and ctx.entity.id:
        ctx.resolve_entity()
    rt = DccRuntime(ctx, integration, environ=env)
    _CURRENT = rt
    install = getattr(integration, "install", None)
    if callable(install):
        install(rt)
    rt.load_plugins()
    entry = env.get(ENTRY_VAR)
    if entry:
        rt.start_entry(entry)
    return rt


def reset() -> None:
    """Forget the runtime (tests)."""
    global _CURRENT
    _CURRENT = None
