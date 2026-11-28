"""Plugins discovered through entry points: moved to :mod:`tgzr.libs.plugins` (V3-D50).

This module re-exports the same objects, so code importing them from here keeps
working and shares the one :class:`PluginManagerRegistry`.
"""

from tgzr.libs.plugins import (
    AmbiguousPlugin,
    BrokenPlugin,
    BrokenStage,
    ManagerReport,
    Plugin,
    PluginInfo,
    PluginLoadError,
    PluginManager,
    PluginManagerRegistry,
    PluginNotFound,
    PluginOrigin,
    PluginRefused,
    distributions_providing,
)

__all__ = [
    "AmbiguousPlugin",
    "BrokenPlugin",
    "BrokenStage",
    "ManagerReport",
    "Plugin",
    "PluginInfo",
    "PluginLoadError",
    "PluginManager",
    "PluginManagerRegistry",
    "PluginNotFound",
    "PluginOrigin",
    "PluginRefused",
    "distributions_providing",
]
