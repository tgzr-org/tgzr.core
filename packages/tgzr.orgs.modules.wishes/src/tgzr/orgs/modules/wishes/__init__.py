"""wishes: the org's wishlist, ranked by the trust members spend on it (V3-D89, wishes.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.wishes.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.wishes[org]`` and loads
``tgzr.orgs.modules.wishes.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
