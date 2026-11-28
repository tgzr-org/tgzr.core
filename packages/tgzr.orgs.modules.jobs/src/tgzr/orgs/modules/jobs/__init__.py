"""jobs: farm-neutral jobs (headless-and-farm.md, V3-D27).

Contract-first (V3-D10): ``tgzr.orgs.modules.jobs.contract`` is all a client
needs and imports without the org; the org installs
``tgzr.orgs.modules.jobs[org]`` and loads ``tgzr.orgs.modules.jobs.server``.
This file must not import the server.
"""

from ._version import __version__ as __version__
