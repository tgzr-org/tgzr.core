"""``Branding``: the base of a look (logos, favicon).

A branding never deals with fonts: they are the theme's (D68).

Build one with :meth:`Branding.get`: one instance per branding class and per
process, created and installed on the first call. ``_install`` sets up what
NiceGUI shares between pages; :meth:`Branding.apply` is called in each page
for what NiceGUI ties to one page.

Applications do not pick a branding class: they call
:func:`tgzr.libs.nice.branding.get_branding`, which returns the installed
branding with the highest :attr:`Branding.branding_weight` (D67).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Self

STATIC_URL_ROOT = "/branding"


class Branding:
    # One per class: each subclass gets its own (see get()).
    _instance: ClassVar[Any] = None

    branding_weight: ClassVar[int] = 0
    """Among the installed brandings, :func:`~tgzr.libs.nice.branding.get_branding`
    uses the one with the highest weight. Read on the class: the others are never built."""

    name: ClassVar[str] = ""
    """The branding's URL namespace: its :attr:`static_folder` is served at
    ``/branding/<name>/``. Required with a static folder."""

    static_folder: ClassVar[Path | None] = None
    """A folder served at ``/branding/<name>/`` (see :meth:`static_url`), for the
    files the branding's pages load (images, CSS)."""

    default_theme: ClassVar[str | None] = None
    """The theme users start with until they pick another (V3-D41): a built-in theme or
    one an installed package declares (e.g. this branding's package). None: the first
    built-in theme (TGZR)."""

    @classmethod
    def get(cls) -> Self:
        """This class's branding for the process, created and installed on the first call."""
        # cls.__dict__, not getattr: a subclass never reuses its parent's instance.
        instance = cls.__dict__.get("_instance")
        if instance is None:
            instance = cls()
            cls._instance = instance
        return instance

    def __init__(self) -> None:
        """Prefer :meth:`get`: each instance installs the shared parts again."""
        if self.static_folder is not None:
            self._serve_static_folder(Path(self.static_folder))
        self._install()

    def _serve_static_folder(self, folder: Path) -> None:
        if not self.name:
            raise ValueError(f"{type(self).__qualname__} has a static_folder but no name")
        if not folder.is_dir():
            raise ValueError(f"{type(self).__qualname__}.static_folder is not a folder: {folder}")
        from nicegui import app

        app.add_static_files(f"{STATIC_URL_ROOT}/{self.name}", folder)

    @classmethod
    def static_url(cls, rel: str) -> str:
        """The URL of ``rel`` (a path inside :attr:`static_folder`)."""
        if not cls.name:
            raise ValueError(f"{cls.__qualname__} has no name")
        return f"{STATIC_URL_ROOT}/{cls.name}/{rel.lstrip('/')}"

    def favicon(self) -> Path | None:
        """The favicon file of the pages, also the native window's icon (``None``: NiceGUI's)."""
        return None

    def _install(self):
        """Once per process: what NiceGUI shares between pages."""

    def apply(self) -> None:
        """In every page that uses this branding: what NiceGUI ties to one page."""

    def logo(self, classes="w-12"):
        from nicegui import ui

        ui.label("LOGO").classes(f"border {classes}")

    def side_logo(self, logo_classes="w-full"):
        from nicegui import ui

        ui.label("SIDE LOGO").classes(f"border {logo_classes}")

    def front_logo(self, w="800px", h="600px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.row(align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.label("FRONT LOGO")

    def icon(self, w="32px", h="32px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} place-content-center bg-B"):
            ui.label("icon")

    def profile_pict(self, w="350px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.label("profile_pict").classes("border w-[500px] -m-[75px]")

    def banner_1(self, w="1400px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.column(align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.label("banner 1").classes("w-[500px] -m-[75px]")

    def banner_2(self, w="1400px", h="350px"):
        from nicegui import ui

        if w.endswith("px"):
            w = f"[{w}]"

        if h.endswith("px"):
            h = f"[{h}]"

        with ui.row(wrap=False, align_items="center").classes(f"w-{w} h-{h} bg-B"):
            ui.label("banner 2").classes("w-[500px] -m-[75px]")
