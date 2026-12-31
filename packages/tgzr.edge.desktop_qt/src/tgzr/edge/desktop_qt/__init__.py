"""The TGZR desktop with a Qt window (V3-D21): the ``tgzr`` command, the window with the org
rail and the Manage view. desktop.md."""

from collections.abc import Sequence

from ._version import __version__  # noqa: F401

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    """The ``tgzr`` command. Qt is imported only when the window opens."""
    from tgzr.edge.desktop_common.cli import DesktopWindow
    from tgzr.edge.desktop_common.cli import main as desktop_main

    def run(*args: object, **kwargs: object) -> int:
        from .window import run_window

        return run_window(*args, **kwargs)  # type: ignore[arg-type]

    return desktop_main(argv, window=DesktopWindow("tgzr.edge.desktop_qt", run))
