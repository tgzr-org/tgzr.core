"""Themes from installed packages, a default theme, and lenient loading (V3-D41)."""

from __future__ import annotations

import json

import pytest
from tgzr.libs.nice.tools import themes as themes_pkg
from tgzr.libs.nice.tools.themes import (
    BUILTIN_THEMES,
    Theme,
    ThemeError,
    ThemeManager,
    installed_themes,
    load_theme,
    plugins,
)

STUDIO = Theme(name="Studio")
NIGHT = Theme(name="Night")


class FakeDist:
    def __init__(self, name: str) -> None:
        self.name = name


def fake_entry_points(monkeypatch, entries: list[tuple[str, str, object]]) -> None:
    """(distribution, entry point name, what it loads)."""
    eps = []
    for dist, name, value in entries:

        def load(value=value):
            if isinstance(value, Exception):
                raise value
            return value

        ep = type(
            "EP", (), {"name": name, "value": f"fake:{name}", "dist": FakeDist(dist), "load": staticmethod(load)}
        )()
        eps.append(ep)
    monkeypatch.setattr(plugins.metadata, "entry_points", lambda group: eps)


def test_installed_themes_in_order_skipping_bad_and_taken(monkeypatch):
    fake_entry_points(
        monkeypatch,
        [
            ("zeta-look", "z", [NIGHT]),
            ("acme-look", "a", lambda: STUDIO),  # a callable
            ("acme-look", "b", ImportError("broken")),  # fails to load: skipped
            ("bad-look", "c", "not a theme"),  # skipped
            ("copy-look", "d", [Theme(name="Studio"), Theme(name="TGZR")]),  # names taken: skipped
        ],
    )
    assert [t.name for t in installed_themes()] == ["Studio", "Night"]  # by distribution, then name
    assert themes_pkg.available_themes()[: len(BUILTIN_THEMES)] == BUILTIN_THEMES


def test_load_theme_reads_an_export(tmp_path):
    path = tmp_path / "studio.json"
    path.write_text(json.dumps(STUDIO.model_dump(mode="json"), indent=2))  # as the Themes page exports it
    assert load_theme(path) == STUDIO
    (tmp_path / "bad.json").write_text("{}")
    with pytest.raises(ThemeError, match="not a theme"):
        load_theme(tmp_path / "bad.json")


def readonly() -> tuple[Theme, ...]:
    return (*BUILTIN_THEMES, STUDIO)


def test_the_default_theme():
    assert ThemeManager(builtins=readonly(), default_theme="Studio").current.name == "Studio"
    unknown = ThemeManager(builtins=readonly(), default_theme="Gone")
    assert unknown.current.name == "TGZR" and "Gone" in unknown.notices[0]
    m = ThemeManager(builtins=readonly(), default_theme="Studio")
    m.save(Theme(name="Mine"))
    m.select("Mine")
    m.delete("Mine")
    assert m.current.name == "Studio"  # back to the default theme


def config(current: str, *custom: str) -> dict:
    m = ThemeManager()
    for name in custom:
        m.save(Theme(name=name))
    data = m.config
    data["theme"] = current
    return data


def test_lenient_loading_keeps_the_users_themes():
    # The package that gave "Night" was removed: strict loading refuses, lenient falls back.
    saved = config("Night", "Mine")
    with pytest.raises(ThemeError, match="unknown theme"):
        ThemeManager(saved, builtins=readonly())
    m = ThemeManager(saved, builtins=readonly(), default_theme="Studio", lenient=True)
    assert m.current.name == "Studio" and m.custom_names == ["Mine"] and "Night" in m.notices[0]

    # A package now gives "Studio": the user's own "Studio" is kept, renamed, still current.
    saved = config("Studio", "Studio", "Studio (mine)")
    with pytest.raises(ThemeError, match="not built-in"):
        ThemeManager(saved, builtins=readonly())
    m = ThemeManager(saved, builtins=readonly(), lenient=True)
    assert m.custom_names == ["Studio (mine 2)", "Studio (mine)"]
    assert m.current.name == "Studio (mine 2)"

    with pytest.raises(ThemeError, match="version"):  # invalid in itself: still refused
        ThemeManager({"version": 0}, builtins=readonly(), lenient=True)
