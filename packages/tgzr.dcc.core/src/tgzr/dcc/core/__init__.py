"""``tgzr.dcc.core``: how tgzr runs inside a DCC's embedded Python (dcc.md, V3-D24).

* :mod:`.launcher`: ``Launcher``, ``DccLauncher``, ``LaunchRecipe``, ``DccInstall``,
  ``DccProbe`` (``tgzr.launchers`` entry points, V3-D60);
* :mod:`.registry`: loading launchers, the probe cache, choosing an install for a
  version range, placing the bootstrap;
* :mod:`.catalog` and :mod:`.probe`: run in the ``launchers`` environment, the probe
  writes the catalog the agent reads (installs, probes, launch recipes);
* :mod:`.bootstrap`: stdlib-only, copied next to the environment and run by the DCC;
* :mod:`.runtime`: ``DccContext``, one context per process, ``start``;
* :mod:`.plugins`: ``DccPlugin`` and contained plugin loading, with services (V3-D48);
  ``Provide`` and ``ServicePriority`` come from ``tgzr.libs.services``.

Nothing here imports a DCC module (``bpy``...): integrations do.
"""

from tgzr.libs.services import Provide, ServicePriority

from ._version import __version__
from .launcher import DccInstall, DccLauncher, DccProbe, Launcher, LaunchRecipe, ProbeFailed
from .plugins import DCC_API, DccPlugin, PluginRecord
from .runtime import ContextStamp, DccContext, DccRuntime, EntityRef, OpenDecision, decide_open

__all__ = [
    "DCC_API",
    "ContextStamp",
    "DccContext",
    "DccInstall",
    "DccLauncher",
    "DccPlugin",
    "DccProbe",
    "DccRuntime",
    "EntityRef",
    "LaunchRecipe",
    "Launcher",
    "OpenDecision",
    "PluginRecord",
    "ProbeFailed",
    "Provide",
    "ServicePriority",
    "__version__",
    "decide_open",
]
