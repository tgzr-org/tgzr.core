"""Processes for tgzr.edge.nice_client (V3-D61): the runs the agent started for this org.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    processes = "tgzr.edge.nice_apps.processes:ProcessesPlugin"
"""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

from . import preferences_page  # noqa: F401 - it registers
from .app import app

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["ProcessesPlugin", "app"]


class ProcessesPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
