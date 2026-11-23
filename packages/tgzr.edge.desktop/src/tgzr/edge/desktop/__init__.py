"""The TGZR desktop (V3-D21): the ``tgzr`` command, the window with the org
rail and the Manage view, deep links. desktop.md."""

from ._version import __version__  # noqa: F401
from .deeplink import DeepLink, parse_link

__all__ = ["DeepLink", "parse_link"]
