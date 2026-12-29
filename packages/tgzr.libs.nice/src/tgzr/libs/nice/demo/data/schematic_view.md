## Usage

```python
from nicegui import ui
from tgzr.libs.nice.data.schematic_view import Port, SchematicView

with ui.element("div").classes("w-full").style("height: 20rem"):  # the view fills its parent
    view = SchematicView(fit=True)
with view.viewport, ui.row().classes("gap-16"):
    for name in ("model", "rig"):
        with ui.card():
            Port(f"{name}.in")
            ui.label(name)
            Port(f"{name}.out", color="positive")
view.add_wire("model.out", "rig.in")
```

Build the content in `view.viewport`, with any NiceGUI element and layout. The view does not place
your nodes: use rows and columns, or `position: absolute`. Put a `Port` in each thing to connect, and
join ports by their ids. A wire can be added before its ports exist, and is not drawn while one of them is hidden.

The user drags to pan (mouse, middle button, pen or finger) and turns the wheel or pinches to zoom
around the pointer. This happens in the browser, without the server. A press on a button of your nodes is still a
click until it moves by a few pixels.

## `SchematicView`

| parameter | default | |
|---|---|---|
| `fit` | `False` | start with the whole content in view |
| `min_zoom`, `max_zoom` | `10`, `400` | in percent |
| `zoom_speed` | `1.2` | what one step of the wheel, or `zoom_in()`, multiplies the zoom by |
| `on_zoom` | `None` | handler called once a zoom settles; `e.value` is the percent |

- **Zoom and pan**: `zoom_in()`, `zoom_out()`, `zoom_reset()`, `set_zoom(percent)`, `zoom_to_fit(padding=, max_zoom=)`,
  `pan(x, y)`; `zoom` is the last known percent.
- **Wires**: `add_wire(from_port, to_port, style=, from_color=, to_color=)`, `remove_wire(from_port, to_port)`,
  `remove_wires(port_id)`, `clear_wires()`, `has_wire(port_id)`, `wires`. Joining the same ports again changes their wire.
- **Corners**: `with view.hud("top-right"):` holds what stays above the content (`top-left`, `top-right`,
  `bottom-left`, `bottom-right`).

| wire style | |
|---|---|
| `hbezier` (default), `vbezier` | leaves and arrives horizontally, or vertically |
| `hvbezier`, `vhbezier` | leaves horizontally and arrives vertically, or the opposite |
| `straight`, `curved` | a line, an arc |

## `Port`

`Port(port_id, color="primary", size="0.6em", open=False, on_click=None)`. `open` (a property too, with
`toggle_open()`) shows it as a full square, for example while what it connects to is unfolded. A wire takes
the color of the port at each end, unless you give it its own.

Colors are the theme's (`"primary"`, `"positive"`...) or CSS ones (`"#33aa55"`); not Tailwind or Quasar class names
such as `green-7`, which are refused.

## `NoPanElem`

In it, a drag does not pan and the wheel scrolls instead of zooming: a long list, some text to select. Fields
(inputs, sliders) and the corners do not need it.

## Caveats

- Give the view's parent a height: the view fills it, so without one it is not visible.
- Port ids are unique within a view.
- The wires follow every change of the content by themselves. `update_ports()` is there for ports moved by
  a script that changes nothing in the page.
