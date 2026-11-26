"""themes: theme models, a manager applying them to pages, and a switcher, an editor and a preview.

The app stores the config and restores it on init; everything else is here::

    from tgzr.libs.nice.tools.themes import ThemeManager, ThemeSwitcher

    themes = ThemeManager(load_config(), on_change=save_config)   # app init (config: a JSON-able dict)

    @ui.page("/")
    def page():
        themes.apply()                     # theme + light/dark mode on this page, kept up to date
        with ui.header():
            ThemeSwitcher(themes)

Needs NiceGUI (and pydantic, which NiceGUI brings).
"""

from .css import theme_css
from .manager import CONFIG_VERSION, DEFAULT_MODE, ThemeError, ThemeHandle, ThemeManager
from .model import (
    BUILTIN_THEMES,
    FONTS,
    MODES,
    TRACKING,
    Backgrounds,
    Mode,
    Palette,
    PatternLayer,
    Shape,
    Theme,
    Tracking,
    Typography,
)
from .pattern_field import PatternField
from .plugins import THEMES_ENTRY_POINT_GROUP, available_themes, installed_themes, load_theme
from .svg import SvgError, builtin_patterns, sanitize_svg
from .widgets import ThemeEditor, ThemePreview, ThemeSwitcher

__all__ = [
    "BUILTIN_THEMES",
    "THEMES_ENTRY_POINT_GROUP",
    "available_themes",
    "installed_themes",
    "load_theme",
    "CONFIG_VERSION",
    "DEFAULT_MODE",
    "Backgrounds",
    "PatternField",
    "PatternLayer",
    "SvgError",
    "builtin_patterns",
    "sanitize_svg",
    "FONTS",
    "MODES",
    "TRACKING",
    "Tracking",
    "Mode",
    "Palette",
    "Shape",
    "Theme",
    "ThemeEditor",
    "ThemeError",
    "ThemeHandle",
    "ThemeManager",
    "ThemePreview",
    "ThemeSwitcher",
    "Typography",
    "theme_css",
]
