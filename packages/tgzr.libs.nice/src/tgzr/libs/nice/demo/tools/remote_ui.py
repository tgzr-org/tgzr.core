"""Demo of tgzr.libs.nice.tools.remote_ui: a fake backend on this app, rendered by RemoteRenderer."""

from __future__ import annotations

import inspect
import json
from typing import Any

import httpx
from nicegui import app, ui
from tgzr.libs.nice.tools.remote_ui import RemoteRenderer, RemoteUI, actions

FORM_URL = "/_remote_ui_demo/form"
SAVE_URL = "/_remote_ui_demo/save"


# -- the backend: only RemoteUI, no NiceGUI ----------------------------------------------------


def backend_form() -> dict[str, Any]:
    ui = RemoteUI()
    with ui.card().classes("w-full"):
        ui.label("New shot").classes("text-h6")
        ui.input("Name", placeholder="sq010_sh0010").mark("name")
        ui.select(["layout", "animation", "lighting"], label="Task", value="animation").mark("task")
        ui.switch("Urgent").mark("urgent")
        with ui.row():
            ui.button(
                "Save",
                icon="save",
                on_click=ui.actions.post(SAVE_URL, values=["name", "task", "urgent"], target="result"),
            )
            ui.button("Help", on_click=ui.actions.open("help")).props("flat")
            ui.button("Reload", on_click=ui.actions.reload()).props("flat")
        ui.column().classes("w-full").mark("result")
    with ui.dialog().mark("help"), ui.card():
        ui.markdown(
            "Save posts the form; the backend answers with a **document** for `result`, "
            "or with **actions** (a notification) when the name is empty."
        )
        ui.button("Close", on_click=ui.actions.close("help"))
    return ui.dump()


def backend_save(data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("name") or "").strip()
    if not name:
        return {"actions": [actions.notify("Give the shot a name", type="warning")]}
    ui = RemoteUI()
    # the tint is on a plain column: Quasar's own .q-card background would win over Tailwind classes
    with (
        ui.card().classes("w-full q-pa-none"),
        ui.column().classes("w-full q-pa-md rounded-borders bg-green-100 dark:bg-green-900"),
    ):
        with ui.row().classes("items-center"):
            ui.icon("check_circle", color="positive")
            ui.label(f"Saved {name}").classes("text-bold")
            ui.badge(str(data.get("task")), color="red" if data.get("urgent") else "primary")
        ui.label("Steps (drag to reorder):").classes("text-caption")
        with ui.sortable(vertical=False, wrap=True, on_change=ui.actions.notify("Steps reordered")):
            for step in ("blocking", "spline", "polish"):
                ui.chip(step)
        ui.button(
            "Clear the name", on_click=[ui.actions.set_value("name", ""), ui.actions.notify("Name cleared")]
        ).props("flat dense")
    return ui.dump()


def _ensure_backend() -> None:
    if any(getattr(route, "path", None) == FORM_URL for route in app.routes):
        return

    async def form() -> dict[str, Any]:
        return backend_form()

    async def save(data: dict[str, Any]) -> dict[str, Any]:
        return backend_save(data)

    app.add_api_route(FORM_URL, form, methods=["GET"])
    app.add_api_route(SAVE_URL, save, methods=["POST"])


# -- the frontend ------------------------------------------------------------------------------


async def demo() -> None:
    _ensure_backend()
    # In-process requests to this very app; a real frontend would use base_url="https://backend…".
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo-backend")
    renderer = RemoteRenderer(client=client)

    with ui.row().classes("w-full items-start no-wrap"):
        with ui.column().classes("col"):
            ui.label("Rendered by RemoteRenderer (frontend)").classes("text-subtitle1")
            rendered = ui.column().classes("w-full")
        with ui.column().classes("col"):
            ui.label("Built by RemoteUI (backend)").classes("text-subtitle1")
            with ui.expansion("Backend code", icon="code").classes("w-full"):
                source = inspect.getsource(backend_form) + "\n\n" + inspect.getsource(backend_save)
                ui.code(source, language="python").classes("w-full")
            with ui.expansion("Document (JSON)", icon="data_object").classes("w-full"):
                ui.code(json.dumps(backend_form(), indent=2), language="json").classes("w-full")

    await renderer.render_url(FORM_URL, rendered)
