"""tasks: tasks assigned to people from the directory module.

Contract-first (V3-D10): ``tgzr.orgs.modules.tasks.contract`` is all a client
needs and imports without the org; the org installs
``tgzr.orgs.modules.tasks[org]`` and loads ``tgzr.orgs.modules.tasks.server``.
This file must not import the server.
"""

from ._version import __version__ as __version__
