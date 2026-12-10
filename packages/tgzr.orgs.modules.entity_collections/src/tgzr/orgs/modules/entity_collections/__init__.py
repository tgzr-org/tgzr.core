"""entity_collections: entity collections and entity views (V3-D66, entity-collections.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.entity_collections.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.entity_collections[org]`` and loads
``tgzr.orgs.modules.entity_collections.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
