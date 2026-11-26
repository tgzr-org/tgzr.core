"""MyStudio: an example branding plugin (D67).

The look of a studio named MyStudio: a paint brush and a tablet pen crossed
over a canvas badge, the brush leaving a paint stroke and the pen a trail of
pixels. Installed in a TGZR client's venv, it replaces the TGZR branding:
:func:`tgzr.libs.nice.branding.get_branding` picks the installed branding with
the highest ``branding_weight``, found through the entry point declared in
``pyproject.toml``::

    [project.entry-points."tgzr.libs.nice.branding"]
    mystudio = "tgzr.edge.nice_brandings.example:MyStudioBranding"

What it shows:

* ``static_folder``: ``static/`` is served at ``/branding/mystudio/``
  (``static_url()`` builds the URLs): the CSS, the logo and the favicons.
* ``favicon()``: the page favicon, also the client's native window icon.
* ``_install()``: once per process, the CSS link (shared by every page).
* ``apply()``: in every page, what NiceGUI ties to one page.
* The logo methods the applications call (``logo``, ``side_logo``, ...).

Colors, fonts and dark mode are the theme's: a branding never deals with
fonts (the wordmark uses the theme's font). The package also declares a theme,
"My Studio" (V3-D41), made on a Themes page and exported as JSON
(``my_studio_theme.json``), and the branding makes it the theme users start with::

    [project.entry-points."tgzr.libs.nice.themes"]
    mystudio = "tgzr.edge.nice_brandings.example:THEMES"
"""

from __future__ import annotations

from pathlib import Path

from tgzr.libs.nice.branding import Branding
from tgzr.libs.nice.tools.themes import load_theme

__all__ = ["THEMES", "MyStudioBranding", "STATIC", "STUDIO_NAME", "TAGLINE"]

STATIC = Path(__file__).parent / "static"
STUDIO_NAME = "MyStudio"
TAGLINE = "paint · draw · animate"

# The themes this package adds to the client (entry point group tgzr.libs.nice.themes).
THEMES = [load_theme(Path(__file__).parent / "my_studio_theme.json")]


def _size(value: str) -> str:
    """A Tailwind size: ``"32px"`` becomes ``"[32px]"``."""
    return f"[{value}]" if value.endswith("px") else value


class MyStudioBranding(Branding):
    branding_weight = 10
    name = "mystudio"
    static_folder = STATIC
    default_theme = "My Studio"  # users start with this package's theme (V3-D41)

    def __init__(self) -> None:
        self.logo_svg = (STATIC / "mystudio_logo.svg").read_text(encoding="utf-8")
        super().__init__()  # serves static_folder, then calls _install()

    def favicon(self) -> Path:
        return STATIC / "favicon.png"

    def _install(self) -> None:
        from nicegui import ui

        ui.add_head_html(
            f'<link rel="stylesheet" type="text/css" href="{self.static_url("mystudio.css")}"/>', shared=True
        )

    def apply(self) -> None:
        from nicegui import ui

        ui.query(".nicegui-content").classes("p-0")  # the client's shell expects no padding

    # -- the visuals -----------------------------------------------------------------------

    def logo(self, classes="w-12"):
        from nicegui import ui

        return ui.html(self.logo_svg, sanitize=False).classes(f"mystudio-logo {classes}")

    def wordmark(self, size="text-4xl"):
        from nicegui import ui

        with ui.column(align_items="center").classes("gap-1") as top:
            ui.label(STUDIO_NAME).classes(f"mystudio-wordmark {size}")
            ui.label(TAGLINE).classes("mystudio-tagline text-xs")
        return top

    def side_logo(self, logo_classes="w-full"):
        from nicegui import ui

        with ui.column(align_items="center").classes("w-full gap-4 py-6") as top:
            with ui.column(align_items="center").classes("w-2/3"):
                self.logo(classes=logo_classes)
            self.wordmark("text-5xl")
        return top

    def front_logo(self, w="800px", h="600px"):
        from nicegui import ui

        with ui.column(align_items="center").classes(
            f"w-{_size(w)} h-{_size(h)} justify-center gap-6 mystudio-banner"
        ) as top:
            self.logo(classes="w-1/3")
            self.wordmark("text-7xl")
        return top

    def icon(self, w="32px", h="32px"):
        from nicegui import ui

        with ui.column(align_items="center").classes(f"w-{_size(w)} h-{_size(h)} place-content-center") as top:
            ui.image(self.static_url("favicon.png")).classes("w-full h-full")
        return top

    def profile_pict(self, w="350px", h="350px"):
        from nicegui import ui

        with ui.column(align_items="center").classes(f"w-{_size(w)} h-{_size(h)} place-content-center") as top:
            self.logo(classes="w-full")
        return top

    def banner_1(self, w="1400px", h="350px"):
        from nicegui import ui

        with ui.column(align_items="center").classes(
            f"w-{_size(w)} h-{_size(h)} justify-center gap-4 mystudio-banner"
        ) as top:
            self.logo(classes="h-1/2 w-auto aspect-square")
            self.wordmark("text-6xl")
        return top

    def banner_2(self, w="1400px", h="350px"):
        from nicegui import ui

        with ui.row(wrap=False, align_items="center").classes(
            f"w-{_size(w)} h-{_size(h)} justify-center gap-12 px-12 mystudio-banner"
        ) as top:
            self.logo(classes="h-3/4 w-auto aspect-square")
            self.wordmark("text-8xl")
        return top
