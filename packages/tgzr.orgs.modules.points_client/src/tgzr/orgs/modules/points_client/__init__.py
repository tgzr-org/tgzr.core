"""points_client: which org holds the points this org uses, and the receipts it signs (V3-D89,
wishes.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.points_client.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.points_client[org]`` and loads
``tgzr.orgs.modules.points_client.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
