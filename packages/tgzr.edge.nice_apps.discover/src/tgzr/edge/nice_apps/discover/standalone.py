"""``tgzr-discover``: the stories in a browser, without TGZR (needs nicegui:
the ``standalone`` extra). The TGZR theme and branding are applied here (a
standalone app may; the client applies its own to the app's pages)."""

from __future__ import annotations

import argparse
import logging

__all__ = ["build", "main"]


def build() -> None:
    """Register the pages ``/`` and ``/<story id>`` (``?slide=N``)."""
    from nicegui import ui
    from tgzr.libs.nice.branding.tgzr_branding import TGZRBranding
    from tgzr.libs.nice.tools.themes import ThemeManager, available_themes

    from .deck import StandaloneHost
    from .views import parse_slide, stories_page, story_page

    branding = TGZRBranding.get()
    themes = ThemeManager(None, builtins=available_themes(), default_theme="TGZR", lenient=True)

    def decorate() -> None:
        branding.apply()
        themes.apply()

    @ui.page("/", title="Discover TGZR")
    def stories() -> None:
        decorate()
        stories_page(StandaloneHost())

    @ui.page("/{story_id}", title="Discover TGZR")
    def story(story_id: str, slide: str = "1") -> None:
        decorate()
        story_page(StandaloneHost(), story_id, parse_slide(slide))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tgzr-discover", description="Discover TGZR: the stories in a browser.")
    parser.add_argument("--host", default="127.0.0.1", help="the address to listen on (default: %(default)s)")
    parser.add_argument("--port", type=int, default=8090, help="the port (default: %(default)s)")
    parser.add_argument("--no-show", action="store_true", help="do not open a browser")
    args = parser.parse_args(argv)
    try:
        from nicegui import ui
    except ImportError:
        parser.exit(
            1,
            "tgzr-discover needs NiceGUI: install the 'standalone' extra "
            '(uvx --from "tgzr.edge.nice_apps.discover[standalone]" tgzr-discover)\n',
        )
    from tgzr.libs.nice.branding.tgzr_branding import TGZRBranding

    logging.basicConfig(level=logging.INFO)
    build()
    ui.run(
        title="Discover TGZR",
        host=args.host,
        port=args.port,
        show=not args.no_show,
        reload=False,
        favicon=TGZRBranding.get().favicon(),
    )


if __name__ == "__main__":
    main()
