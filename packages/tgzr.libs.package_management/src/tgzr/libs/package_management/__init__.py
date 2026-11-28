"""Package management through uv, shared by the tgzr org and edge (D48).

* :mod:`.uv`: finding and running uv, streaming its output to a callback.
* :mod:`.uv_project`: :class:`UVProject`, a uv project (``pyproject.toml``,
  ``uv.lock``, ``.venv``) to create, edit, lock, sync and run.
* :mod:`.pyproject`: ``pyproject.toml`` as a pydantic model, written back
  without losing hand edits.
* :mod:`.project`: snapshot and restore a uv project's files.
* :mod:`.index`: read package indexes (PEP 691 JSON, PEP 503 HTML).
* :mod:`.catalog`: the products on indexes, with their store data
  (``tgzr_hub_data.toml`` and its fallbacks), cached on disk (D70).
* :mod:`.resolve`: merge declarations and resolve them for another platform.
* :mod:`.venv`: standalone virtual environments filled with ``uv pip``.
* :mod:`.plugin_manager`: re-exports :mod:`tgzr.libs.plugins` (V3-D50), plugins
  discovered through entry points.
"""

from tgzr.libs.package_management.catalog import Catalog, CatalogEntry, HubData, HubDataError, HubLinks, Kind
from tgzr.libs.package_management.index import IndexFile, IndexUnavailable, index_files, index_versions, latest_version
from tgzr.libs.package_management.plugin_manager import (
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
from tgzr.libs.package_management.project import ProjectSnapshot
from tgzr.libs.package_management.pyproject import Index, Project, PyProject, Source, UvSettings
from tgzr.libs.package_management.resolve import (
    Declared,
    LockFile,
    Merged,
    ResolutionError,
    Target,
    TargetError,
    compile_lock,
    lock_hash,
    merge,
    normalize_lock,
    resolve,
)
from tgzr.libs.package_management.uv import (
    UvCallback,
    UvEvent,
    UvEventKind,
    UvNotFound,
    UvResult,
    run,
    stream,
    uv_executable,
)
from tgzr.libs.package_management.uv_project import PackageChange, ProjectError, SyncReport, UVProject
from tgzr.libs.package_management.venv import VenvError, create_venv, pip_install, pip_list, venv_python

__all__ = [
    "Catalog",
    "CatalogEntry",
    "HubData",
    "HubDataError",
    "HubLinks",
    "IndexFile",
    "Kind",
    "index_files",
    "AmbiguousPlugin",
    "BrokenPlugin",
    "BrokenStage",
    "Declared",
    "LockFile",
    "Index",
    "IndexUnavailable",
    "ManagerReport",
    "Merged",
    "PackageChange",
    "Plugin",
    "PluginInfo",
    "PluginLoadError",
    "PluginManager",
    "PluginManagerRegistry",
    "PluginNotFound",
    "PluginOrigin",
    "PluginRefused",
    "Project",
    "ProjectError",
    "ProjectSnapshot",
    "PyProject",
    "ResolutionError",
    "Source",
    "SyncReport",
    "Target",
    "TargetError",
    "UVProject",
    "UvCallback",
    "UvEvent",
    "UvEventKind",
    "UvNotFound",
    "UvResult",
    "UvSettings",
    "VenvError",
    "compile_lock",
    "create_venv",
    "distributions_providing",
    "index_versions",
    "latest_version",
    "lock_hash",
    "merge",
    "normalize_lock",
    "pip_install",
    "pip_list",
    "resolve",
    "run",
    "stream",
    "uv_executable",
    "venv_python",
]
