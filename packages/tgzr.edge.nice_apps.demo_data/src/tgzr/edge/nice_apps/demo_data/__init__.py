"""Demo data for tgzr.edge.nice_client: projects, episodes and shots to test with.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    demo_data = "tgzr.edge.nice_apps.demo_data:DemoDataPlugin"

The app is in :mod:`.app`; what it creates (codes, names, the tree) is planned in :mod:`.plan`.
"""

from tgzr.edge.nice_apps.demo_data.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.demo_data._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["DemoDataPlugin", "app"]


class DemoDataPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
