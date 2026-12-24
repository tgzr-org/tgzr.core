"""tgzr.libs.naming: entity <-> path for folders, files and native apps' scenes (V3-D64, naming.md).

- :class:`NamingScheme` (entry point group ``tgzr.naming.schemes``) and the ``default``
  scheme (:class:`DefaultScheme`): pure functions of an entity's chain.
- :class:`Naming`: over an org session, a top-level entity's scheme from settings
  (``naming.scheme``); ``folder``, ``file``, ``entity_of``, ``scene_path``,
  ``entity_of_scene``, ``check``.
- :class:`NamingService`: the same for NiceApps, scripts and native apps (service package).
- :mod:`tgzr.libs.naming.testing`: a fake org tree and round trips for any scheme.

Python 3.10 and up, no UI toolkit: it runs inside native apps.
"""

from ._version import __version__ as __version__
from .naming import ENTRY_POINT_GROUP, Located, Naming, Problem, load_schemes, split_path
from .scheme import (
    MAX_SEGMENT,
    Ambiguous,
    DefaultScheme,
    FileSpec,
    NamingError,
    NamingScheme,
    NoEntity,
    SceneSpec,
    UnknownScheme,
    Unnameable,
    check_segment,
)
from .service import SERVICES, NamingService, SessionNamingService

__all__ = [
    "ENTRY_POINT_GROUP",
    "MAX_SEGMENT",
    "SERVICES",
    "Ambiguous",
    "DefaultScheme",
    "FileSpec",
    "Located",
    "Naming",
    "NamingError",
    "NamingScheme",
    "NamingService",
    "NoEntity",
    "Problem",
    "SceneSpec",
    "SessionNamingService",
    "UnknownScheme",
    "Unnameable",
    "check_segment",
    "load_schemes",
    "split_path",
]
