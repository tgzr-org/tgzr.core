"""ThemeManager: the themes, the current one and the mode; applies them to pages and gives the config to store."""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from nicegui import app, ui
from pydantic import ValidationError

from ... import static_files
from .css import theme_css
from .model import BUILTIN_THEMES, MODES, Mode, Theme

CONFIG_VERSION = 1
DEFAULT_MODE: Mode = "dark"
DEFAULT_STORAGE_KEY = "tgzr.libs.nice-themes"

log = logging.getLogger(__name__)


class ThemeError(ValueError):
    """An invalid theme operation or configuration."""


class _ThemeStyle(ui.element, component="theme_style.js"):
    """Keeps the theme's <style> in the page head (one per page)."""

    def __init__(self, css: str) -> None:
        super().__init__()
        self._props["css"] = css


class ThemeHandle:
    """The theme applied to one page. ``preview(theme)`` shows another theme on this page only."""

    def __init__(self, manager: ThemeManager) -> None:
        static_files.register()  # the bundled fonts (BUNDLED_FONTS_URL)
        self.manager = manager
        self._preview: Theme | None = None
        self.style = _ThemeStyle(theme_css(manager.current))
        self.dark = ui.dark_mode(_dark_value(manager.mode))

    @property
    def is_deleted(self) -> bool:
        return self.style.is_deleted

    @property
    def theme(self) -> Theme:
        """The theme shown on this page (the preview, if any)."""
        return self._preview or self.manager.current

    def preview(self, theme: Theme | None) -> None:
        """Show ``theme`` on this page only (``None``: back to the manager's current theme)."""
        self._preview = theme
        self.refresh()

    def refresh(self) -> None:
        self.style.props["css"] = theme_css(self.theme)
        self.dark.value = _dark_value(self.manager.mode)


def _dark_value(mode: Mode) -> bool | None:
    return None if mode == "auto" else mode == "dark"


class ThemeManager:
    """The themes of an app, the current theme and the light/dark mode.

    The app stores ``config`` (a JSON-able dict) where it wants (a file, ``app.storage``, a database, per user
    or for everyone) and gives it back on init. ``on_change`` is called with the new config after each change.
    Call ``apply()`` in each page: it applies the theme and mode there, and keeps them up to date.

    Built-in themes are read-only: duplicate one to make a custom theme. Custom themes are in the config.

    :param config: a config from ``manager.config`` (default: the default theme, dark mode)
    :param on_change: called with the new config after each change, to store it
    :param builtins: the read-only themes (default: ``BUILTIN_THEMES``; add the installed packages' with
        ``available_themes()``)
    :param default_theme: the theme a new config starts on, and the lenient fallback (default, or when it is
        not one of ``builtins``: the first of them)
    :param lenient: load ``config`` without losing the user's own themes when the read-only themes changed
        (see :meth:`load`)
    """

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        on_change: Callable[[dict[str, Any]], Any] | None = None,
        builtins: Iterable[Theme] = BUILTIN_THEMES,
        default_theme: str | None = None,
        lenient: bool = False,
    ) -> None:
        self._builtins: dict[str, Theme] = {t.name: t for t in builtins}
        if not self._builtins:
            raise ThemeError("at least one built-in theme is needed")
        self.notices: list[str] = []  # what a lenient load repaired, for the logs
        if default_theme is not None and default_theme not in self._builtins:
            self.notices.append(
                f"the default theme {default_theme!r} is not installed: using {next(iter(self._builtins))!r}"
            )
            default_theme = None
        self.default_theme: str = default_theme or next(iter(self._builtins))
        self._custom: dict[str, Theme] = {}
        self._current = self.default_theme
        self._mode: Mode = DEFAULT_MODE
        self._handles: list[ThemeHandle] = []
        self._on_change = None
        if config is not None:
            self.load(config, lenient=lenient)
        self._on_change = on_change

    @classmethod
    def per_browser(
        cls,
        key: str = DEFAULT_STORAGE_KEY,
        *,
        reset_invalid: bool = False,
        builtins: Iterable[Theme] = BUILTIN_THEMES,
        default_theme: str | None = None,
        lenient: bool = False,
    ) -> ThemeManager:
        """A manager whose config is kept per browser, in NiceGUI's ``app.storage.user[key]``.

        Call it in a page function (it needs the request): each browser gets its own themes, mode and custom
        themes, kept across reloads and shared by its tabs (other open tabs follow on their next load).
        It needs a ``storage_secret`` in ``ui.run``.

        Note: ``app.storage.user`` is **storage on the server**, keyed by a browser cookie. By default
        NiceGUI keeps it in files on the server's disk, so it is **not suitable for horizontally scaled cloud
        apps**: other instances don't see it. Use it there only with a shared storage
        (NiceGUI's Redis storage, ``NICEGUI_REDIS_URL``), or store the config yourself.

        :param key: the key in ``app.storage.user``
        :param reset_invalid: if the stored config is invalid or outdated (e.g. it names a theme that no longer
            exists), start again from the defaults (logging a warning) instead of raising ``ThemeError``
        :param builtins: the read-only themes (default: ``BUILTIN_THEMES``)
        :param default_theme: the theme a new config starts on
        :param lenient: see :meth:`load`
        """
        storage = app.storage.user

        def store(config: dict[str, Any]) -> None:
            storage[key] = config

        try:
            return cls(
                storage.get(key), on_change=store, builtins=builtins, default_theme=default_theme, lenient=lenient
            )
        except ThemeError as e:
            if not reset_invalid:
                raise
            log.warning("ignoring the invalid theme config stored in app.storage.user[%r]: %s", key, e)
            storage.pop(key, None)
            return cls(on_change=store, builtins=builtins, default_theme=default_theme)

    # -- state -------------------------------------------------------------------------------

    @property
    def themes(self) -> dict[str, Theme]:
        """All themes by name: built-in first, then custom."""
        return {**self._builtins, **self._custom}

    @property
    def builtin_names(self) -> list[str]:
        return list(self._builtins)

    @property
    def custom_names(self) -> list[str]:
        return list(self._custom)

    def is_builtin(self, name: str) -> bool:
        return name in self._builtins

    @property
    def current(self) -> Theme:
        return self.themes[self._current]

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def config(self) -> dict[str, Any]:
        """The JSON-able config to store: the current theme, the mode and the custom themes."""
        return {
            "version": CONFIG_VERSION,
            "theme": self._current,
            "mode": self._mode,
            "themes": [t.model_dump(mode="json") for t in self._custom.values()],
        }

    def load(self, config: Mapping[str, Any], *, lenient: bool = False) -> None:
        """Replace the state with ``config``; raises ThemeError (and changes nothing) if it is invalid.

        ``lenient``: the read-only themes may have changed since the config was saved (a theme
        package installed or removed). A current theme that no longer exists becomes the default
        theme, and a custom theme whose name is now read-only is kept, renamed "<name> (mine)";
        :attr:`notices` says so. A config invalid in itself still raises."""
        if not isinstance(config, Mapping) or config.get("version") != CONFIG_VERSION:
            raise ThemeError(f"not a theme config of version {CONFIG_VERSION}")
        try:
            custom = [Theme.model_validate(t) for t in config.get("themes", [])]
        except ValidationError as e:
            raise ThemeError(f"invalid custom theme: {e}") from e
        current = config.get("theme", self.default_theme)
        notices: list[str] = []
        if lenient:
            for i, t in enumerate(custom):
                if t.name in self._builtins:
                    taken = set(self._builtins) | {c.name for c in custom}
                    new = f"{t.name} (mine)"
                    n = 2
                    while new in taken:
                        new, n = f"{t.name} (mine {n})", n + 1
                    notices.append(f"your theme {t.name!r} is now named {new!r} (an installed theme has its name)")
                    if current == t.name:
                        current = new
                    custom[i] = t.model_copy(update={"name": new})
        names = [t.name for t in custom]
        clash = [n for n in names if n in self._builtins] + [n for n in set(names) if names.count(n) > 1]
        if clash:
            raise ThemeError(f"custom theme names must be unique and not built-in: {sorted(set(clash))}")
        mode = config.get("mode", DEFAULT_MODE)
        if mode not in MODES:
            raise ThemeError(f"mode must be one of {MODES}, not {mode!r}")
        if current not in self._builtins and current not in names:
            if not lenient:
                raise ThemeError(f"unknown theme {current!r}")
            notices.append(f"the theme {current!r} is not installed any more: using {self.default_theme!r}")
            current = self.default_theme
        self.notices.extend(notices)
        self._custom = {t.name: t for t in custom}
        self._mode = mode
        self._current = current
        self._changed()

    # -- changes -----------------------------------------------------------------------------

    def select(self, name: str) -> None:
        """Make ``name`` the current theme."""
        if name not in self.themes:
            raise ThemeError(f"unknown theme {name!r}")
        self._current = name
        self._changed()

    def set_mode(self, mode: Mode) -> None:
        """Set the mode: "auto" (the system's), "light" or "dark"."""
        if mode not in MODES:
            raise ThemeError(f"mode must be one of {MODES}, not {mode!r}")
        self._mode = mode
        self._changed()

    def save(self, theme: Theme, *, replace: str | None = None) -> None:
        """Add or update a custom theme. ``replace``: the name of the custom theme it replaces (to rename it)."""
        theme = Theme.model_validate(theme.model_dump())
        if theme.name in self._builtins:
            raise ThemeError(f"{theme.name!r} is a built-in theme: save it under another name")
        if replace is None:
            self._custom[theme.name] = theme
        else:
            if replace not in self._custom:
                raise ThemeError(f"no custom theme {replace!r}")
            if theme.name != replace and theme.name in self._custom:
                raise ThemeError(f"a theme named {theme.name!r} already exists")
            self._custom = {
                (theme.name if n == replace else n): (theme if n == replace else t) for n, t in self._custom.items()
            }
            if self._current == replace:
                self._current = theme.name
        self._changed()

    def unique_name(self, base: str) -> str:
        """``base``, or ``base 2``, ``base 3``… : the first name no theme has."""
        name, i = base, 2
        while name in self.themes:
            name, i = f"{base} {i}", i + 1
        return name

    def duplicate(self, name: str, new_name: str | None = None) -> Theme:
        """A custom copy of theme ``name``, saved (default name: "<name> Copy", "<name> Copy 2"…)."""
        if name not in self.themes:
            raise ThemeError(f"unknown theme {name!r}")
        if new_name is None:
            new_name = self.unique_name(f"{name} Copy")
        elif new_name in self.themes:
            raise ThemeError(f"a theme named {new_name!r} already exists")
        try:
            theme = Theme.model_validate({**self.themes[name].model_dump(), "name": new_name})
        except ValidationError as e:
            raise ThemeError(f"invalid theme name {new_name!r}: {e.errors()[0]['msg']}") from e
        self.save(theme)
        return theme

    def rename(self, name: str, new_name: str) -> Theme:
        """Rename custom theme ``name`` (it stays current if it was)."""
        if name in self._builtins:
            raise ThemeError(f"{name!r} is a built-in theme")
        if name not in self._custom:
            raise ThemeError(f"no custom theme {name!r}")
        if new_name != name and new_name in self.themes:
            raise ThemeError(f"a theme named {new_name!r} already exists")
        try:
            theme = Theme.model_validate({**self._custom[name].model_dump(), "name": new_name})
        except ValidationError as e:
            raise ThemeError(f"invalid theme name {new_name!r}: {e.errors()[0]['msg']}") from e
        self.save(theme, replace=name)
        return theme

    def delete(self, name: str) -> None:
        """Delete a custom theme; if it was the current one, the default theme becomes current."""
        if name in self._builtins:
            raise ThemeError(f"{name!r} is a built-in theme")
        if name not in self._custom:
            raise ThemeError(f"no custom theme {name!r}")
        del self._custom[name]
        if self._current == name:
            self._current = self.default_theme
        self._changed()

    # -- pages -------------------------------------------------------------------------------

    def apply(self) -> ThemeHandle:
        """Apply the theme and mode to the current page, and keep them up to date there."""
        handle = ThemeHandle(self)
        self._handles = [h for h in self._handles if not h.is_deleted] + [handle]
        return handle

    def handle(self) -> ThemeHandle | None:
        """The handle of the current page (made by ``apply()``), if any."""
        client = ui.context.client
        return next((h for h in self._handles if not h.is_deleted and h.style.client is client), None)

    def _changed(self) -> None:
        self._handles = [h for h in self._handles if not h.is_deleted]
        for handle in self._handles:
            handle.refresh()
        if self._on_change is not None:
            self._on_change(copy.deepcopy(self.config))
