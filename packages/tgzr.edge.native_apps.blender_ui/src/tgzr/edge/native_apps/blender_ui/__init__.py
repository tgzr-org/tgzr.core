"""Deprecated: ``tgzr.edge.native_apps.blender_ui`` is now ``tgzr.edge.native_apps.blender_appui``.

This package only depends on the new one and re-exports it, so code importing it keeps
working. Loading it (importing it, or Blender loading its service package) prints a
deprecation warning. Depend on ``tgzr.edge.native_apps.blender_appui`` instead.
"""

from __future__ import annotations

import sys
import warnings

from tgzr.edge.native_apps.blender_appui import SERVICES as _APPUI_SERVICES
from tgzr.edge.native_apps.blender_appui import BlenderUI, ask_operator
from tgzr.libs.services import ServicePackage

from ._version import __version__ as __version__

__all__ = ["SERVICES", "BlenderUI", "ask_operator"]

DEPRECATION = (
    "tgzr.edge.native_apps.blender_ui is deprecated: use tgzr.edge.native_apps.blender_appui "
    "(same code; replace the requirement and the imports)."
)

# Printed too: a DeprecationWarning is hidden by default outside __main__, and inside Blender
# this is what shows in the console and in the run's log.
print(f"DeprecationWarning: {DEPRECATION}", file=sys.stderr)
warnings.warn(DEPRECATION, DeprecationWarning, stacklevel=2)

# The services come from tgzr.edge.native_apps.blender_appui (its own entry point). This one
# provides nothing: it is there so that Blender loading it prints the warning above.
SERVICES = ServicePackage("tgzr.edge.native_apps.blender_ui", provides=(), runtimes=_APPUI_SERVICES.runtimes)
