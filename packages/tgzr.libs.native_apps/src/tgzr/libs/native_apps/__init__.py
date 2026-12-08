"""Native Apps without UI (V3-D61): the plugin contract and the runtime.

- :class:`NativeApp` (``plugin``): a native app plugin, entry point group ``tgzr.native_apps``;
- :class:`NativeApps` (``service``): runs the org's native apps in an entity's context;
- :class:`ConfigFile` (``config``): the executables on this computer;
- :class:`Environments` (``environments``): Python environments built from requirements.

The Native Apps app (``tgzr.edge.nice_apps.native_apps``) is its UI; the farm and scripts use it as is.
"""

from ._version import __version__ as __version__
from .config import AppConfig, ConfigFile, NativeAppsConfig
from .environments import Editable, EnvironmentFailed, Environments, Manifest, OpSource, Use, editable_package
from .plugin import (
    PLUGINS_GROUP,
    AmbiguousApp,
    BrokenPlugin,
    Install,
    LaunchRequest,
    LaunchSpec,
    NativeApp,
    NativeAppError,
    NoAppFor,
    NotConfigured,
    NotInstalled,
    UnknownApp,
    UnsupportedVersion,
    load_plugins,
)
from .service import EDITABLE_VAR, ENTRY_VAR, SITE_VAR, NativeApps, Runner, RunPlan, SettingsSource, native_apps_folder

__all__ = [
    "EDITABLE_VAR",
    "ENTRY_VAR",
    "PLUGINS_GROUP",
    "SITE_VAR",
    "AmbiguousApp",
    "AppConfig",
    "BrokenPlugin",
    "ConfigFile",
    "Editable",
    "EnvironmentFailed",
    "Environments",
    "Install",
    "LaunchRequest",
    "LaunchSpec",
    "Manifest",
    "NativeApp",
    "NativeAppError",
    "NativeApps",
    "NativeAppsConfig",
    "NoAppFor",
    "NotConfigured",
    "NotInstalled",
    "OpSource",
    "RunPlan",
    "Runner",
    "SettingsSource",
    "UnknownApp",
    "UnsupportedVersion",
    "Use",
    "editable_package",
    "load_plugins",
    "native_apps_folder",
]
