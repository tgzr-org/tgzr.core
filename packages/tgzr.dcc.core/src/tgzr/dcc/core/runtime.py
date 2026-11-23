"""What runs inside the DCC once the bootstrap put the package folder on
``sys.path`` (dcc.md "Inside the DCC", "One context per process").

* :class:`DccContext`: ``session`` (an ``OrgSession`` whose tokens come from
  the agent's broker), ``entity``, ``agent``, ``lock_hash``, plus the helpers
  plugins use (menu entries, cleanups undone at unregister).
* :func:`decide_open`: the one-context-per-process rule for a file being opened.
* :func:`start`: imports the integration ``tgzr.dcc.<name>`` and loads the
  plugins of ``tgzr.dcc.<name>.plugins``.

The integration module may define ``CONTEXT_CLASS`` (a :class:`DccContext`
subclass), ``PLUGIN_BASE`` (a :class:`~.plugins.DccPlugin` subclass) and the
functions ``install(runtime)`` (before plugins), ``refresh(runtime)`` (after
plugins load or change) and ``uninstall(runtime)``.
"""

from __future__ import annotations

import importlib
import json
import os
import urllib.parse
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from .plugins import DccPlugin, PluginRecord, load_plugins, unload_plugins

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
class EntityRef:
    """The entity this DCC process works in. ``path`` is filled when the org answered."""

    id: str
    type: str | None = None
    code: str | None = None
    path: str | None = None

    @property
    def label(self) -> str:
        return self.path or self.code or self.id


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
            message = payload.get("error") if isinstance(payload, dict) else None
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
        """Fill ``entity.path`` from the org (``entities.path``); kept as is offline."""
        try:
            from tgzr.orgs.contract.builtins import entities

            chain = self.session.query(entities.path, {"id": self.entity.id})
            row = chain[-1]
            self.entity = EntityRef(
                self.entity.id,
                getattr(row, "type", None),
                getattr(row, "code", None),
                " / ".join(str(getattr(r, "code", "")) for r in chain),
            )
        except Exception as e:  # noqa: BLE001 - the menu says it, the DCC still works
            self.warnings.append(f"could not read the context's path from the org: {e}")
        return self.entity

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


@dataclass
class DccRuntime:
    ctx: DccContext
    integration: Any
    plugins: list[PluginRecord] = field(default_factory=list[PluginRecord])
    last_decision: OpenDecision | None = None

    @property
    def group(self) -> str:
        return f"tgzr.dcc.{self.ctx.dcc}.plugins"

    def load_plugins(self, **kw: Any) -> list[PluginRecord]:
        base = getattr(self.integration, "PLUGIN_BASE", DccPlugin)
        self.plugins = load_plugins(self.group, self.ctx, base, **kw)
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
    """Import ``tgzr.dcc.<dcc>``, build the context, install the integration, load the plugins."""
    global _CURRENT
    if _CURRENT is not None:
        return _CURRENT
    integration = importlib.import_module(f"tgzr.dcc.{dcc}")
    cls = getattr(integration, "CONTEXT_CLASS", DccContext)
    ctx = cls.from_env(dcc, environ)
    if resolve and ctx.agent is not None and ctx.entity.id:
        ctx.resolve_entity()
    rt = DccRuntime(ctx, integration)
    _CURRENT = rt
    install = getattr(integration, "install", None)
    if callable(install):
        install(rt)
    rt.load_plugins()
    return rt


def reset() -> None:
    """Forget the runtime (tests)."""
    global _CURRENT
    _CURRENT = None
