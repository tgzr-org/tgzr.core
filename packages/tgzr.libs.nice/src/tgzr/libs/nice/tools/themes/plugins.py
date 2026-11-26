"""Themes from installed packages (V3-D41).

A package declares its themes in the entry point group :data:`THEMES_ENTRY_POINT_GROUP`::

    [project.entry-points."tgzr.libs.nice.themes"]
    mystudio = "acme_look:THEMES"     # a Theme, a list of Themes, or a callable returning either

An app offers them next to the built-in ones::

    themes = ThemeManager(config, builtins=available_themes(), lenient=True)

A theme made on a Themes page (``ThemeEditor``) and exported as JSON ships as a file next to
the package's module: ``THEMES = load_theme(Path(__file__).parent / "my_studio.json")``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

from pydantic import ValidationError

from .manager import ThemeError
from .model import BUILTIN_THEMES, Theme

__all__ = ["THEMES_ENTRY_POINT_GROUP", "available_themes", "installed_themes", "load_theme"]

log = logging.getLogger("tgzr.libs.nice.themes")

THEMES_ENTRY_POINT_GROUP = "tgzr.libs.nice.themes"


def load_theme(path: str | Path) -> Theme:
    """A theme from a JSON file, as the Themes page exports it. Raises ThemeError."""
    try:
        return Theme.model_validate_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValidationError) as e:
        raise ThemeError(f"{path}: not a theme: {e}") from e


def _themes_of(value: object) -> list[Theme]:
    if callable(value) and not isinstance(value, Theme):
        value = value()
    if isinstance(value, Theme):
        return [value]
    if isinstance(value, Iterable) and not isinstance(value, str | bytes):
        found = list(value)
        if all(isinstance(t, Theme) for t in found):
            return found
    raise TypeError(f"not a Theme or a list of Themes: {type(value).__name__}")


def installed_themes(taken: Iterable[str] | None = None) -> tuple[Theme, ...]:
    """The themes the installed packages declare, by distribution then entry point name.

    An entry point that fails to load or gives no theme is logged and skipped, and so is a theme
    whose name is ``taken`` (the built-ins by default) or used by an earlier package."""
    names = {t.name for t in BUILTIN_THEMES} if taken is None else set(taken)
    found: list[Theme] = []
    eps = metadata.entry_points(group=THEMES_ENTRY_POINT_GROUP)
    for ep in sorted(eps, key=lambda e: ((e.dist.name if e.dist else "").lower(), e.name)):
        try:
            themes = _themes_of(ep.load())
        except Exception:  # noqa: BLE001 - one bad package never hides the others' themes
            log.warning("themes %r (%s) failed to load: skipped", ep.name, ep.value, exc_info=True)
            continue
        for theme in themes:
            if theme.name in names:
                log.warning("theme %r from %r: the name is taken, skipped", theme.name, ep.value)
                continue
            names.add(theme.name)
            found.append(theme)
    return tuple(found)


def available_themes() -> tuple[Theme, ...]:
    """The built-in themes, then the installed packages' themes."""
    return (*BUILTIN_THEMES, *installed_themes())
