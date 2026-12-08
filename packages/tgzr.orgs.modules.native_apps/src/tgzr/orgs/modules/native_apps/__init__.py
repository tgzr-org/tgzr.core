"""native_apps: the org side of Native Apps (V3-D61, native-apps.md).

Native Apps (``tgzr.edge.nice_apps.native_apps``) runs native apps (Blender, Krita...) from the desktop
through plugins users install. This module only:

- declares the settings key ``native_apps.settings``: per app, the version to run and the
  requirement and environment variable operations, per extension the app to use; the
  operations cascade down the entity tree (``tgzr.orgs.contract.cascading``);
- gives every member's client the Native Apps app (``edge_requirements``).

Contract-first (V3-D10): ``tgzr.orgs.modules.native_apps.contract`` is all a client needs and
imports without the org; the org installs ``tgzr.orgs.modules.native_apps[org]``. This file must
not import the server.
"""

from ._version import __version__ as __version__
