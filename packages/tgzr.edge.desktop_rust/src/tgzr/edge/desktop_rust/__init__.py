"""The TGZR desktop with a small Rust window on the system's web engine: the ``tgzr-rust``
command. desktop.md."""

from collections.abc import Sequence

from ._version import __version__  # noqa: F401

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    """The ``tgzr`` command line, with this window."""
    from tgzr.edge.desktop_common.cli import DesktopWindow
    from tgzr.edge.desktop_common.cli import main as desktop_main

    def run(*args: object, **kwargs: object) -> int:
        from .window import run_window

        return run_window(*args, **kwargs)  # type: ignore[arg-type]

    return desktop_main(argv, window=DesktopWindow("tgzr.edge.desktop_rust", run))
