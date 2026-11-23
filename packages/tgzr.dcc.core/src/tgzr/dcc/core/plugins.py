"""DCC plugins (dcc.md "Inside the DCC").

Plugins are found through the entry point group ``tgzr.dcc.<name>.plugins``;
each points to a :class:`DccPlugin` subclass (``BlenderPlugin``...). A plugin
that fails to import, has the wrong ``dcc_api`` or fails to register is
**refused and listed** with its reason; the DCC keeps running.

A plugin with ``default_enabled = False`` (the reference plugins) loads only
when the context's environment names it in ``TGZR_DCC_PLUGINS`` (comma
separated), which an org sets in its spec's ``env``.
"""

from __future__ import annotations

import os
import traceback
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import TYPE_CHECKING, Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version

if TYPE_CHECKING:
    from .runtime import DccContext

__all__ = ["DCC_API", "DccPlugin", "PluginRecord", "enabled_names", "load_plugins", "unload_plugins"]

DCC_API = "1.0"  # the DCC integration API this tgzr.dcc.core provides

State = Literal["loaded", "refused", "disabled"]


class DccPlugin(ABC):
    """Subclassed per DCC: ``BlenderPlugin``, later ``MayaPlugin``..."""

    name: str = ""
    dcc_api: str = ">=1,<2"  # checked like a NiceApp's client_api
    default_enabled: bool = True

    @abstractmethod
    def register(self, ctx: DccContext) -> None: ...

    def unregister(self) -> None:  # noqa: B027 - optional: what ctx.register_class did is undone anyway
        """Undo what ``register`` did beyond ``ctx`` helpers (those are undone automatically)."""


@dataclass
class PluginRecord:
    name: str
    state: State
    reason: str = ""
    dist: str | None = None
    plugin: DccPlugin | None = None

    def to_json(self) -> dict[str, str | None]:
        return {"name": self.name, "state": self.state, "reason": self.reason, "dist": self.dist}


def enabled_names(environ: dict[str, str] | None = None) -> set[str]:
    raw = (environ if environ is not None else os.environ).get("TGZR_DCC_PLUGINS", "")
    return {n.strip() for n in raw.split(",") if n.strip()}


def _short_error(e: BaseException) -> str:
    last = traceback.extract_tb(e.__traceback__)[-1:] if e.__traceback__ else []
    where = f" ({last[0].filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}:{last[0].lineno})" if last else ""
    return f"{type(e).__name__}: {e}{where}"


def load_plugins(
    group: str,
    ctx: DccContext,
    base: type[DccPlugin] = DccPlugin,
    *,
    eps: Iterable[EntryPoint] | None = None,
    enabled: set[str] | None = None,
) -> list[PluginRecord]:
    """Load and register every plugin of ``group``; failures are contained."""
    enabled = enabled_names() if enabled is None else enabled
    api = Version(DCC_API)
    records: list[PluginRecord] = []
    for ep in sorted(eps if eps is not None else entry_points(group=group), key=lambda e: e.name):
        dist = ep.dist.name if ep.dist else None
        try:
            obj = ep.load()
        except Exception as e:  # noqa: BLE001 - contained: listed in the TGZR menu
            records.append(PluginRecord(ep.name, "refused", f"import failed: {_short_error(e)}", dist))
            continue
        if not (isinstance(obj, type) and issubclass(obj, base)):
            records.append(PluginRecord(ep.name, "refused", f"not a {base.__name__} subclass", dist))
            continue
        name = obj.name or ep.name
        if not obj.default_enabled and name not in enabled and ep.name not in enabled:
            records.append(PluginRecord(name, "disabled", "not enabled for this context (TGZR_DCC_PLUGINS)", dist))
            continue
        try:
            accepted = SpecifierSet(obj.dcc_api).contains(api, prereleases=True)
        except InvalidSpecifier:
            accepted = False
        if not accepted:
            records.append(PluginRecord(name, "refused", f"needs dcc_api {obj.dcc_api}, this is {DCC_API}", dist))
            continue
        try:
            plugin = obj()
            with ctx.owned_by(name):
                plugin.register(ctx)
        except Exception as e:  # noqa: BLE001
            ctx.cleanup(name)
            records.append(PluginRecord(name, "refused", f"register failed: {_short_error(e)}", dist))
            continue
        records.append(PluginRecord(name, "loaded", "", dist, plugin))
    return records


def unload_plugins(records: list[PluginRecord], ctx: DccContext) -> None:
    for record in reversed(records):
        if record.state != "loaded" or record.plugin is None:
            continue
        try:
            record.plugin.unregister()
        except Exception as e:  # noqa: BLE001
            ctx.warnings.append(f"{record.name}: unregister failed: {_short_error(e)}")
        ctx.cleanup(record.name)
        record.state = "disabled"
        record.reason = "unregistered"
        record.plugin = None
