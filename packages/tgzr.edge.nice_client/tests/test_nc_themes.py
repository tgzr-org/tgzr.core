"""The client's themes: the installed packages' themes, the branding's default
theme, and a saved config that survives theme packages coming and going (V3-D41)."""

from __future__ import annotations

from nc_helpers import client_runtime
from tgzr.edge.nice_client.manage import ThemeDocument
from tgzr.edge.nice_client.ui import load_theme_manager
from tgzr.libs.nice.tools.themes import BUILTIN_THEMES, Theme, ThemeManager

STUDIO, NIGHT = Theme(name="Studio"), Theme(name="Night")


def theme_document():
    rt = client_runtime("https://org.test", None)
    return rt.require_apps().get_app("manage").theme_document  # type: ignore[attr-defined]


def test_a_new_user_starts_on_the_brandings_theme():
    manager = load_theme_manager(theme_document(), default_theme="Studio", builtins=(*BUILTIN_THEMES, STUDIO))
    assert manager.current.name == "Studio" and manager.is_builtin("Studio")


def test_removing_a_theme_package_keeps_the_users_own_themes():
    document = theme_document()
    before = ThemeManager(builtins=(*BUILTIN_THEMES, NIGHT))
    before.save(Theme(name="Mine"))
    before.select("Night")  # from a package, removed since
    document.save(ThemeDocument(config=before.config))

    manager = load_theme_manager(document, default_theme="Studio", builtins=(*BUILTIN_THEMES, STUDIO))
    assert manager.current.name == "Studio" and manager.custom_names == ["Mine"]


def test_the_installed_themes_are_offered():
    manager = load_theme_manager(theme_document())  # this workspace has the example branding installed
    assert "My Studio" in manager.builtin_names
