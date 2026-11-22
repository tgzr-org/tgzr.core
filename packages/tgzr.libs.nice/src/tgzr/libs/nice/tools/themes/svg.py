"""SVG patterns: the built-in ones, and the checks applied to uploaded ones."""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

MAX_SVG_BYTES = 50_000
PATTERNS_DIR = Path(__file__).parent / "patterns"

# elements that can run code, embed other documents or animate attributes (e.g. an href)
FORBIDDEN_ELEMENTS = {
    "script",
    "foreignObject",
    "iframe",
    "object",
    "embed",
    "animate",
    "animateMotion",
    "animateTransform",
    "set",
    "handler",
    "listener",
}
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(px)?\s*$")


class SvgError(ValueError):
    """An SVG that cannot be used as a pattern."""


@cache
def builtin_patterns() -> dict[str, str]:
    """The built-in patterns by name (from ``patterns/*.svg``)."""
    return {path.stem: path.read_text(encoding="utf-8").strip() for path in sorted(PATTERNS_DIR.glob("*.svg"))}


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def sanitize_svg(text: str) -> str:
    """A safe copy of an uploaded SVG, or SvgError.

    It must be a single ``<svg>`` document of at most ``MAX_SVG_BYTES``, without DOCTYPE or entities. Scripts,
    foreign content, animations, event attributes and references to anything but the document itself or an
    embedded raster image are removed. Missing width/height are taken from the viewBox.
    """
    if len(text.encode("utf-8")) > MAX_SVG_BYTES:
        raise SvgError(f"the SVG is larger than {MAX_SVG_BYTES // 1000} kB")
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise SvgError("DOCTYPE and entities are not allowed in an SVG pattern")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise SvgError(f"not valid XML: {e}") from None
    if _local(root.tag) != "svg":
        raise SvgError("the document is not an <svg>")

    parents = {child: parent for parent in root.iter() for child in parent}
    for element in list(root.iter()):
        if _local(element.tag) in FORBIDDEN_ELEMENTS and element in parents:
            parents[element].remove(element)
    for element in root.iter():
        for name, value in list(element.attrib.items()):
            local = _local(name).lower()
            if local.startswith("on"):
                del element.attrib[name]
            elif local == "href" and not (value.startswith("#") or re.match(r"data:image/(png|jpeg|gif|webp);", value)):
                del element.attrib[name]
            elif local == "style" and re.search(r"url\(\s*['\"]?(?!#)|expression\(|javascript:", value, re.I):
                del element.attrib[name]
    if "width" not in root.attrib or "height" not in root.attrib:
        width, height = _viewbox_size(root)
        root.set("width", root.get("width", f"{width:g}"))
        root.set("height", root.get("height", f"{height:g}"))
    tile_size(ET.tostring(root, encoding="unicode"))  # checks the size is usable
    return ET.tostring(root, encoding="unicode")


def _viewbox_size(root: ET.Element) -> tuple[float, float]:
    parts = (root.get("viewBox") or "").replace(",", " ").split()
    if len(parts) == 4:
        try:
            return float(parts[2]), float(parts[3])
        except ValueError:
            pass
    raise SvgError("the SVG needs width and height (in px) or a viewBox")


def tile_size(svg: str) -> tuple[float, float]:
    """The pattern's tile size in px, from its width and height."""
    root = ET.fromstring(svg)
    sizes = []
    for name in ("width", "height"):
        match = _LENGTH.match(root.get(name, ""))
        if match is None:
            raise SvgError(f"the SVG {name} must be a number of px, not {root.get(name)!r}")
        sizes.append(float(match.group(1)))
    if not all(1 <= s <= 2000 for s in sizes):
        raise SvgError("the SVG tile must be between 1 and 2000 px")
    return sizes[0], sizes[1]


def data_uri(svg: str) -> str:
    """The SVG as a base64 data URI (safe inside CSS ``url("…")``)."""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def resolve_pattern(pattern: str) -> str | None:
    """The SVG of a layer's ``pattern``: "" → None, a built-in name → its SVG, else the (uploaded) SVG itself."""
    if not pattern:
        return None
    return builtin_patterns().get(pattern, pattern)
