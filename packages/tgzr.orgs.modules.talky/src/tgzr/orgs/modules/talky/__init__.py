"""talky: conversations about entities (V3-D76, talky.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.talky.contract`` is all a client needs and imports
without the org; the org installs ``tgzr.orgs.modules.talky[org]`` and loads
``tgzr.orgs.modules.talky.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
