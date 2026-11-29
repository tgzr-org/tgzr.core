"""entity_settings_example: settings inherited down the entity tree (V3-D49), as an example.

A module with no data of its own: it declares one settings key, ``entity_settings_example.look``
(a color and a tag list), that its app, ``tgzr.edge.nice_apps.entity_settings_example``, shows
and edits for the user's current entity.

Contract-first (V3-D10): ``tgzr.orgs.modules.entity_settings_example.contract`` is all a client
needs and imports without the org; the org installs ``tgzr.orgs.modules.entity_settings_example[org]``
and loads ``tgzr.orgs.modules.entity_settings_example.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
