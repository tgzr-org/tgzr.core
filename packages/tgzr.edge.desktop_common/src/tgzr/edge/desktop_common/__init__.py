"""What every TGZR desktop window shares (V3-D21): the ``tgzr`` command line, deep links, the
default org of a new home, one desktop per home. desktop.md."""

from ._version import __version__  # noqa: F401
from .cli import DesktopOptions, DesktopWindow, main
from .deeplink import DeepLink, parse_link

__all__ = ["DeepLink", "DesktopOptions", "DesktopWindow", "main", "parse_link"]
