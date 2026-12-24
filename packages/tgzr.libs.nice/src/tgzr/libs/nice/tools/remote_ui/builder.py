"""RemoteUI: build a UI like with ``nicegui.ui``, without NiceGUI, and dump it as JSON."""

from __future__ import annotations

import copy
import re
from typing import Any, Literal, Self

from . import actions as _actions
from .actions import Action
from .errors import RemoteUIError
from .schema import FORMAT_VERSION, check_json, validate, validate_actions, validate_node
from .spec import ElementSpec, element

AlignItems = Literal["start", "end", "center", "baseline", "stretch"]
Event = Action | list[Action] | None

_PROP = re.compile(r"""([^\s=]+)(?:=("[^"]*"|'[^']*'|\S+))?""")


def _split_classes(value: str | None) -> list[str]:
    return value.split() if value else []


def _parse_style(value: str | None) -> dict[str, str]:
    result = {}
    for declaration in (value or "").split(";"):
        if declaration.strip():
            key, sep, val = declaration.partition(":")
            if not sep:
                raise RemoteUIError(f"style: {declaration.strip()!r} is not 'property: value'")
            result[key.strip()] = val.strip()
    return result


def _parse_props(value: str | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for match in _PROP.finditer(value or ""):
        key, raw = match.group(1), match.group(2)
        if raw is None:
            result[key] = True
        elif raw[:1] in "\"'" and raw[-1:] == raw[:1] and len(raw) >= 2:
            result[key] = raw[1:-1]
        else:
            result[key] = raw
    return result


class RemoteElement:
    """An element recorded by RemoteUI. Style it like a NiceGUI element; the calls chain."""

    __slots__ = ("_node", "_ui")

    def __init__(self, ui: RemoteUI, node: dict[str, Any]) -> None:
        self._ui = ui
        self._node = node

    @property
    def type(self) -> str:
        return self._node["type"]

    def classes(self, add: str | None = None, *, remove: str | None = None, replace: str | None = None) -> Self:
        """Add, remove or replace (space separated) CSS classes."""
        current: list[str] = [] if replace is not None else list(self._node.get("classes", []))
        removed = set(_split_classes(remove))
        current = [c for c in current if c not in removed]
        for name in _split_classes(replace) + _split_classes(add):
            if name not in current:
                current.append(name)
        self._set("classes", current)
        return self

    def style(self, add: str | None = None, *, remove: str | None = None, replace: str | None = None) -> Self:
        """Add, remove or replace CSS declarations (``"color: red; margin: 0"``)."""
        current: dict[str, str] = {} if replace is not None else dict(self._node.get("style", {}))
        for key in _parse_style(remove):
            current.pop(key, None)
        current.update(_parse_style(replace))
        current.update(_parse_style(add))
        self._set("style", current)
        return self

    def props(self, add: str | None = None, *, remove: str | None = None) -> Self:
        """Add or remove Quasar props (``'flat color=primary label="a b"'``)."""
        current: dict[str, Any] = dict(self._node.get("props", {}))
        for key in _parse_props(remove):
            current.pop(key, None)
        current.update(_parse_props(add))
        self._set("props", current)
        return self

    def mark(self, *markers: str) -> Self:
        """Name this element so that actions can refer to it (values, target, set_value, open…)."""
        self._set("markers", [m for marker in markers for m in marker.split()])
        return self

    def tooltip(self, text: str) -> Self:
        """Show a tooltip on hover."""
        self._set("tooltip", text)
        return self

    def _set(self, key: str, value: Any) -> None:
        node = {**self._node, key: value}
        node.pop("children", None)
        validate_node(node, self._ui.catalog(), f"{self.type}()", children=False)
        if value:
            self._node[key] = value
        else:
            self._node.pop(key, None)


class RemoteContainer(RemoteElement):
    """An element that accepts children: use it with ``with``."""

    __slots__ = ()

    def __enter__(self) -> Self:
        self._ui._stack.append(self._node.setdefault("children", []))
        return self

    def __exit__(self, *_: object) -> None:
        self._ui._stack.pop()
        if not self._node["children"]:
            del self._node["children"]


class RemoteUI:
    """Build a UI like with ``nicegui.ui``, then ``dump()`` it as a JSON-able document.

    NiceGUI is not needed. Only the elements defined as methods here are available, with
    JSON-able arguments; events (``on_click``…) take actions from ``ui.actions``, never code.
    Render the document in a NiceGUI app with ``RemoteRenderer``.

    Subclass it to add elements: decorate a method with ``@element("dotted.path.Factory")``,
    and give ``YourUI.catalog()`` to the renderer.
    """

    actions = _actions

    def __init__(self) -> None:
        self._elements: list[dict[str, Any]] = []
        self._stack: list[list[dict[str, Any]]] = [self._elements]

    @classmethod
    def catalog(cls) -> dict[str, ElementSpec]:
        """The specs of all elements of this class: give it to ``RemoteRenderer(catalog=...)``."""
        specs: dict[str, ElementSpec] = {}
        for name in dir(cls):
            spec = getattr(getattr(cls, name, None), "__remote_ui_spec__", None)
            if isinstance(spec, ElementSpec):
                specs[spec.name] = spec
        return specs

    def dump(self) -> dict[str, Any]:
        """The document: ``{"remote_ui": 1, "elements": [...]}``, validated and JSON-able."""
        if len(self._stack) != 1:
            raise RemoteUIError("dump() inside a `with` block")
        doc = {"remote_ui": FORMAT_VERSION, "elements": copy.deepcopy(self._elements)}
        validate(doc, self.catalog())
        return doc

    def _add(self, spec: ElementSpec, arguments: dict[str, Any]) -> RemoteElement:
        node: dict[str, Any] = {"type": spec.name}
        kwargs, events = {}, {}
        for key, value in arguments.items():
            if key in spec.events:
                if value is None:
                    continue
                if callable(value):
                    raise RemoteUIError(
                        f"{spec.name}({key}=...): a remote UI cannot carry code; use an action from ui.actions"
                    )
                actions = [value] if isinstance(value, dict) else list(value)
                validate_actions(actions, f"{spec.name}({key}=...)")
                events[key] = copy.deepcopy(actions)
            else:
                check_json(value, f"{spec.name}({key}=...)")
                kwargs[key] = copy.deepcopy(list(value) if isinstance(value, tuple) else value)
        node["kwargs"] = kwargs
        if events:
            node["events"] = events
        validate_node(node, self.catalog(), f"{spec.name}()", children=False)
        self._stack[-1].append(node)
        return RemoteContainer(self, node) if spec.container else RemoteElement(self, node)

    # -- text and display ------------------------------------------------------------------

    @element("nicegui.ui.label")
    def label(self, text: str = "") -> RemoteElement: ...

    @element("nicegui.ui.markdown")
    def markdown(self, content: str = "", *, extras: list[str] | None = None) -> RemoteElement: ...

    @element("nicegui.ui.separator")
    def separator(self) -> RemoteElement: ...

    @element("nicegui.ui.space")
    def space(self) -> RemoteElement: ...

    @element("nicegui.ui.icon")
    def icon(self, name: str, *, size: str | None = None, color: str | None = None) -> RemoteElement: ...

    @element("nicegui.ui.badge")
    def badge(
        self, text: str = "", *, color: str | None = "primary", text_color: str | None = None, outline: bool = False
    ) -> RemoteElement: ...

    @element("nicegui.ui.chip")
    def chip(
        self,
        text: str = "",
        *,
        icon: str | None = None,
        color: str | None = "primary",
        text_color: str | None = None,
        on_click: Event = None,
    ) -> RemoteElement: ...

    @element("nicegui.ui.link", url_params=("target",))
    def link(self, text: str = "", target: str = "#", new_tab: bool = False) -> RemoteElement: ...

    @element("nicegui.ui.image", url_params=("source",))
    def image(self, source: str = "") -> RemoteElement: ...

    @element("nicegui.ui.spinner")
    def spinner(
        self,
        type: str | None = "default",
        *,
        size: str = "1em",  # noqa: A002
        color: str | None = "primary",
        thickness: float = 5.0,
    ) -> RemoteElement: ...

    @element("nicegui.ui.table")
    def table(
        self,
        *,
        rows: list[dict[str, Any]],
        columns: list[dict[str, Any]] | None = None,
        column_defaults: dict[str, Any] | None = None,
        row_key: str = "id",
        title: str | None = None,
        pagination: int | dict[str, Any] | None = None,
    ) -> RemoteElement: ...

    # -- layout ----------------------------------------------------------------------------

    @element("nicegui.ui.row", container=True)
    def row(self, *, wrap: bool = True, align_items: AlignItems | None = None) -> RemoteContainer: ...

    @element("nicegui.ui.column", container=True)
    def column(self, *, wrap: bool = False, align_items: AlignItems | None = None) -> RemoteContainer: ...

    @element("nicegui.ui.grid", container=True)
    def grid(self, *, rows: int | str | None = None, columns: int | str | None = None) -> RemoteContainer: ...

    @element("nicegui.ui.card", container=True)
    def card(self, *, align_items: AlignItems | None = None) -> RemoteContainer: ...

    @element("nicegui.ui.card_section", container=True)
    def card_section(self) -> RemoteContainer: ...

    @element("nicegui.ui.expansion", container=True, value=True)
    def expansion(
        self,
        text: str = "",
        *,
        caption: str | None = None,
        icon: str | None = None,
        group: str | None = None,
        value: bool = False,
        on_value_change: Event = None,
    ) -> RemoteContainer: ...

    @element("nicegui.ui.dialog", container=True, value=True)
    def dialog(self, *, value: bool = False) -> RemoteContainer: ...

    @element("tgzr.libs.nice.data.sortable.Sortable", container=True)
    def sortable(
        self,
        *,
        vertical: bool = True,
        on_change: Event = None,
        group: str | None = None,
        wrap: bool = False,
        align_items: AlignItems | None = None,
        animation: float = 0.15,
    ) -> RemoteContainer: ...

    # -- inputs ----------------------------------------------------------------------------

    @element("nicegui.ui.button", container=True)
    def button(
        self, text: str = "", *, on_click: Event = None, color: str | None = "primary", icon: str | None = None
    ) -> RemoteContainer: ...

    @element("nicegui.ui.input", value=True)
    def input(
        self,
        label: str | None = None,
        *,
        placeholder: str | None = None,
        value: str = "",  # noqa: A003
        password: bool = False,
        password_toggle_button: bool = False,
        prefix: str | None = None,
        suffix: str | None = None,
        on_change: Event = None,
        autocomplete: list[str] | None = None,
    ) -> RemoteElement: ...

    @element("nicegui.ui.textarea", value=True)
    def textarea(
        self, label: str | None = None, *, placeholder: str | None = None, value: str = "", on_change: Event = None
    ) -> RemoteElement: ...

    @element("nicegui.ui.number", value=True)
    def number(
        self,
        label: str | None = None,
        *,
        placeholder: str | None = None,
        value: float | None = None,
        min: float | None = None,
        max: float | None = None,
        precision: int | None = None,  # noqa: A002
        step: float | None = None,
        prefix: str | None = None,
        suffix: str | None = None,
        format: str | None = None,
        on_change: Event = None,
    ) -> RemoteElement: ...  # noqa: A002

    @element("nicegui.ui.checkbox", value=True)
    def checkbox(self, text: str = "", *, value: bool = False, on_change: Event = None) -> RemoteElement: ...

    @element("nicegui.ui.switch", value=True)
    def switch(self, text: str = "", *, value: bool = False, on_change: Event = None) -> RemoteElement: ...

    @element("nicegui.ui.select", value=True)
    def select(
        self,
        options: list[Any] | dict[str, Any],
        *,
        label: str | None = None,
        value: Any = None,
        on_change: Event = None,
        with_input: bool = False,
        multiple: bool = False,
        clearable: bool = False,
        new_value_mode: Literal["add", "add-unique", "toggle"] | None = None,
    ) -> RemoteElement:
        """A dropdown. ``new_value_mode`` lets the user type values that are not in ``options``
        (it implies ``with_input``), as NiceGUI's ``ui.select``."""

    @element("nicegui.ui.radio", value=True)
    def radio(
        self, options: list[Any] | dict[str, Any], *, value: Any = None, on_change: Event = None
    ) -> RemoteElement: ...

    @element("nicegui.ui.toggle", value=True)
    def toggle(
        self,
        options: list[Any] | dict[str, Any],
        *,
        value: Any = None,
        on_change: Event = None,
        clearable: bool = False,
    ) -> RemoteElement: ...

    @element("nicegui.ui.slider", value=True)
    def slider(
        self,
        *,
        min: float,
        max: float,
        step: float = 1.0,
        value: float | None = None,  # noqa: A002
        on_change: Event = None,
    ) -> RemoteElement: ...

    @element("nicegui.ui.date", value=True)
    def date(self, value: str | None = None, *, mask: str = "YYYY-MM-DD", on_change: Event = None) -> RemoteElement: ...
