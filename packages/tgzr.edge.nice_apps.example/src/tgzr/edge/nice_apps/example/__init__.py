"""Example app plugin for tgzr.edge.nice_client.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    example = "tgzr.edge.nice_apps.example:ExamplePlugin"

points at :class:`ExamplePlugin`, which the client builds without arguments
and asks for its app. The app itself is in :mod:`.app`.
"""

from tgzr.edge.nice_apps.example.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.example._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["ExamplePlugin", "app"]


class ExamplePlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
