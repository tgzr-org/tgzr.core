"""directory: the people of the organization.

Contract-first (V3-D10): ``tgzr.orgs.modules.directory.contract`` is all a
client needs and imports without the org; the org installs
``tgzr.orgs.modules.directory[org]`` and loads ``tgzr.orgs.modules.directory.server``.
This file must not import the server.
"""

from ._version import __version__ as __version__
