"""Theme data: palettes (light and dark), typography, shape and backgrounds. Plain pydantic models, JSON-able."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from tgzr.libs.nice.controls.pydantic_ui import UI, ChoiceField, ColorField, ModelField, SliderField, StrField

from .pattern_field import PatternField
from .svg import SvgError, builtin_patterns, sanitize_svg

Mode = Literal["auto", "light", "dark"]
MODES: tuple[Mode, ...] = ("auto", "light", "dark")

FONTS: tuple[str, ...] = (
    "Lato",
    "Inter",
    "Nunito",
    "Poppins",
    "IBM Plex Sans",
    "Black Ops One",
    "Advent Pro",
    "Share Tech Mono",
    "VT323",
    "Quicksand",
    "Barlow",
    "Metal Mania",
)
"""Fonts suggested by the editor (any Google Fonts family name can be typed)."""

Tracking = Literal["tighter", "tight", "normal", "wide", "wider", "widest"]
TRACKING: dict[str, str] = {  # letter-spacing
    "tighter": "-0.05em",
    "tight": "-0.025em",
    "normal": "normal",
    "wide": "0.025em",
    "wider": "0.05em",
    "widest": "0.1em",
}

NAME_MAX_LENGTH = 60

HEX = r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$"
Color = Annotated[str, ColorField.Options(), Field(pattern=HEX)]
FontName = Annotated[str, Field(pattern=r"^[A-Za-z0-9 _-]*$", max_length=60)]


class Palette(BaseModel):
    """The colors of one mode (light or dark)."""

    model_config = ConfigDict(extra="forbid")

    primary: Color = "#5898d4"
    secondary: Color = "#26a69a"
    accent: Color = "#9c27b0"
    positive: Color = "#21ba45"
    negative: Color = "#c10015"
    info: Color = "#31ccec"
    warning: Color = "#f2c037"
    page: Annotated[Color, UI(hint="page background (behind everything)")] = "#ffffff"
    page_text: Annotated[Color | None, UI(hint="text on the page itself; empty: text")] = None
    chrome: Annotated[
        Color | None,
        UI(
            hint="header, footer and drawer background; empty: unchanged (primary header and footer, surface "
            "drawer); with an alpha (#rrggbbaa) it is translucent and blurred (surface blur)"
        ),
    ] = None
    chrome_text: Annotated[Color | None, UI(hint="text in header, footer and drawer; empty: unchanged")] = None
    surface: Annotated[Color, UI(hint="cards, menus, dialogs, tables: where content is read")] = "#ffffff"
    text: Annotated[Color, UI(hint="text on surfaces (and on the page unless page text is set)")] = "#1d1d1d"


class Typography(BaseModel):
    model_config = ConfigDict(extra="forbid")

    font: Annotated[
        FontName,
        StrField.Options(choices=FONTS),
        UI(hint="font family (pick or type a Google Fonts name); empty: the default (Roboto)"),
    ] = ""
    heading_font: Annotated[FontName, StrField.Options(choices=FONTS), UI(hint="for titles; empty: same as font")] = ""
    google_fonts: Annotated[
        bool, UI(hint="load the fonts from Google Fonts (Lato and Advent Pro are bundled: always loaded locally)")
    ] = True
    tracking: Annotated[
        Tracking, ChoiceField.Options(), UI(hint="letter spacing; normal keeps Quasar's own per style")
    ] = "normal"
    size: Annotated[
        int,
        SliderField.Options(),
        Field(ge=10, le=24, description="base text size in px (14: Quasar's); scales headings and rem sizes too"),
    ] = 14


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")

    radius: Annotated[int, SliderField.Options(), Field(ge=0, le=24, description="corner radius in px")] = 4
    gap: Annotated[
        float, SliderField.Options(step=0.25), Field(ge=0, le=3, description="NiceGUI default gap, in rem")
    ] = 1.0
    padding: Annotated[
        float, SliderField.Options(step=0.25), Field(ge=0, le=3, description="NiceGUI default padding, in rem")
    ] = 1.0
    shadows: Annotated[bool, UI(hint="off: flat cards, menus, buttons and drawers")] = True


PatternColor = Literal["text", "primary", "secondary", "accent", "positive", "negative", "info", "warning"]


class PatternLayer(BaseModel):
    """A background pattern, drawn in a palette color (so it follows light and dark mode)."""

    model_config = ConfigDict(extra="forbid")

    pattern: Annotated[str, PatternField.Options(), UI(hint="none, a built-in pattern, or an uploaded SVG")] = ""
    color: Annotated[PatternColor, UI(hint="the palette color the pattern is drawn in")] = "text"
    opacity: Annotated[float, SliderField.Options(step=0.01), Field(ge=0, le=1)] = 0.08
    scale: Annotated[float, SliderField.Options(step=0.25), Field(ge=0.25, le=4)] = 1.0

    @field_validator("pattern")
    @classmethod
    def _check_pattern(cls, value: str) -> str:
        if not value or value in builtin_patterns():
            return value
        if not value.lstrip().startswith("<"):
            raise ValueError(f"unknown pattern {value!r} (built-in: {', '.join(builtin_patterns())})")
        try:
            return sanitize_svg(value)  # stored configs are checked again: always the sanitized SVG
        except SvgError as e:
            raise ValueError(str(e)) from None


class Backgrounds(BaseModel):
    """Patterns for the page and the chrome (header, footer, drawer); surfaces stay plain for reading."""

    model_config = ConfigDict(extra="forbid")

    page: Annotated[PatternLayer, ModelField.Options(collapsed=True)] = PatternLayer()
    chrome: Annotated[PatternLayer, ModelField.Options(collapsed=True)] = PatternLayer()
    surface_opacity: Annotated[
        float,
        SliderField.Options(step=0.05),
        Field(ge=0.5, le=1, description="below 1, the page pattern shows through cards, menus and dialogs"),
    ] = 0.7
    surface_blur: Annotated[
        int,
        SliderField.Options(),
        Field(
            ge=0,
            le=24,
            description=(
                "blur in px of what shows through translucent surfaces (0: off; only used when surface "
                "opacity is below 1) and through a translucent chrome color"
            ),
        ),
    ] = 8


class Theme(BaseModel):
    """A theme: a light and a dark palette, typography and shape. The mode is chosen separately."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=NAME_MAX_LENGTH)]
    light: Annotated[Palette, ModelField.Options(collapsed=True)] = Palette()
    dark: Annotated[Palette, ModelField.Options(collapsed=True)] = Palette(
        page="#121212", surface="#1d1d1d", text="#ffffff"
    )
    typography: Annotated[Typography, ModelField.Options(collapsed=True)] = Typography()
    shape: Annotated[Shape, ModelField.Options(collapsed=True)] = Shape()
    backgrounds: Annotated[Backgrounds, ModelField.Options(collapsed=True)] = Backgrounds()


def _theme(
    name: str,
    light: dict,
    dark: dict,
    font: str = "",
    heading_font: str = "",
    page_pattern: str = "",
    chrome_pattern: str = "",
    **shape: object,
) -> Theme:
    return Theme(
        name=name,
        light=Palette(**light),
        dark=Palette(**{"page": "#121212", "surface": "#1d1d1d", "text": "#f5f5f5", **dark}),
        typography=Typography(font=font, heading_font=heading_font),
        shape=Shape(**shape),  # type: ignore[arg-type]
        backgrounds=Backgrounds(
            page=PatternLayer(pattern=page_pattern, color="primary", opacity=0.03),
            chrome=PatternLayer(pattern=chrome_pattern, color="text", opacity=0.07),
        ),
    )


BUILTIN_THEMES: tuple[Theme, ...] = (
    # TGZR: classy and near-colorless; graphite and warm paper, a muted champagne (dark) or bronze (light)
    # accent, muted status colors. Glossy: translucent, blurred header, drawers and surfaces; sharp-ish
    # corners; no patterns.
    Theme(
        name="TGZR",
        light=Palette(
            primary="#3c4249",
            secondary="#77746c",
            accent="#6c5c42",
            positive="#3d7650",
            negative="#a43d38",
            info="#3d6880",
            warning="#8c6a22",
            page="#efeeea",
            surface="#faf9f6",
            text="#1e2023",
            chrome="#d8d5cee0",
            chrome_text="#1e2023",
        ),
        dark=Palette(
            primary="#7a828b",
            secondary="#7d7a72",
            accent="#958870",
            positive="#86ad90",
            negative="#cf7a72",
            info="#86a6b9",
            warning="#cdae72",
            page="#0e0f11",
            surface="#1a1c20",
            text="#e7e5e0",
            chrome="#25282de0",
            chrome_text="#e7e5e0",
        ),
        typography=Typography(font="Lato", heading_font="Lato", tracking="wide", size=14, google_fonts=False),
        shape=Shape(radius=2, gap=0.25, padding=2),
        backgrounds=Backgrounds(surface_opacity=0.72, surface_blur=14),
    ),
    _theme(
        "Ocean",
        {"primary": "#0b6e99", "secondary": "#00a3a3", "accent": "#e5e8f5", "page": "#f4f8fb", "text": "#0f2530"},
        {
            "primary": "#4fb3e0",
            "secondary": "#33c4c4",
            "accent": "#ebeeff",  # near white, same hue: visible on the header (the primary)
            "page": "#0b1620",
            "surface": "#13222f",
            "text": "#e3eef5",
        },
        font="Inter",
        radius=8,
        page_pattern="waves",
        chrome_pattern="waves_flow",
    ),
    _theme(
        "Forest",
        {"primary": "#2e7d32", "secondary": "#8d6e63", "accent": "#f9a825", "page": "#f6f8f3", "text": "#1b2a1c"},
        {
            "primary": "#66bb6a",
            "secondary": "#bcaaa4",
            "accent": "#ffd54f",
            "page": "#101710",
            "surface": "#1a241a",
            "text": "#e6efe4",
        },
        font="Nunito",
        radius=12,
        gap=0.75,
        page_pattern="dots",
    ),
    _theme(
        "Ember",
        {"primary": "#d84315", "secondary": "#6d4c41", "accent": "#ffb300", "page": "#fffaf6", "text": "#2b1a12"},
        {
            "primary": "#ff7043",
            "secondary": "#a1887f",
            "accent": "#ffca28",
            "page": "#170f0b",
            "surface": "#241813",
            "text": "#f7ebe4",
        },
        font="Poppins",
        heading_font="Poppins",
        radius=16,
        page_pattern="zigzag",
        chrome_pattern="diagonal_flow",
    ),
    _theme(
        "Graphite",
        {
            "primary": "#37474f",
            "secondary": "#78909c",
            "accent": "#e1f4f2",  # near white, same hue: visible on the header
            "page": "#f5f5f5",
            "surface": "#ffffff",
            "text": "#212121",
        },
        {
            "primary": "#90a4ae",
            "secondary": "#b0bec5",
            "accent": "#f0f9f9",
            "page": "#151515",
            "surface": "#202020",
            "text": "#eeeeee",
        },
        font="IBM Plex Sans",
        radius=2,
        gap=0.5,
        padding=0.75,
        shadows=False,
        page_pattern="grid",
    ),
    # Green phosphor terminal: monospace, square corners; digital rain falling in the header and drawer.
    Theme(
        name="Matrix",
        light=Palette(
            primary="#0a7d24",
            secondary="#2e5d2e",
            accent="#00a33b",
            positive="#1fbf45",
            negative="#c4122f",
            info="#00838f",
            warning="#9e8500",
            page="#eef5ee",
            surface="#f7fbf7",
            text="#0b3d0b",
            chrome="#c8e6c9",
            chrome_text="#0b3d0b",
        ),
        dark=Palette(
            primary="#00ff41",
            secondary="#008f11",
            accent="#39ff14",
            positive="#00ff41",
            negative="#ff2e4c",
            info="#00e5ff",
            warning="#d4ff00",
            page="#000000",
            surface="#031103",
            text="#33ff66",
            chrome="#000000",
            chrome_text="#00ff41",
        ),
        typography=Typography(font="Share Tech Mono", heading_font="VT323", tracking="wide"),
        shape=Shape(radius=0, gap=0.75),
        backgrounds=Backgrounds(
            page=PatternLayer(pattern="scanlines", color="primary", opacity=0.05),
            chrome=PatternLayer(pattern="matrix_rain", color="positive", opacity=0.45),
            surface_opacity=0.85,
            surface_blur=4,
        ),
    ),
    # Icy blues and frosted surfaces; soft snowflakes of various sizes falling in the header and drawer.
    Theme(
        name="Winter",
        light=Palette(
            primary="#3a7bbf",
            secondary="#6d8fb0",
            accent="#8e7cc3",
            positive="#2e9d6a",
            negative="#c62f4b",
            info="#2a9fd6",
            warning="#e0a526",
            page="#f3f7fb",
            surface="#ffffff",
            text="#1c2b3a",
            chrome="#dce9f5",
            chrome_text="#1f3b5a",
        ),
        dark=Palette(
            primary="#7fb8ec",
            secondary="#8fb3d6",
            accent="#b8a9e6",
            positive="#6fd3a2",
            negative="#ff7a8f",
            info="#7cc8f0",
            warning="#f5c86a",
            page="#0b1522",
            surface="#14233a",
            text="#e8f1fa",
            chrome="#0e1d33",
            chrome_text="#e8f1fa",
        ),
        typography=Typography(font="Nunito", heading_font="Quicksand"),
        shape=Shape(radius=12),
        backgrounds=Backgrounds(
            page=PatternLayer(pattern="crosses", color="primary", opacity=0.03),
            chrome=PatternLayer(pattern="snowfall", color="primary", opacity=0.7),
            surface_opacity=0.8,
            surface_blur=10,
        ),
    ),  # Glowing embers: deep reds and oranges, fire sparks rising in the header and drawer, ash drifting on the page.
    Theme(
        name="Hell",
        light=Palette(
            primary="#c62800",
            secondary="#8d2b0b",
            accent="#ef6c00",
            positive="#6d8c00",
            negative="#b0002a",
            info="#d84315",
            warning="#e65100",
            page="#fff5ef",
            surface="#ffffff",
            text="#2b0d05",
            chrome="#ffdcc8",
            chrome_text="#5c1300",
        ),
        dark=Palette(
            primary="#ff4d1a",
            secondary="#c43c00",
            accent="#ffab00",
            positive="#c0ca33",
            negative="#ff1744",
            info="#ff8a65",
            warning="#ffc400",
            page="#0d0503",
            surface="#1c0a05",
            text="#ffe8d9",
            chrome="#240700",
            chrome_text="#ffb38a",
        ),
        typography=Typography(font="Barlow", heading_font="Metal Mania", tracking="wide"),
        shape=Shape(radius=4),
        backgrounds=Backgrounds(
            page=PatternLayer(pattern="snowfall", color="text", opacity=0.05),
            chrome=PatternLayer(pattern="sparks", color="warning", opacity=0.9, scale=1.25),
            surface_opacity=0.85,
            surface_blur=6,
        ),
    ),
    Theme(name="Default"),
)
