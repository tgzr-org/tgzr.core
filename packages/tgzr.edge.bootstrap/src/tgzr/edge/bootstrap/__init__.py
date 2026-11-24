"""The tgzr executable's launcher: installs the TGZR desktop on the first run
behind a splash, then starts it (README; packaging/pyapp/build.py)."""

from ._version import __version__  # noqa: F401
from .launcher import main

__all__ = ["main"]
