"""naming: entity <-> path for folders, files and native apps' scenes, with schemes contributed by
modules and chosen per top-level entity (V3-D64, naming.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.naming.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.naming[org]`` and loads
``tgzr.orgs.modules.naming.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
