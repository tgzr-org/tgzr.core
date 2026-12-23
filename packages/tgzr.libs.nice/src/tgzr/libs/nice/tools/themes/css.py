"""The CSS of a theme."""

from __future__ import annotations

from urllib.parse import quote_plus

from .model import TRACKING, Palette, PatternLayer, Theme
from .svg import data_uri, resolve_pattern, tile_size

BRAND = ("primary", "secondary", "accent", "positive", "negative", "info", "warning")
SURFACES = (".q-card", ".q-menu", ".q-table__container")
# Header and footer, drawer, and any element given the class ``tgzr-chrome`` or
# ``tgzr-drawer`` (it must be positioned, e.g. ``relative`` or ``absolute``, for the
# chrome pattern to stay inside it).
CHROME = (".q-layout__section--marginal", ".q-drawer", ".tgzr-chrome", ".tgzr-drawer")
# Without a chrome color in the palette, the header and the drawers differ: ``tgzr-chrome``
# then looks like Quasar's header (the primary color), ``tgzr-drawer`` like Quasar's drawer
# (white, or the dark surface). The palettes' chrome rules (``!important``) override both.
CHROME_CLASS_BASE = (
    ".tgzr-chrome { background: var(--q-primary); color: #fff; }\n"
    ".tgzr-drawer { background: #fff; }\n"
    "body.body--dark .tgzr-drawer { background: var(--q-dark); color: #fff; }"
)
# NiceGUI's JSON editor (svelte-jsoneditor) has no dark theme of its own: its colors in dark mode,
# for every ``ui.json_editor`` (its variables, as svelte-jsoneditor's ``jse-theme-dark``).
JSON_EDITOR_DARK = "body.body--dark { --jse-theme-color: #2f6dd0; --jse-theme-color-highlight: #467cd2; --jse-background-color: #1e1e1e; --jse-text-color: #d4d4d4; --jse-text-color-inverse: #4d4d4d; --jse-main-border: 1px solid #4f4f4f; --jse-menu-color: #fff; --jse-modal-background: #2f2f2f; --jse-panel-background: #333333; --jse-panel-color: #d4d4d4; --jse-panel-color-readonly: #737373; --jse-panel-border: 1px solid #3c3c3c; --jse-panel-button-background-highlight: #464646; --jse-navigation-bar-background: #656565; --jse-navigation-bar-dropdown-color: #d4d4d4; --jse-context-menu-background: #4b4b4b; --jse-context-menu-background-highlight: #595959; --jse-context-menu-color: #d4d4d4; --jse-key-color: #9cdcfe; --jse-value-color: #d4d4d4; --jse-value-color-number: #b5cea8; --jse-value-color-boolean: #569cd6; --jse-value-color-null: #569cd6; --jse-value-color-string: #ce9178; --jse-value-color-url: #ce9178; --jse-delimiter-color: #949494; --jse-selection-background-color: #464646; --jse-hover-background-color: #343434; --jse-collapsed-items-background-color: #333333; --jse-collapsed-items-link-color: #b2b2b2; --jse-search-match-color: #724c27; --jse-search-match-outline: 1px solid #966535; --jse-search-match-active-color: #9f6c39; --jse-tag-background: #444444; --jse-tag-color: #bdbdbd; --jse-table-header-background: #333333; --jse-table-header-background-highlight: #424242; --jse-input-background: #3d3d3d; --jse-input-background-readonly: transparent; --jse-input-border: 1px solid #4f4f4f; }"
# Quasar's dark mode turns the shadow of raised drawers, headers and footers into a light glow:
# keep it a dark shadow, as in light mode (Quasar's light values). A theme without shadows still
# removes it (its rule is !important).
LAYOUT_SHADOW_DARK = (
    "body.body--dark .q-layout__shadow:after "
    "{ box-shadow: 0 0 10px 2px rgba(0, 0, 0, 0.2), 0 0px 10px rgba(0, 0, 0, 0.24); }"
)
# Font families bundled with tgzr.libs.nice (static_files, SIL OFL 1.1): a theme naming one
# loads it from there, never from Google Fonts, so a page needs no internet access for it.
BUNDLED_FONTS = ("Lato", "Advent Pro")
BUNDLED_FONTS_URL = "/tgzr_assets/fonts/google/fonts.css"


def _under(mode: str, selectors: tuple[str, ...], suffix: str = "") -> str:
    return ", ".join(f"body.body--{mode} {selector}{suffix}" for selector in selectors)


def _pattern_mask(layer: PatternLayer) -> str | None:
    """The mask declarations drawing ``layer``'s pattern, or None without a pattern."""
    svg = resolve_pattern(layer.pattern)
    if svg is None or layer.opacity == 0:
        return None
    width, height = tile_size(svg)
    uri = data_uri(svg)  # base64: nothing in it can end the url("…")
    size = f"{width * layer.scale:g}px {height * layer.scale:g}px"
    return (
        f'content: ""; pointer-events: none; -webkit-mask-image: url("{uri}"); mask-image: url("{uri}"); '
        f"-webkit-mask-repeat: repeat; mask-repeat: repeat; -webkit-mask-size: {size}; mask-size: {size};"
    )


def _palette_css(mode: str, palette: Palette, theme: Theme) -> str:
    surface_opacity = theme.backgrounds.surface_opacity
    surface = (
        palette.surface
        if surface_opacity >= 1
        else f"color-mix(in srgb, {palette.surface} {surface_opacity * 100:g}%, transparent)"
    )
    body = [_brand(palette)]
    if mode == "dark":
        body.append(f"--q-dark: {palette.surface} !important; --q-dark-page: {palette.page} !important;")
    body.append(f"background: {palette.page} !important; color: {palette.page_text or palette.text};")
    blur = theme.backgrounds.surface_blur
    backdrop = (
        f" -webkit-backdrop-filter: blur({blur}px); backdrop-filter: blur({blur}px);"
        if surface_opacity < 1 and blur > 0
        else ""
    )
    rules = [
        f"body.body--{mode} {{ {' '.join(body)} }}",
        f"{_under(mode, SURFACES)} {{ background: {surface}; color: {palette.text};{backdrop} }}",
    ]
    chrome = []
    if palette.chrome:
        chrome.append(f"background: {palette.chrome} !important;")
        if len(palette.chrome) == 9 and blur > 0:  # #rrggbbaa: a translucent chrome is blurred like surfaces
            chrome.append(f"-webkit-backdrop-filter: blur({blur}px); backdrop-filter: blur({blur}px);")
    if palette.chrome_text:
        chrome.append(f"color: {palette.chrome_text} !important;")
    if chrome:
        rules.append(f"{_under(mode, CHROME)} {{ {' '.join(chrome)} }}")
    for layer, selectors in ((theme.backgrounds.page, ("",)), (theme.backgrounds.chrome, CHROME)):
        if _pattern_mask(layer) is not None:
            target = f"body.body--{mode}::before" if selectors == ("",) else _under(mode, selectors, "::before")
            rules.append(
                f"{target} {{ background-color: {getattr(palette, layer.color)}; opacity: {layer.opacity:g}; }}"
            )
    return "\n".join(rules)


def _patterns_css(theme: Theme) -> list[str]:
    parts = []
    page = _pattern_mask(theme.backgrounds.page)
    if page:  # behind everything: z-index -1 under the body's content, above the page background
        parts.append(f"body::before {{ {page} position: fixed; inset: 0; z-index: -1; }}")
    chrome = _pattern_mask(theme.backgrounds.chrome)
    if chrome:  # isolation: the pattern stays above the element's background and below its content
        parts.append(
            f"{', '.join(CHROME)} {{ isolation: isolate; }}\n"
            f"{', '.join(c + '::before' for c in CHROME)} {{ {chrome} position: absolute; inset: 0; "
            "z-index: -1; }"
        )
    return parts


def _brand(palette: Palette) -> str:
    return " ".join(f"--q-{name}: {getattr(palette, name)} !important;" for name in BRAND)


def theme_css(theme: Theme) -> str:
    """The CSS applying ``theme``; it follows Quasar's ``body--light`` / ``body--dark`` classes."""
    light, dark, typo, shape = theme.light, theme.dark, theme.typography, theme.shape
    parts: list[str] = []
    fonts = [f for f in dict.fromkeys([typo.font, typo.heading_font]) if f]
    if any(f in BUNDLED_FONTS for f in fonts):
        parts.append(f'@import url("{BUNDLED_FONTS_URL}");')
    from_google = [f for f in fonts if f not in BUNDLED_FONTS]
    if typo.google_fonts and from_google:
        families = "&".join(f"family={quote_plus(f)}:wght@400;500;700" for f in from_google)
        parts.append(f'@import url("https://fonts.googleapis.com/css2?{families}&display=swap");')

    parts.append(CHROME_CLASS_BASE)  # before the palettes: their chrome rules win
    parts.append(JSON_EDITOR_DARK)
    parts.append(LAYOUT_SHADOW_DARK)
    parts.append(_palette_css("light", light, theme))
    parts.append(_palette_css("dark", dark, theme))
    parts.extend(_patterns_css(theme))

    # Quasar sizes headings and text-body classes in rem (relative to <html>, 16px by default) and body text
    # at 14px: scale both, so size 14 changes nothing and other sizes keep the proportions.
    parts.append(f"html {{ font-size: {typo.size * 16 / 14:.4g}px; }}")
    body = [
        f"font-size: {typo.size}px;",
        f"--nicegui-default-gap: {shape.gap}rem;",
        f"--nicegui-default-padding: {shape.padding}rem;",
    ]
    if typo.font:
        body.append(f"font-family: '{typo.font}', sans-serif;")
    parts.append(f"body {{ {' '.join(body)} }}")
    heading = typo.heading_font or typo.font
    if heading:
        parts.append(
            ".text-h1, .text-h2, .text-h3, .text-h4, .text-h5, .text-h6, h1, h2, h3, h4, h5, h6 "
            f"{{ font-family: '{heading}', sans-serif; }}"
        )

    if typo.tracking != "normal":
        # !important to beat Quasar's per-style letter-spacing; icons keep theirs (spacing breaks icon ligatures)
        parts.append(
            f"body, body * {{ letter-spacing: {TRACKING[typo.tracking]} !important; }}\n"
            "body .q-icon, body .material-icons, body [class*='material-symbols'] "
            "{ letter-spacing: normal !important; }"
        )

    radius = f"{shape.radius}px"
    parts.append(
        ".q-card, .q-menu, .q-btn:not(.q-btn--round), .q-field--outlined .q-field__control, "
        ".q-field--filled .q-field__control, .q-table__container, .rounded-borders "
        f"{{ border-radius: {radius}; }}"
    )
    if not shape.shadows:
        parts.append(
            ".q-card:not(.q-card--flat), .q-menu, .q-btn--standard:before, .q-table__container, "
            ".q-layout__shadow:after { box-shadow: none !important; }\n"
            ".q-card:not(.q-card--flat):not(.q-card--bordered) "
            "{ border: 1px solid rgba(128, 128, 128, 0.3); }"
        )
    return "\n".join(parts)
