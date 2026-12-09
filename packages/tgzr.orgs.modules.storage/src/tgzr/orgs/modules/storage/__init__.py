"""storage: named places apps move files to and from, typed by modules (V3-D63, storage.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.storage.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.storage[org]`` and loads
``tgzr.orgs.modules.storage.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
