"""The MyStudio branding as an application finds and uses it."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
from nicegui.testing.user_simulation import user_simulation
from tgzr.edge.nice_brandings.example import STATIC, STUDIO_NAME, TAGLINE, MyStudioBranding
from tgzr.edge.nice_brandings.example.demo import build_page
from tgzr.libs.nice.branding import ENTRY_POINT_GROUP, find_branding_class, get_branding


@pytest.fixture(autouse=True)
def fresh_branding():
    """Each test builds the branding (and its routes) in its own NiceGUI app."""
    MyStudioBranding._instance = None
    get_branding.cache_clear()
    yield
    MyStudioBranding._instance = None
    get_branding.cache_clear()


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "mystudio"]
    assert declared == ["tgzr.edge.nice_brandings.example:MyStudioBranding"]


def test_it_is_the_installed_branding():
    assert find_branding_class() is MyStudioBranding
    assert MyStudioBranding.branding_weight > 0


def test_its_files_are_packaged():
    for name in ("mystudio_logo.svg", "mystudio.css", "favicon.png", "favicon.ico"):
        assert (STATIC / name).is_file(), name
    assert MyStudioBranding.static_url("favicon.png") == "/branding/mystudio/favicon.png"


async def test_an_application_uses_it():
    def root() -> None:
        branding = get_branding()
        branding.apply()
        branding.side_logo()

    async with user_simulation(root) as user:
        branding = get_branding()
        assert isinstance(branding, MyStudioBranding)
        await user.open("/")
        await user.should_see(STUDIO_NAME)
        await user.should_see(TAGLINE)
        http = user.http_client
        for name in ("mystudio.css", "favicon.png", "mystudio_logo.svg"):
            r = await http.get(branding.static_url(name))
            assert r.status_code == 200 and r.content == (STATIC / name).read_bytes(), name
        page = (await http.get("/")).text
        assert 'href="/branding/mystudio/mystudio.css"' in page
        assert "tgzr_assets/fonts" not in page  # fonts are the theme's (D68)


async def test_the_showcase_page():
    async with user_simulation(lambda: build_page(MyStudioBranding.get())) as user:
        await user.open("/")
        await user.should_see(marker="dark-switch")
        await user.should_see(STUDIO_NAME)
        for title in ("logo", "icon", "side_logo", "profile_pict", "front_logo", "banner_1", "banner_2"):
            await user.should_see(title)


def test_it_adds_its_theme_and_starts_users_on_it():
    from tgzr.edge.nice_brandings.example import THEMES
    from tgzr.libs.nice.tools.themes import THEMES_ENTRY_POINT_GROUP, ThemeManager, available_themes

    declared = [ep.value for ep in entry_points(group=THEMES_ENTRY_POINT_GROUP) if ep.name == "mystudio"]
    assert declared == ["tgzr.edge.nice_brandings.example:THEMES"]
    assert [t.name for t in THEMES] == ["My Studio"]
    assert "My Studio" in [t.name for t in available_themes()]
    manager = ThemeManager(builtins=available_themes(), default_theme=MyStudioBranding.default_theme)
    assert manager.current.name == "My Studio" and manager.is_builtin("My Studio")  # read-only
