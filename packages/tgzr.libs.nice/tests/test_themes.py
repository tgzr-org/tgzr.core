import asyncio
import base64
import json
import re

import pytest
from nicegui import app, ui
from nicegui.testing.user_interaction import UserInteraction
from pydantic import ValidationError
from tgzr.libs.nice.demo.app import root as demo_root
from tgzr.libs.nice.tools.themes import (
    BUILTIN_THEMES,
    FONTS,
    TRACKING,
    Backgrounds,
    Palette,
    PatternLayer,
    Shape,
    Theme,
    ThemeEditor,
    ThemeError,
    ThemeManager,
    ThemePreview,
    ThemeSwitcher,
    Typography,
    theme_css,
)
from tgzr.libs.nice.tools.themes.pattern_field import PatternField
from tgzr.libs.nice.tools.themes.svg import SvgError, sanitize_svg, tile_size


async def eventually(condition, timeout: float = 2.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    assert condition()


def click(user, element) -> None:
    UserInteraction(user, {element}, None).click()


def button_in(container, label: str):
    return next(el for el in container.descendants() if isinstance(el, ui.button) and el.props.get("label") == label)


# -- model and CSS ---------------------------------------------------------------------------


def test_css_follows_the_theme():
    theme = Theme(
        name="T",
        light=Palette(primary="#112233", page="#fefefe"),
        dark=Palette(primary="#445566", page="#010101", surface="#020202"),
        typography=Typography(font="Fira Sans", heading_font="Lora", size=16),
        shape=Shape(radius=10, gap=0.5, padding=2, shadows=False),
    )
    css = theme_css(theme)
    assert css.startswith(
        '@import url("https://fonts.googleapis.com/css2?family=Fira+Sans:wght@400;500;700'
        '&family=Lora:wght@400;500;700&display=swap");'
    )
    assert "body.body--light { --q-primary: #112233 !important;" in css
    assert "background: #fefefe !important" in css
    assert "body.body--dark { --q-primary: #445566 !important;" in css
    assert "--q-dark: #020202 !important; --q-dark-page: #010101 !important;" in css
    assert "font-family: 'Fira Sans', sans-serif;" in css and ".text-h6, h1" in css and "'Lora'" in css
    assert "font-size: 16px;" in css and "--nicegui-default-gap: 0.5rem;" in css
    assert "html { font-size: 18.29px; }" in css  # headings (rem) scale with the base size: 16 * 16 / 14
    assert "--nicegui-default-padding: 2.0rem;" in css and "border-radius: 10px;" in css
    assert "box-shadow: none !important" in css and ".q-layout__shadow:after { box-shadow: none" in css
    assert "body.body--dark .q-layout__shadow:after { box-shadow: 0 0 10px 2px rgba(0, 0, 0, 0.2)" in css
    assert "body.body--dark { --jse-theme-color: #2f6dd0;" in css  # ui.json_editor in dark mode
    assert "letter-spacing" not in css  # tracking "normal" keeps Quasar's
    wide = theme_css(Theme(name="W", typography=Typography(tracking="wider")))
    assert "body, body * { letter-spacing: 0.05em !important; }" in wide
    assert "body .q-icon, body .material-icons" in wide  # icons keep theirs
    default_css = theme_css(Theme(name="D"))
    assert "html { font-size: 16px; }" in default_css  # size 14 (Quasar's) keeps the browser default
    assert "@import" not in default_css and "font-family" not in default_css and "box-shadow: none" not in default_css


def test_bundled_fonts_load_locally_never_from_google():
    bundled = '@import url("/tgzr_assets/fonts/google/fonts.css");'
    tgzr = theme_css(BUILTIN_THEMES[0])  # Lato, google_fonts off
    assert tgzr.startswith(bundled) and "googleapis" not in tgzr
    lato_online = theme_css(Theme(name="L", typography=Typography(font="Lato", google_fonts=True)))
    assert lato_online.startswith(bundled) and "googleapis" not in lato_online
    mixed = theme_css(Theme(name="M", typography=Typography(font="Advent Pro", heading_font="Lora")))
    assert mixed.startswith(bundled + "\n" + '@import url("https://fonts.googleapis.com/css2?family=Lora:')
    assert "Advent" not in mixed.split("googleapis", 1)[1].split(")", 1)[0]
    offline = theme_css(Theme(name="O", typography=Typography(font="Inter", google_fonts=False)))
    assert "@import" not in offline and "font-family: 'Inter', sans-serif;" in offline


async def test_applying_a_theme_serves_the_bundled_fonts(simulate):
    manager = ThemeManager()

    def root():
        manager.apply()

    async with simulate(root) as user:
        await user.open("/")
        r = await user.http_client.get("/tgzr_assets/fonts/google/fonts.css")
        assert r.status_code == 200 and "font-family: 'Lato'" in r.text
        woff = re.search(r"url\(([^)]+\.woff2)\)", r.text).group(1)
        url = woff if woff.startswith("/") else "/tgzr_assets/fonts/google/" + woff.removeprefix("./")
        assert (await user.http_client.get(url)).status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        {"light": {"primary": "red; } body { display: none"}},
        {"light": {"primary": "#12345"}},
        {"typography": {"font": "x'; } * { color: red"}},
        {"typography": {"size": 100}},
        {"name": ""},
        {"unknown": 1},
    ],
)
def test_theme_validation_blocks_css_injection_and_bad_values(bad):
    with pytest.raises(ValidationError):
        Theme.model_validate({"name": "T", **bad})


def test_builtin_themes_are_valid_and_unique():
    names = [t.name for t in BUILTIN_THEMES]
    assert len(set(names)) == len(names) and names[0] == "TGZR" and names[-1] == "Default"
    for theme in BUILTIN_THEMES:
        assert Theme.model_validate(theme.model_dump()) == theme


# -- manager ---------------------------------------------------------------------------------


def test_manager_state_and_config_round_trip():
    changes = []
    manager = ThemeManager(on_change=changes.append)
    assert manager.current.name == "TGZR" and manager.mode == "dark" and changes == []
    manager.select("Ocean")
    manager.set_mode("light")
    copy = manager.duplicate("Ocean")
    assert copy.name == "Ocean Copy" and manager.duplicate("Ocean").name == "Ocean Copy 2"
    assert manager.unique_name("Ocean Copy") == "Ocean Copy 3" and manager.unique_name("New") == "New"
    manager.save(copy.model_copy(update={"name": "Mine"}), replace="Ocean Copy")
    assert manager.custom_names == ["Mine", "Ocean Copy 2"]
    manager.select("Mine")
    config = changes[-1]
    assert config == manager.config
    assert config["theme"] == "Mine" and config["mode"] == "light" and len(config["themes"]) == 2
    assert json.loads(json.dumps(config)) == config
    restored = ThemeManager(config)
    assert restored.config == config and restored.current == manager.current

    manager.delete("Mine")
    assert manager.current.name == "TGZR" and manager.custom_names == ["Ocean Copy 2"]
    assert ThemeManager({"version": 1}).mode == "dark"  # a config without a mode: the default one


def test_manager_errors():
    manager = ThemeManager()
    with pytest.raises(ThemeError):
        manager.select("Nope")
    with pytest.raises(ThemeError):
        manager.set_mode("dim")  # type: ignore[arg-type]
    with pytest.raises(ThemeError):
        manager.save(Theme(name="Ocean"))  # a built-in name
    with pytest.raises(ThemeError):
        manager.delete("Default")
    with pytest.raises(ThemeError):
        manager.delete("Nope")
    manager.save(Theme(name="A"))
    manager.save(Theme(name="B"))
    with pytest.raises(ThemeError):
        manager.save(Theme(name="B"), replace="A")  # renaming onto an existing theme
    with pytest.raises(ThemeError):
        manager.duplicate("A", "B")
    with pytest.raises(ThemeError):
        manager.duplicate("A", "x" * 61)  # too long for a theme name
    with pytest.raises(ThemeError):
        manager.rename("Ocean", "Sea")  # built-in
    with pytest.raises(ThemeError):
        manager.rename("A", "B")  # taken
    manager.select("A")
    assert manager.rename("A", "A2").name == "A2" and manager.current.name == "A2"
    assert manager.custom_names == ["A2", "B"] and manager.rename("A2", "A2").name == "A2"


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"version": 2},
        {"version": 1, "theme": "Nope"},
        {"version": 1, "mode": "dim"},
        {"version": 1, "themes": [{"name": "Ocean"}]},
        {"version": 1, "themes": [{"name": "A"}, {"name": "A"}]},
        {"version": 1, "themes": [{"name": "A", "light": {"primary": "red"}}]},
    ],
)
def test_invalid_config_raises_and_changes_nothing(config):
    manager = ThemeManager({"version": 1, "theme": "Forest", "mode": "light", "themes": []})
    before = manager.config
    with pytest.raises(ThemeError):
        manager.load(config)
    assert manager.config == before
    with pytest.raises(ThemeError):
        ThemeManager(config)


# -- pages -----------------------------------------------------------------------------------


async def test_apply_follows_changes_and_preview_is_per_page(simulate):
    manager = ThemeManager()
    handles = {}

    def root():
        handles["h"] = manager.apply()
        handles["again"] = manager.handle()

    async with simulate(root) as user:
        await user.open("/")
        handle = handles["h"]
        assert handles["again"] is handle
        assert handle.style.props["css"] == theme_css(manager.current) and handle.dark.value is True  # dark by default
        manager.select("Ember")
        manager.set_mode("auto")
        assert handle.dark.value is None
        manager.set_mode("dark")
        assert handle.style.props["css"] == theme_css(manager.themes["Ember"]) and handle.dark.value is True
        manager.set_mode("light")
        assert handle.dark.value is False
        handle.preview(manager.themes["Forest"])
        assert handle.theme.name == "Forest" and manager.current.name == "Ember"
        assert handle.style.props["css"] == theme_css(manager.themes["Forest"])
        handle.preview(None)
        assert handle.style.props["css"] == theme_css(manager.themes["Ember"])


async def test_switcher_selects_theme_and_mode(simulate):
    manager = ThemeManager()
    edits = []
    made = {}

    def root():
        manager.apply()
        made["switcher"] = ThemeSwitcher(manager, on_edit=lambda: edits.append(1))

    async with simulate(root) as user:
        await user.open("/")
        switcher = made["switcher"]
        click(user, switcher)
        item = next(
            el
            for el in switcher.menu.descendants()
            if isinstance(el, ui.item) and any(getattr(c, "text", None) == "Graphite" for c in el.descendants())
        )
        click(user, item)
        assert manager.current.name == "Graphite"
        toggle = next(el for el in switcher.menu.descendants() if isinstance(el, ui.toggle))
        toggle.value = "dark"
        assert manager.mode == "dark"
        click(user, button_in(switcher.menu, "Edit themes…"))
        assert edits == [1]


async def test_editor_duplicate_edit_save_use_delete(simulate):
    changes = []
    manager = ThemeManager(on_change=changes.append)
    made = {}

    def root():
        manager.apply()
        made["editor"] = ThemeEditor(manager)

    async with simulate(root) as user:
        await user.open("/")
        editor: ThemeEditor = made["editor"]
        assert editor.editing == "TGZR" and not editor.delete_button.enabled
        assert len(user.find(kind=ThemePreview).elements) == 1

        click(user, button_in(editor, "Duplicate"))
        dialog = await _name_dialog(user)
        assert editor.name_input.value == "TGZR Copy"  # the proposed name
        editor.name_input.value = "Ocean"  # taken: refused in the input
        click(user, button_in(dialog, "OK"))
        await asyncio.sleep(0.05)
        assert dialog.value and editor.name_input.error == "A theme has this name already"
        editor.name_input.value = "  "
        click(user, button_in(dialog, "OK"))
        await asyncio.sleep(0.05)
        assert dialog.value and editor.name_input.error == "Give the theme a name"
        editor.name_input.value = "Default copy for brand"
        click(user, button_in(dialog, "OK"))
        await eventually(lambda: editor.editing == "Default copy for brand")
        assert manager.custom_names == ["Default copy for brand"] and editor.delete_button.enabled

        click(user, button_in(editor, "Duplicate"))  # cancelled: nothing changes
        dialog = await _name_dialog(user)
        click(user, button_in(dialog, "Cancel"))
        await eventually(lambda: dialog.is_deleted)
        assert manager.custom_names == ["Default copy for brand"]

        editor.form.field_uis["name"].set_value("Brand")
        light = editor.form.field_uis["light"].form
        light.field_uis["primary"].set_value("#aa0000")
        editor._changed(editor.form)  # what the inputs' on_change does
        assert editor.handle.theme.light.primary == "#aa0000"  # previewed on this page
        assert manager.themes["Default copy for brand"].light.primary != "#aa0000"  # not saved yet

        click(user, button_in(editor, "Save"))
        assert manager.custom_names == ["Brand"] and manager.themes["Brand"].light.primary == "#aa0000"
        assert editor.editing == "Brand" and changes[-1]["themes"][0]["name"] == "Brand"

        click(user, button_in(editor, "Use"))
        assert manager.current.name == "Brand"

        editor.form.field_uis["light"].form.field_uis["accent"].set_value("#00aa00")  # unsaved; kept by rename
        click(user, button_in(editor, "Rename"))
        dialog = await _name_dialog(user)
        assert editor.name_input.value == "Brand"
        editor.name_input.value = "Ocean"
        click(user, button_in(dialog, "OK"))
        await asyncio.sleep(0.05)
        assert dialog.value and editor.name_input.error == "A theme has this name already"
        editor.name_input.value = "Brand 2"
        click(user, button_in(dialog, "OK"))
        await eventually(lambda: editor.editing == "Brand 2")
        assert manager.custom_names == ["Brand 2"] and manager.current.name == "Brand 2"
        assert editor.picker.value == "Brand 2" and "Brand" not in editor.picker.options
        assert editor.form.field_uis["name"].get_value() == "Brand 2"
        assert editor.form.field_uis["light"].form.field_uis["accent"].get_value() == "#00aa00"
        assert manager.themes["Brand 2"].light.accent != "#00aa00"  # still unsaved
        click(user, button_in(editor, "Save"))
        assert manager.themes["Brand 2"].light.accent == "#00aa00" and manager.custom_names == ["Brand 2"]

        click(user, button_in(editor, "Delete"))
        assert manager.custom_names == [] and manager.current.name == "TGZR" and editor.editing == "TGZR"
        assert not editor.rename_button.enabled  # built-in themes cannot be renamed


async def _name_dialog(user):
    found = []

    def opened():
        found[:] = [el for el in user.client.elements.values() if isinstance(el, ui.dialog) and el.value]
        return bool(found)

    await eventually(opened)
    return found[0]


async def test_editor_refuses_saving_a_builtin_name(simulate):
    manager = ThemeManager()
    made = {}

    def root():
        manager.apply()
        made["editor"] = ThemeEditor(manager, preview=False)

    async with simulate(root) as user:
        await user.open("/")
        editor = made["editor"]
        editor.form.field_uis["shape"].form.field_uis["radius"].set_value(20)
        click(user, button_in(editor, "Save"))  # still named "TGZR": built-in
        await user.should_see("built-in theme")
        assert manager.custom_names == []
        editor.form.field_uis["name"].set_value("Rounded")
        click(user, button_in(editor, "Save"))
        assert manager.themes["Rounded"].shape.radius == 20


async def test_preview_shows_a_menu_and_a_dialog(simulate):
    made = {}

    def root():
        ThemeManager().apply()
        made["preview"] = ThemePreview()

    async with simulate(root) as user:
        await user.open("/")
        preview: ThemePreview = made["preview"]
        items = [el for el in preview.menu.descendants() if isinstance(el, ui.menu_item)]
        assert len(items) == 4 and items[-1].props.get("disable") is True
        assert not preview.dialog.value
        click(user, button_in(preview, "Dialog"))
        await asyncio.sleep(0.05)
        assert preview.dialog.value
        click(user, button_in(preview.dialog, "OK"))
        await asyncio.sleep(0.05)
        assert not preview.dialog.value


async def test_demo_pages(simulate):
    for name, expected in (
        ("ThemeSwitcher", "The config the app stores"),
        ("ThemePreview", "Notify positive"),
        ("ThemeEditor", "Duplicate"),
    ):
        async with simulate(demo_root) as user:
            await user.open(f"/tools.themes/{name}")
            await user.should_see(f"from tgzr.libs.nice.tools.themes import {name}")
            await user.should_see(expected)


def test_tracking_values():
    assert list(TRACKING) == ["tighter", "tight", "normal", "wide", "wider", "widest"]
    with pytest.raises(ValidationError):
        Typography(tracking="loose")


async def test_per_browser_stores_in_user_storage(simulate):
    made = {}

    def root():
        made["manager"] = ThemeManager.per_browser()
        made["again"] = ThemeManager.per_browser()

    async with simulate(root) as user:
        await user.open("/")
        manager = made["manager"]
        manager.select("Forest")
        manager.set_mode("dark")
        with user.client:
            stored = app.storage.user["tgzr.libs.nice-themes"]
        assert stored["theme"] == "Forest" and stored["mode"] == "dark"
        await user.open("/")  # a reload in the same browser
        assert made["manager"].current.name == "Forest" and made["manager"].mode == "dark"


async def test_per_browser_invalid_config(simulate):
    made = {}

    def root():
        app.storage.user["tgzr.libs.nice-themes"] = {"version": 1, "theme": "Gone"}
        try:
            ThemeManager.per_browser()
        except ThemeError as e:
            made["error"] = e
        made["reset"] = ThemeManager.per_browser(reset_invalid=True)
        made["stored"] = app.storage.user.get("tgzr.libs.nice-themes")

    async with simulate(root) as user:
        await user.open("/")
        assert "Gone" in str(made["error"])
        assert made["reset"].current.name == "TGZR" and made["stored"] is None


async def test_editor_font_choices(simulate):
    manager = ThemeManager()
    made = {}

    def root():
        manager.apply()
        made["editor"] = ThemeEditor(manager, preview=False)

    async with simulate(root) as user:
        await user.open("/")
        editor = made["editor"]
        typo = editor.form.field_uis["typography"].form
        font = typo.field_uis["font"].element
        assert (
            isinstance(font, ui.select) and list(font.options) == list(FONTS) and font.value == "Lato"
        )  # the TGZR theme's
        assert isinstance(typo.field_uis["tracking"].element, ui.select)
        typo.field_uis["font"].set_value("Black Ops One")
        typo.field_uis["tracking"].set_value("widest")
        theme = editor.form.validate()
        assert theme.typography.font == "Black Ops One" and theme.typography.tracking == "widest"
        typo.field_uis["font"].set_value("Lora")  # any other Google font can be typed
        assert "Lora" in font.options and editor.form.validate().typography.font == "Lora"
        typo.field_uis["font"].set_value(None)  # cleared: the default font
        assert editor.form.validate().typography.font == ""


# -- backgrounds -----------------------------------------------------------------------------

STAR = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" onload="alert(1)">'
    '<script>alert(1)</script><a href="javascript:alert(1)"><path d="M5 0L6 4H10L7 6L8 10L5 7L2 10L3 6L0 4H4Z" '
    'style="fill: url(https://evil.test/x)"/></a><image href="https://evil.test/i.png"/></svg>'
)


def test_sanitize_svg():
    clean = sanitize_svg(STAR)
    for bad in ("script", "onload", "javascript:", "evil.test"):
        assert bad not in clean
    assert "<path" in clean and tile_size(clean) == (10, 10)  # size from the viewBox
    for text in (
        '<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"/>',
        "<html/>",
        "not xml",
        '<svg xmlns="http://www.w3.org/2000/svg"/>',  # no size at all
        '<svg xmlns="http://www.w3.org/2000/svg" width="10em" height="10"/>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">' + " " * 60_000 + "</svg>",
    ):
        with pytest.raises(SvgError):
            sanitize_svg(text)


def test_pattern_layer_validation():
    assert PatternLayer(pattern="dots").pattern == "dots"
    assert "script" not in PatternLayer(pattern=STAR).pattern  # uploaded SVGs are sanitized, also on load
    for bad in ("stars", "<svg broken"):
        with pytest.raises(ValidationError):
            PatternLayer(pattern=bad)
    with pytest.raises(ValidationError):
        PatternLayer(color="page")  # a palette text/brand color only


def test_background_css():
    plain = theme_css(Theme(name="P", backgrounds=Backgrounds(surface_opacity=1)))
    assert "::before" not in plain and "isolation" not in plain and "color-mix" not in plain
    assert "backdrop-filter" not in plain
    assert ".q-drawer" not in plain  # the drawer is chrome, unchanged by default
    # By default surfaces are translucent and blur what shows through them.
    assert (
        "{ background: color-mix(in srgb, #ffffff 70%, transparent); color: #1d1d1d; "
        "-webkit-backdrop-filter: blur(8px); backdrop-filter: blur(8px); }"
    ) in theme_css(Theme(name="D"))

    theme = Theme(
        name="B",
        light=Palette(page="#eeeeee", page_text="#111111", chrome="#222222", chrome_text="#fafafa", text="#333333"),
        backgrounds=Backgrounds(
            page=PatternLayer(pattern="dots", color="primary", opacity=0.1, scale=2),
            chrome=PatternLayer(pattern=STAR, opacity=0.2),
            surface_opacity=0.8,
            surface_blur=0,
        ),
    )
    css = theme_css(theme)
    assert "background: #eeeeee !important; color: #111111;" in css  # page and page text
    assert (
        "body.body--light .q-layout__section--marginal, body.body--light .q-drawer, body.body--light .tgzr-chrome, "
        "body.body--light .tgzr-drawer { background: #222222 !important; color: #fafafa !important; }"
    ) in css
    # Any element can take the chrome look with the class tgzr-chrome; without a chrome color, the header's.
    assert css.index(".tgzr-chrome { background: var(--q-primary); color: #fff; }") < css.index("body.body--light")
    # ... or the drawers' with tgzr-drawer: without a chrome color, Quasar's drawer (white, the dark surface).
    assert css.index(".tgzr-drawer { background: #fff; }") < css.index("body.body--light")
    assert "body.body--dark .tgzr-drawer { background: var(--q-dark); color: #fff; }" in css
    assert ".tgzr-chrome::before" in css
    assert (
        "body.body--light .q-card, body.body--light .q-menu, body.body--light .q-table__container "
        "{ background: color-mix(in srgb, #ffffff 80%, transparent); color: #333333; }" in css
    )
    assert "body.body--light::before { background-color: #5898d4; opacity: 0.1; }" in css
    assert "mask-size: 32px 32px;" in css  # dots are 16px, scale 2
    assert (
        ".q-layout__section--marginal::before, .q-drawer::before, .tgzr-chrome::before, .tgzr-drawer::before {" in css
        and "isolation: isolate" in css
    )
    uris = re.findall(r'url\("data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)"\)', css)
    assert len(uris) == 4  # webkit + standard, page + chrome
    assert all(base64.b64decode(u).startswith(b"<svg") for u in uris)
    assert "script" not in base64.b64decode(uris[-1]).decode()
    assert "backdrop-filter" not in css  # surface_blur=0: off
    blurred = theme.model_copy(update={"backgrounds": theme.backgrounds.model_copy(update={"surface_blur": 6})})
    assert (
        "{ background: color-mix(in srgb, #ffffff 80%, transparent); color: #333333; "
        "-webkit-backdrop-filter: blur(6px); backdrop-filter: blur(6px); }"
    ) in theme_css(blurred)
    opaque = blurred.model_copy(update={"backgrounds": blurred.backgrounds.model_copy(update={"surface_opacity": 1})})
    assert "backdrop-filter" not in theme_css(opaque)  # nothing shows through an opaque surface
    with pytest.raises(ValidationError):
        Backgrounds(surface_blur=-1)
    no_opacity = theme.model_copy(update={"backgrounds": Backgrounds(page=PatternLayer(pattern="dots", opacity=0))})
    assert "::before" not in theme_css(no_opacity)


def test_custom_pattern_config_round_trip():
    manager = ThemeManager()
    manager.save(Theme(name="Starry", backgrounds=Backgrounds(page=PatternLayer(pattern=STAR))))
    restored = ThemeManager(json.loads(json.dumps(manager.config)))
    assert restored.themes["Starry"].backgrounds.page.pattern == manager.themes["Starry"].backgrounds.page.pattern


async def test_editor_pattern_field(simulate):
    manager = ThemeManager()
    made = {}

    def root():
        manager.apply()
        made["editor"] = ThemeEditor(manager, preview=False)

    async with simulate(root) as user:
        await user.open("/")
        editor = made["editor"]
        backgrounds = editor.form.field_uis["backgrounds"].form
        page = backgrounds.field_uis["page"].form
        field = page.field_uis["pattern"]
        assert isinstance(field, PatternField) and field.get_value() == ""
        assert "dots" in field.select.options and "__custom__" not in field.select.options
        field.select.value = "waves"
        assert editor.handle.theme.backgrounds.page.pattern == "waves"  # previewed live
        field.set_custom(sanitize_svg(STAR))
        assert field.select.value == "__custom__" and field.get_value().startswith("<svg")
        editor.form.field_uis["name"].set_value("Starry")
        click(user, button_in(editor, "Save"))
        assert manager.themes["Starry"].backgrounds.page.pattern.startswith("<svg")
        assert "mask-image" in editor.handle.style.props["css"]


def test_a_translucent_chrome_is_blurred_like_surfaces():
    """A chrome color with an alpha (#rrggbbaa) gets the surface blur: a glossy header and drawers."""
    glossy = Theme(name="g", dark=Palette(chrome="#15171acc", text="#eeeeee"), backgrounds=Backgrounds(surface_blur=12))
    css = theme_css(glossy)
    assert re.search(r"background: #15171acc !important; -webkit-backdrop-filter: blur\(12px\)", css)
    opaque = Theme(name="o", dark=Palette(chrome="#15171a", text="#eeeeee"), backgrounds=Backgrounds(surface_blur=12))
    assert "#15171a !important; -webkit" not in theme_css(opaque)
    off = Theme(name="f", dark=Palette(chrome="#15171acc"), backgrounds=Backgrounds(surface_blur=0))
    assert "#15171acc !important; -webkit" not in theme_css(off)
