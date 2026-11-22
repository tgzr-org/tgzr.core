## What it is for

A backend service describes a UI **without NiceGUI**, sends it as JSON, and a NiceGUI frontend
renders it. No code crosses the wire: events carry **actions**, a fixed set of primitives the
renderer knows how to perform.

## Backend

```python
from tgzr.libs.nice.tools.remote_ui import RemoteUI

ui = RemoteUI()
with ui.card():
    ui.input("Name").mark("name")
    ui.button("Save", on_click=ui.actions.post("/api/save", values=["name"], target="result"))
    ui.column().mark("result")
doc = ui.dump()  # {"remote_ui": 1, "elements": [...]}, JSON-able; return it from your endpoint
```

`RemoteUI` has one typed method per allowed element, with NiceGUI's parameters (JSON-able ones only),
so your editor completes them. Elements support `.classes()`, `.style()`, `.props()`, `.mark()`,
`.tooltip()`; containers support `with`. Anything else, code (a lambda) included, raises `RemoteUIError`.

## Frontend

```python
from tgzr.libs.nice.tools.remote_ui import RemoteRenderer

renderer = RemoteRenderer(base_url="https://backend", headers=lambda: {"Authorization": f"Bearer {token()}"})
renderer.render(doc)  # or: await renderer.render_url("/api/form")
```

Options: `base_url`, `client` (an `httpx.AsyncClient`), `headers` (a dict or a possibly async function),
`allowed_origins`, `catalog`, `actions` (custom action handlers), `on_error`.

## Actions (`ui.actions` or `from tgzr.libs.nice.tools.remote_ui import actions`)

| action | does |
|---|---|
| `navigate(url, new_tab=False)` | go to a page |
| `get(url, params=, values=, target=)` | HTTP GET, `values` added to the query |
| `post(url, json=, values=, target=)` | HTTP POST, `values` merged into the JSON body |
| `notify(message, type=)` | notification |
| `set_value(marker, value)` | set an input's value |
| `open(marker)` / `close(marker)` | dialog or expansion |
| `reload()` | fetch and render again the `render_url` document |
| `custom(name, **args)` | the frontend's handler registered as `name` |

`values` are markers (`["name"]`) or `{field: marker}`. Pass one action or a list (run in order,
stopping at the first error).

**Responses** to `get`/`post`:
- a document is rendered into the container marked `target`, replacing its children. With no `target`,
  an unknown one or one that is not a container, it is an **error**: nothing is replaced;
- `{"actions": [...]}` runs those actions;
- anything else is ignored.

Errors show a negative notification and call `on_error`.

## Security

The renderer validates every document whole before building anything, and checks the following:
- **elements:** only catalog elements and parameters; `sanitize` can never be set;
- **props:** no `:x` props (NiceGUI evaluates them as JavaScript), and no `on*`, `@`, `v-` or `#` props;
- **style values:** no `url(` or `expression(`;
- **URLs:** only relative or http(s), with no `javascript:` (and `data:image/` only for images);
- **requests:** only to the origin of `base_url` / `client.base_url` and to `allowed_origins`.

## More elements

```python
from tgzr.libs.nice.tools.remote_ui import RemoteUI, RemoteElement, element


class MyUI(RemoteUI):
    @element("nicegui.ui.knob", value=True)
    def knob(self, value: float = 0.0, *, min: float = 0.0, max: float = 1.0) -> RemoteElement: ...


RemoteRenderer(catalog=MyUI.catalog())
```

The method signature is the contract: its parameters are the allowed kwargs, and the `on_*`
ones take actions. Pass `container=True` for elements with children, and `url_params=(...)` for
URL parameters.
