"""community: configure an org for community usage.

Contract-first (V3-D10): ``contract`` imports without the org; the org installs
``tgzr.orgs.modules.community[org]`` and loads ``server``. This file must not
import the server.
"""

from ._version import __version__ as __version__
