"""A page showing every visual of the MyStudio branding.

    python -m tgzr.edge.nice_brandings.example.demo [--port 8090]

Needs nicegui and tgzr.libs.nice (the client venv, or the development workspace).
"""

from __future__ import annotations

import argparse

from tgzr.edge.nice_brandings.example import MyStudioBranding


def build_page(branding: MyStudioBranding) -> None:
    """The showcase, in the current page."""
    from nicegui import ui

    branding.apply()
    dark = ui.dark_mode(True)
    with ui.row().classes("w-full items-center gap-4 p-4"):
        branding.logo("w-[5em]")
        ui.label("Brandings: MyStudio").classes("text-xl")
        ui.space()
        ui.switch("Dark", value=True).bind_value(dark, "value").mark("dark-switch")
    with ui.column().classes("w-full items-center gap-12 p-8"):
        for title, draw in (
            ("logo", lambda: branding.logo("w-32")),
            ("icon", lambda: branding.icon()),
            ("side_logo", lambda: branding.side_logo().classes("max-w-[20em]")),
            ("profile_pict", lambda: branding.profile_pict()),
            ("front_logo", lambda: branding.front_logo()),
            ("banner_1", lambda: branding.banner_1(w="1000px", h="300px")),
            ("banner_2", lambda: branding.banner_2(w="1000px", h="300px")),
        ):
            ui.label(title).classes("text-sm opacity-60 font-mono")
            draw()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)

    from nicegui import ui

    branding = MyStudioBranding.get()
    ui.run(
        lambda: build_page(branding),
        title="MyStudio branding",
        favicon=branding.favicon(),
        port=args.port,
        reload=False,
        show_welcome_message=True,
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
