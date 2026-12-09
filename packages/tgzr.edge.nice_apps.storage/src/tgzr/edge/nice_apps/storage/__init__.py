"""Storage for tgzr.edge.nice_client (V3-D63): the org's storages on this computer.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    storage = "tgzr.edge.nice_apps.storage:StoragePlugin"

- :mod:`.app`: the Storages page and ``StorageService``'s implementation in the client;
- :mod:`.browse`: the Browse page (a folder in the storage and here, its URL holds the folder);
- :mod:`.forms`: a type's forms (the org's secrets picker);
- :mod:`.core`: the client's ``tgzr.libs.storage.Storages``.

The org module ``tgzr.orgs.modules.storage`` gives this app to every member. Other apps
require ``tgzr.libs.storage.StorageService``.
"""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

from . import browse as browse  # registers the Browse page
from .app import app

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["StoragePlugin", "app"]


class StoragePlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
