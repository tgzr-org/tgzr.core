"""``tgzr.dcc.core``: how tgzr runs inside a DCC's embedded Python (dcc.md, V3-D24).

* :mod:`.descriptor`: ``DccDescriptor``, ``DccInstall``, ``DccProbe`` (one per DCC,
  ``tgzr.dcc.descriptors`` entry points);
* :mod:`.registry`: descriptors, the probe cache, choosing an install for a version
  range, placing the bootstrap (used by the agent);
* :mod:`.bootstrap`: stdlib-only, copied next to the environment and run by the DCC;
* :mod:`.runtime`: ``DccContext``, one context per process, ``start``;
* :mod:`.plugins`: ``DccPlugin`` and contained plugin loading.

Nothing here imports a DCC module (``bpy``...): integrations do.
"""

from ._version import __version__
from .descriptor import DccDescriptor, DccInstall, DccProbe, ProbeFailed
from .plugins import DCC_API, DccPlugin, PluginRecord
from .runtime import ContextStamp, DccContext, DccRuntime, EntityRef, OpenDecision, decide_open

__all__ = [
    "DCC_API",
    "ContextStamp",
    "DccContext",
    "DccDescriptor",
    "DccInstall",
    "DccPlugin",
    "DccProbe",
    "DccRuntime",
    "EntityRef",
    "OpenDecision",
    "PluginRecord",
    "ProbeFailed",
    "__version__",
    "decide_open",
]
