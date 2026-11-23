"""Example app for tgzr.edge.nice_client: provides the MOTD service.

A service-only app: no page, no widget. It defines the contract
(:class:`~.service.MotdService`) and provides its default implementation
(:class:`~.service.PoolMotd`) with ``ServicePriority.DEFAULT``, so any other
implementation installed replaces it.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    example_motd = "tgzr.edge.nice_apps.example_motd:MotdPlugin"
"""

from tgzr.edge.nice_apps.example_motd.service import MotdService, PoolMotd
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin
from tgzr.edge.nice_client.services import ServicePriority

try:
    from tgzr.edge.nice_apps.example_motd._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["MotdPlugin", "MotdService", "app"]

app = NiceApp(
    "example_motd",
    title="Message of the day",
    description="Provides the MOTD service (a message from a fixed pool).",
    icon="campaign",
    client_api=">=3,<4",  # services (D65): unchanged in client API 3
)
app.provide(MotdService, PoolMotd, priority=ServicePriority.DEFAULT)


class MotdPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
