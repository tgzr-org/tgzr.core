"""Entity Collections for tgzr.edge.nice_client (V3-D66): collections and views seen from an
entity.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    entity_collections = "tgzr.edge.nice_apps.entity_collections:EntityCollectionsPlugin"

- :mod:`.app`: the app, its action contexts, the client's cached services;
- :mod:`.pages`: the list, a collection at an entity, a view's table, the New dialogs;
- :mod:`.actions`: the actions in the entity contexts and the app's menus;
- :mod:`.tiles`: a collection and a view on the home screen.

The org module ``tgzr.orgs.modules.entity_collections`` gives this app to every member. Other
apps require ``tgzr.libs.entity_collections.EntityCollectionsService`` (or ``EntityViewsService``).
"""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

from . import actions as actions  # registers the actions
from . import pages as pages  # registers the pages
from . import tiles as tiles  # registers the tiles
from .app import app

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["EntityCollectionsPlugin", "app"]


class EntityCollectionsPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
