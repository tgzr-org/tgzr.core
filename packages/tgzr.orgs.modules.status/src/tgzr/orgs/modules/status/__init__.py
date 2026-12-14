"""status: entity statuses typed by schemes that modules contribute, chosen per entity type
with a cascading setting (V3-D75, status.md).

Contract-first (V3-D10): ``tgzr.orgs.modules.status.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.status[org]`` and loads
``tgzr.orgs.modules.status.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
