"""boosts: the points people earn by using TGZR and give to each other (V3-D89, wishes.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.boosts.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.boosts[org]`` and loads
``tgzr.orgs.modules.boosts.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
