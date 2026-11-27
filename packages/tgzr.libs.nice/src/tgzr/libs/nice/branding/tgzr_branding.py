"""The TGZR look: the logo, its hover animation and the favicon.

Build it once per process with :meth:`TGZRBranding.get` (from
:class:`~.base.Branding`), which installs what
NiceGUI shares between pages (static routes, the CSS links), then call
:meth:`TGZRBranding.apply` in each page for what NiceGUI ties to one page
(the content padding, the logo hover script).

:func:`logo_svg` (the logo with its CSS inside) and :func:`animate_logos` show
the logo elsewhere (a slide, a page without this branding).

Colors, fonts, light / dark mode and shape are not set here: they are the
theme's (``tgzr.libs.nice.tools.themes``, built-in theme "TGZR"), which also
loads the font files (D68). Use both in a page: ``branding.apply()`` then
``theme_manager.apply()``.
"""

from __future__ import annotations

from pathlib import Path

from .. import static_files
from .base import Branding

__all__ = ["TGZRBranding", "animate_logos", "logo_svg"]

_CSS = (
    ("tgzr", "tgzr_logo.css"),
    ("tgzr", "tgzr_logo_anim.css"),
)


# The logo's hover animation: glows the pins under the cursor. Containers already
# animated are skipped, so it can run again for logos added later (a slide).
_ANIM_JS = """
for (const container of document.getElementsByClassName('tgzr_logo_container')) {
    if (container.dataset.tgzrAnimated) continue;
    container.dataset.tgzrAnimated = '1';
    container.addEventListener('mousemove', (e) => {
        const elements = document.elementsFromPoint(e.clientX, e.clientY);
        document.querySelectorAll('.glow').forEach(el => el.classList.remove('hovered'));
        elements.forEach(el => {
            if (el.classList.contains('glow')) el.classList.add('hovered');
        });
    });
    container.addEventListener('mouseleave', () => {
        document.querySelectorAll('.glow').forEach(el => el.classList.remove('hovered'));
    });
}
"""


def logo_svg(with_css: bool = True) -> str:
    """The TGZR logo's SVG markup. ``with_css``: its two stylesheets inside it (a
    ``<style>``), so it looks right on a page that did not install the branding."""
    svg = static_files.get_asset_content("tgzr", "tgzr_logo.svg")
    if not with_css:
        return svg
    css = "\n".join(static_files.get_asset_content(group, name) for group, name in _CSS)
    head_end = svg.index(">", svg.index("<svg")) + 1
    return f"{svg[:head_end]}<style>{css}</style>{svg[head_end:]}"


def animate_logos() -> None:
    """In a page: the hover animation for the TGZR logos shown so far."""
    from nicegui import ui

    ui.run_javascript(f"setTimeout(() => {{ {_ANIM_JS} }}, 100);")


class TGZRBranding(Branding):
    """The fallback of :func:`~tgzr.libs.nice.branding.get_branding` (not an entry
    point). Its files are served by ``static_files`` at ``/tgzr_assets``."""

    name = "tgzr"

    def __init__(self) -> None:
        static_files.register()
        self.logo_svg = static_files.get_asset_content("tgzr", "tgzr_logo.svg")
        super().__init__()

    def favicon(self) -> Path:
        return static_files.get_asset_path("favicon", "favicon.ico")

    def _install(self):
        self._install_css()

    def apply(self) -> None:
        """The per-page parts: call it in every page that uses this branding."""
        from nicegui import ui

        ui.query(".nicegui-content").classes("p-0")
        self._install_anim()

    def _install_css(self):
        from nicegui import ui

        for group, name in _CSS:
            ref = static_files.get_asset_ref(group, name)
            ui.add_head_html(f'<link rel="stylesheet" type="text/css" href="/{ref}"/>', shared=True)

    def _install_anim(self):
        animate_logos()

    def logo(self, classes="w-12"):
        from nicegui import ui

        ui.html(self.logo_svg, sanitize=False).classes(classes)

    def side_logo(self, logo_classes="w-full"):
        from nicegui import ui

        with ui.column(align_items="center").classes("w-full") as top:
            with ui.column(align_items="center").classes("w-2/3 gap-0"):
                self.logo(classes=logo_classes)
                ui.label("TGZR").classes("xxml-[1.3em] -mt-[.6em] tracking-[1.3em] text-6xl text-nowrap font-thin")
                ui.label("collaboration platform").classes(
                    "xxmt-[1em] xxml-[1em] tracking-[1em] text-xl text-nowrap font-thin"
                )
        return top

    def front_logo(self, w="800px", h="600px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.row(align_items="center").classes(f"w-{w} h-{h} bg-B") as top:
            ui.space()
            with ui.row(align_items="end").classes("w-full xh-2/3 xborder"):
                ui.space()
                ui.html(self.logo_svg, sanitize=False).classes("w-full -m-[75px]")
                ui.space()

            with ui.row().classes("w-full"):
                with ui.column(align_items="center").classes("w-full"):
                    with ui.row(align_items="center").classes("h-1/20 content-center -mt-14"):
                        ui.label("TGZR").classes("xxml-[1.3em] tracking-[1.3em] text-7xl text-nowrap font-thin")
                    with ui.row(align_items="start").classes("xw-full h-1/20"):
                        ui.label("collaboration platform").classes(
                            "xxmt-[1em] xxml-[1em] tracking-[1em] text-xl text-nowrap font-thin"
                        )
            ui.space()

        return top

    def icon(self, w="32px", h="32px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} place-content-center bg-B"):
            ui.html(self.logo_svg, sanitize=False).classes("w-12")

    def profile_pict(self, w="350px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.html(self.logo_svg, sanitize=False).classes("w-[500px] -m-[75px]")

    def banner_1(self, w="1400px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.html(self.logo_svg, sanitize=False).classes("w-[500px] -m-[75px]")

    def banner_2(self, w="1400px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.row(wrap=False, align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.space()
            with ui.column(align_items="center"):
                ui.html(self.logo_svg, sanitize=False).classes("w-[500px] -m-[75px]")
            ui.space()
            with ui.column().classes("w-[1/3] "):
                ui.label("TGZR").classes("tracking-[1.3em] text-9xl text-nowrap font-thin ")
                ui.label("collaboration platform").classes(
                    "mt-[1em] ml-[1em] tracking-[1.07em] text-2xl text-nowrap font-thin"
                )
            ui.space()
