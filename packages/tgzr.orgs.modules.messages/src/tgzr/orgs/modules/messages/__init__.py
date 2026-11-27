"""messages: messages between the members of an org (V3-D45).

Contract-first (V3-D10): ``tgzr.orgs.modules.messages.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.messages[org]`` and loads
``tgzr.orgs.modules.messages.server``. This file must not import the server.
"""

from ._version import __version__ as __version__
