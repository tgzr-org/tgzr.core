from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Literal, get_args

from nicegui import ui
from nicegui.events import (
    GenericEventArguments,
    Handler,
    UiEventArguments,
    ValueChangeEventArguments,
    handle_event,
)
from nicegui.slot import Slot

WireStyle = Literal["straight", "curved", "hbezier", "vbezier", "hvbezier", "vhbezier"]
Corner = Literal["top-left", "top-right", "bottom-left", "bottom-right"]

THEME_COLORS = ("primary", "secondary", "accent", "positive", "negative", "info", "warning", "dark")


def css_color(color: str) -> str:
    """``color`` for CSS: a color of the theme by name (``"primary"``), or any CSS color."""
    if color in THEME_COLORS:
        return f"var(--q-{color})"
    if re.fullmatch(r"[a-z]+(-[a-z]+)*-\d+", color):
        raise ValueError(f"{color!r} is a class name, not a color: use one of {THEME_COLORS} or a CSS color")
    return color


@dataclass(frozen=True)
class Wire:
    """A line between two ports. A color that is None is the one of the port at that end."""

    from_port: str
    to_port: str
    style: WireStyle = "hbezier"
    from_color: str | None = None
    to_color: str | None = None
    width: float = 2


@dataclass(kw_only=True, slots=True)
class ConnectEventArguments(UiEventArguments):
    """The user joined two ports. ``to_port`` is None when they dropped the wire on the background, at
    ``x``, ``y`` (pixels from the top left corner of the view): the place to offer a new node."""

    from_port: str
    """The port the user started from: it may be the input as well as the output."""
    to_port: str | None
    x: float
    y: float


@dataclass(kw_only=True, slots=True)
class WireEventArguments(UiEventArguments):
    """The user clicked a wire, at ``x``, ``y`` (pixels from the top left corner of the view)."""

    wire: Wire
    x: float
    y: float


class SchematicView(ui.element, component="tgzr_schematic_view.js"):
    """A surface to pan and zoom, with wires drawn between the ports of its content.

    Build the content in :attr:`viewport`, put a :class:`Port` in each thing to connect, and join
    ports with :meth:`add_wire`. Give the view a height: it fills its parent, and clips its content.

    The user drags (mouse, pen or finger) to pan, and turns the wheel or pinches to zoom around the
    pointer. All of it happens in the browser. The wires follow the ports by themselves when the
    content moves, grows or is hidden.

    :param fit: start with the whole content in view (default: ``False``, at its top left corner)
    :param min_zoom: smallest zoom, in percent (default: 10)
    :param max_zoom: largest zoom, in percent (default: 400)
    :param zoom_speed: how much one step of the wheel or one :meth:`zoom_in` zooms (default: 1.2)
    :param on_zoom: called after the zoom changed, with a ``ValueChangeEventArguments`` (percent)
    :param grid: dots on the background, which pan and zoom with the content (default: ``False``)
    :param on_connect: lets the user drag wires from port to port, and called when they did, with a
        :class:`ConnectEventArguments`: it is up to you to call :meth:`add_wire`
    :param can_connect: tells whether a wire may go from a port to another (their ids), in the order the
        user joins them: the others are dimmed and cannot be chosen (default: any other port)
    :param on_wire_click: lets the user click wires; called with a :class:`WireEventArguments`

    For the last three, give the attribute ``data-node`` to the element of each of your nodes
    (``ui.card().props("data-node")``): a wire dropped on a node goes to the closest port in it, and
    what is not in a node is the background.
    """

    def __init__(
        self,
        *,
        fit: bool = False,
        min_zoom: float = 10,
        max_zoom: float = 400,
        zoom_speed: float = 1.2,
        on_zoom: Handler[ValueChangeEventArguments[float]] | None = None,
        grid: bool = False,
        on_connect: Handler[ConnectEventArguments] | None = None,
        can_connect: Callable[[str, str], bool] | None = None,
        on_wire_click: Handler[WireEventArguments] | None = None,
    ) -> None:
        if not 0 < min_zoom <= 100 <= max_zoom:
            raise ValueError("min_zoom and max_zoom are percents around 100")
        if zoom_speed <= 1:
            raise ValueError("zoom_speed must be above 1")
        super().__init__()
        self._wires: dict[tuple[str, str], Wire] = {}
        self._zoom: float = 100
        self._zoom_handlers: list[Handler[ValueChangeEventArguments[float]]] = []
        self._props["fit"] = fit
        self._props["min-zoom"] = min_zoom
        self._props["max-zoom"] = max_zoom
        self._props["zoom-speed"] = zoom_speed
        self._props["grid"] = grid
        self._props["connects"] = False
        self._props["clicks-wires"] = False
        self._connect_handlers: list[Handler[ConnectEventArguments]] = []
        self._wire_handlers: list[Handler[WireEventArguments]] = []
        self._can_connect = can_connect
        if on_zoom:
            self.on_zoom(on_zoom)
        if on_connect:
            self.on_connect(on_connect)
        if on_wire_click:
            self.on_wire_click(on_wire_click)
        self.on("zoom", self._handle_zoom)
        self.on("connect-start", self._handle_connect_start)
        self.on("connect", self._handle_connect)
        self.on("wire-click", self._handle_wire_click)
        with self:
            self.viewport = ui.column(wrap=False, align_items="center").style("width: max-content")
            """The container that is panned and zoomed: the content goes there."""

    def hud(self, corner: Corner) -> Slot:
        """What stays in a corner, above the content: buttons, a title (``with view.hud("top-right"): ...``)."""
        if corner not in get_args(Corner):
            raise ValueError(f"corner must be one of {get_args(Corner)}, not {corner!r}")
        name = f"hud-{corner}"
        return self.slots.get(name) or self.add_slot(name)

    @property
    def grid(self) -> bool:
        """Whether the background has dots."""
        return self._props["grid"]

    @grid.setter
    def grid(self, value: bool) -> None:
        self._props["grid"] = value
        self.update()

    # -- pan and zoom ------------------------------------------------------------------------

    @property
    def zoom(self) -> float:
        """The zoom in percent, as last told by the browser."""
        return self._zoom

    def on_zoom(self, callback: Handler[ValueChangeEventArguments[float]]) -> None:
        """Add a handler called after the zoom changed."""
        self._zoom_handlers.append(callback)

    def set_zoom(self, percent: float) -> None:
        """Zoom to ``percent``, around the middle of the view."""
        self.run_method("setZoom", percent)

    def zoom_in(self) -> None:
        self.run_method("zoomStep", 1)

    def zoom_out(self) -> None:
        self.run_method("zoomStep", -1)

    def zoom_reset(self) -> None:
        self.set_zoom(100)

    def zoom_to_fit(self, *, padding: float = 24, max_zoom: float = 100) -> None:
        """Show the whole content, in the middle: never larger than ``max_zoom`` percent, with
        ``padding`` pixels around it. While the view is hidden or empty, it waits."""
        self.run_method("zoomToFit", padding, max_zoom)

    def pan(self, x: float, y: float) -> None:
        """Move the content by this many pixels of the screen."""
        self.run_method("panBy", x, y)

    def reveal(self, element: ui.element, *, padding: float = 24) -> None:
        """Move the content just enough to have ``element``, one of the content, in view with ``padding``
        pixels around it. It also follows a change of layout made at the same time (a pane that
        opens), until the user pans or zooms. While the view is hidden, it waits."""
        self.run_method("reveal", element.html_id, padding)

    def _handle_zoom(self, e: GenericEventArguments) -> None:
        previous, self._zoom = self._zoom, float(e.args)
        for handler in self._zoom_handlers:
            handle_event(
                handler,
                ValueChangeEventArguments(sender=self, client=self.client, value=self._zoom, previous_value=previous),
            )

    # -- wires -------------------------------------------------------------------------------

    @property
    def wires(self) -> list[Wire]:
        return list(self._wires.values())

    def add_wire(
        self,
        from_port: str,
        to_port: str,
        *,
        style: WireStyle = "hbezier",
        from_color: str | None = None,
        to_color: str | None = None,
        width: float = 2,
    ) -> Wire:
        """Join two ports, by their ids. Joining them again changes the wire they have.

        A wire is drawn while both its ports are in the view and visible: it can be added before them.

        :param style: ``"straight"``; ``"curved"``, an arc; or a curve leaving and arriving
            horizontally (``"hbezier"``), vertically (``"vbezier"``), or one then the other
            (``"hvbezier"``, ``"vhbezier"``)
        :param from_color: a theme color (``"primary"``) or a CSS one (default: the port's)
        :param to_color: the same, for the other end
        :param width: in pixels, at 100 % (default: 2)
        """
        if style not in get_args(WireStyle):
            raise ValueError(f"style must be one of {get_args(WireStyle)}, not {style!r}")
        for color in (from_color, to_color):
            if color is not None:
                css_color(color)  # refused now, not when it is sent
        wire = Wire(from_port, to_port, style, from_color, to_color, width)
        if self._wires.get((from_port, to_port)) != wire:
            self._wires[from_port, to_port] = wire
            self.update()
        return wire

    def has_wire(self, port_id: str) -> bool:
        """Whether a wire starts or ends at this port."""
        return any(port_id in ends for ends in self._wires)

    def remove_wire(self, from_port: str, to_port: str) -> None:
        """Remove the wire between two ports, if there is one."""
        if self._wires.pop((from_port, to_port), None):
            self.update()

    def remove_wires(self, port_id: str) -> None:
        """Remove the wires starting or ending at a port."""
        self._wires = {ends: wire for ends, wire in self._wires.items() if port_id not in ends}
        self.update()

    def clear_wires(self) -> None:
        self._wires.clear()
        self.update()

    def update_ports(self) -> None:
        """Draw the wires again. Rarely needed: only when ports moved without any change of the
        page's elements, sizes, classes or styles (a script moving a canvas, for example)."""
        self.run_method("schedule")

    # -- wires the user makes and clicks -------------------------------------------------------

    def on_connect(self, callback: Handler[ConnectEventArguments]) -> None:
        """Let the user drag wires between ports, and add a handler called when they did."""
        self._connect_handlers.append(callback)
        self._props["connects"] = True
        self.update()

    def on_wire_click(self, callback: Handler[WireEventArguments]) -> None:
        """Let the user click wires, and add a handler called when they did."""
        self._wire_handlers.append(callback)
        self._props["clicks-wires"] = True
        self.update()

    def start_connect(self, port_id: str) -> None:
        """Start a wire from this port without a drag: it follows the pointer until the user clicks a
        port or a node, or gives up with Escape or a click on the background. For a menu's "Connect to..."."""
        self.run_method("startLink", port_id, True, self._allowed(port_id))

    def cancel_connect(self) -> None:
        """Give up the wire the user is making."""
        self.run_method("endLink")

    def _allowed(self, port_id: str) -> list[str] | None:
        if self._can_connect is None:
            return None
        ports = [e.port_id for e in self.viewport.descendants() if isinstance(e, Port)]
        return [p for p in ports if p != port_id and self._can_connect(port_id, p)]

    def _handle_connect_start(self, e: GenericEventArguments) -> None:
        allowed = self._allowed(e.args)
        if allowed is not None:
            self.run_method("allow", e.args, allowed)

    def _handle_connect(self, e: GenericEventArguments) -> None:
        source, target = e.args["from"], e.args["to"]
        if target is not None and self._can_connect is not None and not self._can_connect(source, target):
            return  # dropped before the browser was told
        args = ConnectEventArguments(
            sender=self, client=self.client, from_port=source, to_port=target, x=e.args["x"], y=e.args["y"]
        )
        for handler in self._connect_handlers:
            handle_event(handler, args)

    def _handle_wire_click(self, e: GenericEventArguments) -> None:
        wire = self._wires.get((e.args["from"], e.args["to"]))
        if wire is None:
            return  # removed meanwhile
        args = WireEventArguments(sender=self, client=self.client, wire=wire, x=e.args["x"], y=e.args["y"])
        for handler in self._wire_handlers:
            handle_event(handler, args)

    def _to_dict(self) -> dict[str, Any]:
        # The wires are put in the form the browser gets here, once for all the changes of an update.
        def data(wire: Wire) -> dict[str, Any]:
            colors = {end: css_color(c) if (c := getattr(wire, end)) else None for end in ("from_color", "to_color")}
            return asdict(wire) | colors

        sent = super()._to_dict()
        return sent | {"props": {**sent.get("props", {}), "wires": [data(w) for w in self._wires.values()]}}


class Port(ui.element, default_classes="tgzr-port"):
    """A dot in the content of a :class:`SchematicView` where wires start and end.

    :param port_id: its id, given to :meth:`SchematicView.add_wire`; unique in the view
    :param color: a color of the theme (``"primary"``) or any CSS color
    :param size: its size, in CSS (default: ``"0.6em"``)
    :param open: show it as an open port, a full square: for example when what is connected to it is
        unfolded (default: ``False``, a light disc)
    :param on_click: called when it is clicked; the click does not reach what the port is in
    """

    def __init__(
        self,
        port_id: str,
        *,
        color: str = "primary",
        size: str = "0.6em",
        open: bool = False,  # noqa: A002
        on_click: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__("div")
        self.port_id = port_id
        self._open = False
        with self:
            self._dot = ui.element("div").classes("tgzr-port-dot")
        self._dot._props["data-port-id"] = port_id
        self._style["--port-size"] = size
        self.color = color
        self.open = open
        if on_click:
            self.classes("tgzr-port-clickable")
            self.on("click", on_click, js_handler="(e) => { e.stopPropagation(); emit(); }")

    @property
    def color(self) -> str:
        return self._color

    @color.setter
    def color(self, value: str) -> None:
        css = css_color(value)
        self._color = value
        self._style["--port-color"] = css
        self._dot._props["data-port-color"] = css
        self.update()

    @property
    def open(self) -> bool:
        """Whether the port is shown open."""
        return self._open

    @open.setter
    def open(self, value: bool) -> None:
        self._open = value
        self.classes(add="tgzr-port-open") if value else self.classes(remove="tgzr-port-open")

    def toggle_open(self) -> bool:
        """Open or close the port; returns whether it is now open."""
        self.open = not self._open
        return self._open


class NoPanElem(ui.element):
    """A part of a :class:`SchematicView`'s content where a drag does not pan, and the wheel
    scrolls instead of zooming: a list, a text to select, a slider of your own. Fields do not need it."""

    def __init__(self) -> None:
        super().__init__("div")
        self._props["data-no-pan"] = True
