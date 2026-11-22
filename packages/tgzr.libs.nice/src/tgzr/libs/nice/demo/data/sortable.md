## Usage

```python
from nicegui import ui
from tgzr.libs.nice.data.sortable import Sortable


def changed(e):
    print([child.text for child in e.sender])  # already in the new order


with Sortable(on_change=changed):
    for text in ("a", "b", "c"):
        ui.label(text)
```

`Sortable` is a flex container. Use it like `ui.column` (`vertical=True`, the default)
or `ui.row` (`vertical=False`). Each **direct child** can be dragged to a new position.

## Parameters

| parameter | default | |
|---|---|---|
| `vertical` | `True` | column (`True`) or row (`False`) |
| `on_change` | `None` | handler called after a child moved (see below) |
| `group` | `None` | containers with the same group name can exchange children |
| `wrap` | `False` | let the children wrap onto several lines |
| `align_items` | `None` | `"start"`, `"center"`, `"end"`, `"stretch"`, `"baseline"`; `None` means start for a column, center for a row |
| `animation` | `0.15` | animation duration in seconds |

`vertical`, `wrap`, `align_items`, `group` and `animation` are also properties: setting
them updates the page. `enable()` / `disable()` turn dragging on and off.
`on_change(handler)` adds more handlers.

## The `on_change` event

The handler receives a NiceGUI `SortableEventArguments`:

- `sender`: the `Sortable` being notified;
- `item`: the element that moved;
- `source` / `target`: the containers it left and entered (the same one for a move within a container);
- `old_index` / `new_index`: its index in `source` before and in `target` after the move.

When a handler runs, the server side already matches what the user sees: `item` is a child of
`target` at `new_index`, so `list(e.sender)` gives the new order. A move between two containers
notifies both: first the source, then the target (`sender` tells which).

## Caveats

- Only direct children are sortable. Wrap richer content in one child (a card, a row…).
- Don't set a custom html `id` on the container or its children: the moves are matched by NiceGUI's ids.
- Containers sharing a `group` should all be `Sortable`s: a plain element accepts the drop but has no
  `on_change` to call.
- The ghost (drop placeholder) uses the Tailwind class `opacity-50`.
- SortableJS 1.15.7 (MIT) is vendored in `src/tgzr/libs/nice/data/sortable/sortablejs/`. To upgrade it, copy
  `modular/sortable.esm.js` from the `sortablejs` npm package to `sortablejs/index.js`.
  The Vue component is `tgzr_sortable.js`, not `sortable.js`, so that it does not clash with NiceGUI's
  own `sortable` component on the same page.
