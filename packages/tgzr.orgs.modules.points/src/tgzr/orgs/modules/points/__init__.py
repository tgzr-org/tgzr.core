"""points: wallets of points, for the people of every org that uses this one as its points org
(V3-D89, wishes.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.points.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.points[org]`` and loads
``tgzr.orgs.modules.points.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
