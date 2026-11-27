"""SVG symbols: the bank every story shares, plus each story's own.

One ``.svg`` file is one symbol, named after the file: ``symbols/person.svg`` is
``person``; a story's ``<symbols_dir>/app.svg`` is ``<story id>.app``. A page
gets every symbol it may use once, as a hidden sprite (``<symbol>`` elements),
and slides draw them with ``<use>``.

Drawing rules, so that symbols follow the theme: fill and stroke with
``currentColor`` (the text color around the symbol) or the theme's colors
(``var(--q-primary)``, ``var(--q-secondary)``, ``var(--q-accent)``), never fixed
colors; no ``id`` inside a symbol (every symbol shares the page).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

__all__ = ["SHARED_DIR", "Symbol", "SymbolBank", "SymbolError", "load_symbol", "load_symbols"]

SHARED_DIR = Path(__file__).parent.parent / "symbols"
SVG_NS = "http://www.w3.org/2000/svg"
_VAR_ATTRS = {"fill", "stroke", "color", "stop-color", "flood-color"}
_ROOT_ONLY = {"viewBox", "width", "height", "x", "y", "version", "preserveAspectRatio", "xmlns"}


class SymbolError(ValueError):
    """A symbol file that cannot be used, or a slide asking for an unknown symbol."""


@dataclass(frozen=True)
class Symbol:
    id: str  # "person", "intro.app"
    view_box: tuple[float, float, float, float]
    body: str  # the markup inside the <svg>

    @property
    def dom_id(self) -> str:
        return "tgzr-sym-" + self.id.replace(".", "--")

    @property
    def aspect(self) -> float:
        """Height / width."""
        return self.view_box[3] / self.view_box[2]

    def symbol_markup(self) -> str:
        vb = " ".join(f"{v:g}" for v in self.view_box)
        return f'<symbol id="{self.dom_id}" viewBox="{vb}">{self.body}</symbol>'


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def load_symbol(path: Path, symbol_id: str) -> Symbol:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise SymbolError(f"symbol {symbol_id!r} ({path}): not valid SVG: {e}") from e
    if _local(root.tag) != "svg":
        raise SymbolError(f"symbol {symbol_id!r} ({path}): the root element is not <svg>")
    view_box = root.get("viewBox")
    try:
        if view_box:
            box = tuple(float(v) for v in view_box.replace(",", " ").split())
        else:
            box = (0.0, 0.0, float(root.get("width", "")), float(root.get("height", "")))
    except ValueError:
        box = ()
    if len(box) != 4 or box[2] <= 0 or box[3] <= 0:
        raise SymbolError(f"symbol {symbol_id!r} ({path}): give the <svg> a viewBox (or a width and a height)")
    for el in root.iter():
        el.tag = _local(el.tag)  # plain tags: the markup goes inside the page's own <svg>
        if "id" in el.attrib and el is not root:
            raise SymbolError(f"symbol {symbol_id!r} ({path}): no id inside a symbol (the page shares them)")
        # var(--q-primary) is CSS: not every browser takes it in an attribute, all do in a style.
        moved = [k for k, v in el.attrib.items() if "var(" in v and k in _VAR_ATTRS]
        if moved:
            style = ";".join(f"{k}:{el.attrib.pop(k)}" for k in moved)
            el.set("style", f"{el.get('style', '').rstrip(';')};{style}".lstrip(";"))
    body = "".join(ET.tostring(child, encoding="unicode") for child in root)
    # The root's presentation attributes (fill="none", stroke="currentColor"...) are kept on a <g>.
    styles = {k: v for k, v in root.attrib.items() if _local(k) not in _ROOT_ONLY and not k.startswith("{")}
    if styles:
        attrs = " ".join(f'{k}="{escape(v, {chr(34): "&quot;"})}"' for k, v in styles.items())
        body = f"<g {attrs}>{body}</g>"
    return Symbol(symbol_id, box, body)  # type: ignore[arg-type]


def load_symbols(folder: Path, prefix: str = "") -> dict[str, Symbol]:
    """Every ``*.svg`` of ``folder``, by id (``prefix`` + the file stem)."""
    found = {}
    for path in sorted(folder.glob("*.svg")):
        symbol_id = prefix + path.stem
        found[symbol_id] = load_symbol(path, symbol_id)
    return found


class SymbolBank:
    """The symbols one story can use: the shared ones and its own."""

    def __init__(self, symbols: dict[str, Symbol], story_id: str = "") -> None:
        self.symbols = symbols
        self.story_id = story_id

    @classmethod
    def for_story(cls, story_id: str, symbols_dir: Path | None) -> SymbolBank:
        symbols = load_symbols(SHARED_DIR)
        if symbols_dir is not None:
            symbols.update(load_symbols(symbols_dir, prefix=f"{story_id}."))
        return cls(symbols, story_id)

    def resolve(self, name: str) -> str:
        """``.app`` is the story's ``<story id>.app``; other names are used as given."""
        return f"{self.story_id}{name}" if name.startswith(".") else name

    def get(self, name: str) -> Symbol:
        symbol_id = self.resolve(name)
        try:
            return self.symbols[symbol_id]
        except KeyError:
            raise SymbolError(
                f"unknown symbol {symbol_id!r}: add {symbol_id.split('.')[-1]}.svg to "
                + ("the story's symbols folder" if "." in symbol_id else "the shared symbols (discover/symbols)")
            ) from None

    def sprite(self) -> str:
        """Every symbol, in a hidden <svg> the slides' <use> elements point to."""
        inner = "".join(s.symbol_markup() for s in self.symbols.values())
        return (
            f'<svg xmlns="{SVG_NS}" aria-hidden="true" width="0" height="0" '
            f'style="position:absolute;width:0;height:0;overflow:hidden"><defs>{inner}</defs></svg>'
        )
