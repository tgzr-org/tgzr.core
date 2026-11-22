"""remote_ui: a backend builds a UI without NiceGUI; a NiceGUI frontend renders it.

Backend (no NiceGUI needed)::

    from tgzr.libs.nice.tools.remote_ui import RemoteUI

    ui = RemoteUI()
    with ui.card():
        ui.input("Name").mark("name")
        ui.button("Save", on_click=ui.actions.post("/api/save", values=["name"], target="result"))
        ui.column().mark("result")
    doc = ui.dump()  # JSON-able dict

Frontend (NiceGUI)::

    from tgzr.libs.nice.tools.remote_ui import RemoteRenderer

    RemoteRenderer(base_url="https://backend").render(doc)
"""

from typing import TYPE_CHECKING, Any

from . import actions
from .actions import Action
from .builder import RemoteContainer, RemoteElement, RemoteUI
from .errors import RemoteUIError
from .schema import FORMAT_VERSION, validate
from .spec import ElementSpec, element

if TYPE_CHECKING:
    from .render import RemoteRenderer

__all__ = [
    "FORMAT_VERSION",
    "Action",
    "ElementSpec",
    "RemoteContainer",
    "RemoteElement",
    "RemoteRenderer",
    "RemoteUI",
    "RemoteUIError",
    "actions",
    "element",
    "validate",
]


def __getattr__(name: str) -> Any:
    if name == "RemoteRenderer":  # imports nicegui and httpx: only on the frontend
        from .render import RemoteRenderer

        return RemoteRenderer
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
