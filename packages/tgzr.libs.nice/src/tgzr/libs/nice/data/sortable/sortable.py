from __future__ import annotations

from typing import Any, Literal, Self

from nicegui import ui
from nicegui.events import GenericEventArguments, Handler, SortableEventArguments, handle_event

AlignItems = Literal["start", "center", "end", "stretch", "baseline"]
ALIGN_ITEMS: tuple[str, ...] = ("start", "center", "end", "stretch", "baseline")


class Sortable(ui.element, component="tgzr_sortable.js", esm={"tgzr.libs.nice-sortablejs": "sortablejs"}):
    """A flex container whose children can be reordered by drag and drop.

    Use it as a context manager, like ``ui.column`` or ``ui.row``. Each direct child can be dragged
    to another position, or into another ``Sortable`` that has the same ``group``.
    Uses a vendored copy of `SortableJS <https://sortablejs.github.io/Sortable/>`_.

    When a drag ends, the item is first moved on the server side too, then the ``on_change``
    handlers run. ``e.sender`` is the container that is notified. On a move between two containers,
    both are notified: first the source, then the target.

    :param vertical: lay the children out in a column (``True``, default) or in a row (``False``)
    :param on_change: called after a child was moved, with a ``SortableEventArguments``
        (``sender``, ``item``, ``source``, ``target``, ``old_index``, ``new_index``)
    :param group: name shared by the containers that items can be dragged between (default: ``None``,
        only within this container)
    :param wrap: let the children wrap onto several lines (default: ``False``)
    :param align_items: cross-axis alignment of the children: "start", "center", "end", "stretch"
        or "baseline" (default: ``None``, "start" for a column and "center" for a row)
    :param animation: animation duration in seconds (default: 0.15)
    :param touch_delay: on a touch screen, seconds to hold an item before it can be dragged, so that
        a swipe over the items still scrolls (default: ``None``, dragged at once)
    """

    def __init__(
        self,
        *,
        vertical: bool = True,
        on_change: Handler[SortableEventArguments] | None = None,
        group: str | None = None,
        wrap: bool = False,
        align_items: AlignItems | None = None,
        animation: float = 0.15,
        touch_delay: float | None = None,
    ) -> None:
        super().__init__()
        self._change_handlers: list[Handler[SortableEventArguments]] = []
        self._vertical = vertical
        self._wrap = wrap
        self._align_items: str | None = None
        self._props["options"] = {
            "animation": int(animation * 1000),
            "ghostClass": "opacity-50",
            "group": group,
            "disabled": False,
        }
        if touch_delay is not None:
            self._props["options"] |= {
                "delay": int(touch_delay * 1000),
                "delayOnTouchOnly": True,
                "touchStartThreshold": 5,  # pixels: a finger is never perfectly still
            }
        self._style["display"] = "flex"
        self._style["gap"] = "var(--nicegui-default-gap)"
        self.align_items = align_items  # also applies vertical and wrap
        if on_change:
            self.on_change(on_change)
        self.on("sortend", self._handle_sortend)

    # -- layout ------------------------------------------------------------------------------

    @property
    def vertical(self) -> bool:
        """Whether the children are laid out in a column (``True``) or in a row (``False``)."""
        return self._vertical

    @vertical.setter
    def vertical(self, value: bool) -> None:
        self._vertical = value
        self._apply_layout()

    @property
    def wrap(self) -> bool:
        """Whether the children wrap onto several lines."""
        return self._wrap

    @wrap.setter
    def wrap(self, value: bool) -> None:
        self._wrap = value
        self._apply_layout()

    @property
    def align_items(self) -> str | None:
        """Cross-axis alignment of the children (``None``: "start" for a column, "center" for a row)."""
        return self._align_items

    @align_items.setter
    def align_items(self, value: AlignItems | None) -> None:
        if value is not None and value not in ALIGN_ITEMS:
            raise ValueError(f"align_items must be one of {ALIGN_ITEMS} or None, not {value!r}")
        self._align_items = value
        self._apply_layout()

    def _apply_layout(self) -> None:
        align = self._align_items or ("start" if self._vertical else "center")
        self._style["flex-direction"] = "column" if self._vertical else "row"
        self._style["flex-wrap"] = "wrap" if self._wrap else "nowrap"
        self._style["align-items"] = align if align in ("stretch", "baseline", "center") else f"flex-{align}"
        self.update()

    # -- sorting options ---------------------------------------------------------------------

    @property
    def options(self) -> dict[str, Any]:
        """The SortableJS options sent to the browser."""
        return self._props["options"]

    def _set_option(self, key: str, value: Any) -> None:
        self._props["options"] = {**self._props["options"], key: value}
        self.update()

    @property
    def group(self) -> str | None:
        """Name shared by the containers that items can be dragged between."""
        return self._props["options"]["group"]

    @group.setter
    def group(self, value: str | None) -> None:
        self._set_option("group", value)

    @property
    def animation(self) -> float:
        """Animation duration in seconds."""
        return self._props["options"]["animation"] / 1000

    @animation.setter
    def animation(self, value: float) -> None:
        self._set_option("animation", int(value * 1000))

    def enable(self) -> None:
        """Allow dragging the children."""
        self._set_option("disabled", False)

    def disable(self) -> None:
        """Stop the children from being dragged."""
        self._set_option("disabled", True)

    # -- events ------------------------------------------------------------------------------

    def on_change(self, callback: Handler[SortableEventArguments]) -> Self:
        """Add a handler called after a child was moved into, out of or within this container."""
        self._change_handlers.append(callback)
        return self

    def _handle_sortend(self, e: GenericEventArguments) -> None:
        """The browser moved a child; it sends this from the source container only."""
        elements = self.client.elements
        item = elements.get(e.args["item_id"])
        source = elements.get(e.args["from_id"])
        target = elements.get(e.args["to_id"])
        if item is None or source is None or target is None:
            return  # deleted meanwhile; the next update re-renders the server state
        old_index, new_index = int(e.args["old_index"]), int(e.args["new_index"])
        if item.parent_slot is not None and item.parent_slot.parent is source:
            item.move(target_container=target, target_index=new_index)
        containers = [source] if target is source else [source, target]
        for container in containers:
            if isinstance(container, Sortable):
                container._notify(item=item, source=source, target=target, old_index=old_index, new_index=new_index)

    def _notify(
        self, *, item: ui.element, source: ui.element, target: ui.element, old_index: int, new_index: int
    ) -> None:
        for handler in self._change_handlers:
            handle_event(
                handler,
                SortableEventArguments(
                    sender=self,
                    client=self.client,
                    item=item,
                    source=source,
                    target=target,
                    old_index=old_index,
                    new_index=new_index,
                ),
            )
