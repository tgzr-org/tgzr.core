"""Processes (V3-D61): the runs the agent started for this org, their output, Stop.

The page is split in two: the runs on the left (newest first, "<what> in <entity path>"), the
selected one on the right: its title with its entity as a dropdown (type icon and path, the
``processes.entity`` actions inside), its facts, **Stop**, the ``processes.process`` actions, then its output, followed
while it runs. Each run's icon tells whether it runs, finished, failed (an exit code other
than 0) or was stopped; its tooltip gives the start, the duration and the editable packages.

The agent keeps every run (``<home>/agent/runs/<id>``: its record and ``output.log``); an org
client lists its own org's (``AgentClient.runs``), reads a run's output from a byte offset
(``AgentClient.output``) and ends a run with its process group (``AgentClient.terminate``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from nicegui import ui
from pydantic import BaseModel
from tgzr.edge.nice_client.actions import ActionBar, ActionMenu
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.runtime import io
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRef

from .runs import Run, RunResult, describe, duration_text, state_of

__all__ = [
    "Prefs",
    "app",
    "current_prefs",
    "describe",
    "entity_context",
    "prefs",
    "process_context",
    "state_of",
    "status_icon",
]

log = logging.getLogger("tgzr.edge.nice_apps.processes")

app = NiceApp(
    "processes",
    title="Processes",
    description="The apps and scripts started for this organization: their output, and Stop.",
    icon="memory",
    client_api=">=3.2,<4",  # 3.2: action contexts
    layout=ShellLayout(left_drawer=Panel(open=False)),  # the list needs the width; its toggle stays
)


class Prefs(BaseModel):
    """The user's preferences for this app (the Preferences page), kept in this org for them."""

    wrap_lines: bool = False  # a run's long output lines wrapped


prefs = app.document("prefs", Prefs)


def current_prefs() -> Prefs:
    try:
        return prefs.load()
    except DocumentInvalid as e:  # damaged, or saved by another version: the defaults
        log.warning("processes: using the default preferences: %s", e)
        return Prefs()


# Where other packages' actions show (V3-D58): part of this app's API.
process_context = app.action_context(
    "process",
    kind="toolbar",
    item=Run,
    title="Process",
    description="The selected run, above its output (item: tgzr.edge.nice_apps.processes.runs.Run)",
)

entity_context = app.action_context(
    "entity",
    kind="menu",
    item=EntityRef,
    title="Run's entity",
    description="The entity the selected run was started in (a dropdown in its title)",
)

# The page fills the window below the header and never scrolls: the list and the output scroll
# inside it. As the entity browser's page: while the page is shown (``:has(.proc-page)``) the
# shell's containers pass their height down (the q-page's min-height already leaves out the
# header; ``height: 1px`` makes it definite) and lose their bottom padding. Scoped with :has,
# nothing sticks to the shell when another app's page is shown in the same window.
CSS = """
.q-page:has(.proc-page) { display: flex; flex-direction: column; height: 1px; }
.q-page:has(.proc-page) > .nicegui-content,
.nicegui-column:has(> .nicegui-sub-pages > .proc-page) {
  flex: 1 1 0; min-height: 0; flex-wrap: nowrap; padding-bottom: 0;
}
.nicegui-sub-pages:has(> .proc-page) { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
.proc-page .q-splitter__panel { overflow: hidden; }
.proc-wrap pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.proc-output-box { flex: 1 0 0; min-height: 20rem; }
"""

REFRESH = 2.0  # seconds between two looks at the runs
MAX_OUTPUT = 200_000  # characters of output kept on the page

_ICONS = {  # status -> (icon, color)
    "running": ("play_circle", "positive"),
    "ended": ("check_circle", "grey"),
    "failed": ("error", "negative"),
    "killed": ("cancel", "warning"),
}


def status_icon(run: Run) -> tuple[str, str]:
    """The icon telling whether ``run`` runs, finished, failed or was stopped, and its color;
    the info color when it runs editable packages (this computer's code, not the org's)."""
    icon, color = _ICONS[run.status]
    return icon, "info" if run.editable else color


@dataclass
class Follow:
    """The output shown for one run: the text read so far and the next offset."""

    run_id: str
    text: str = ""
    offset: int = 0
    lines: Any = field(default=None, repr=False)


def _agent() -> Any:
    agent = app.context.agent
    if agent is None:
        raise RuntimeError("this client was not started by the TGZR agent: no processes to show")
    return agent.client


def entity_of(entity_id: str) -> EntityRef | None:
    """The entity with its path (``PX / SH010``), or None when it is gone or not readable."""
    session = app.context.runtime.session
    if not entity_id or session is None:
        return None
    try:
        return EntityRef.from_path(session.query(entities.path, {"id": entity_id}))
    except Exception:  # noqa: BLE001 - shown as its id
        return None


def type_icons() -> dict[str, str]:
    """Entity type -> its icon (``entities.types``: one query for every type); empty when the
    org does not answer (the button uses a generic icon)."""
    session = app.context.runtime.session
    if session is None:
        return {}
    try:
        return {t.name: t.icon for t in session.query(entities.entity_types, {}) if t.icon}
    except Exception:  # noqa: BLE001 - the icons are a nicety
        return {}


def _entity_button(entity_id: str, ref: EntityRef | None, icons: dict[str, str]) -> None:
    """The run's entity: its type icon and path, its actions (``processes.entity``) in the
    dropdown (the menu says "No actions" when none applies). Not readable: the same button in
    the warning color, its menu saying the entity cannot be found."""
    if ref is None:
        name = entity_id or "no entity"
        with (
            ui.button(name, icon="help_outline", color="warning")
            .props("flat dense no-caps icon-right=arrow_drop_down")
            .classes("text-lg")
            .mark("proc-entity")
        ):
            with ui.menu():
                ui.menu_item(f"{name} cannot be found: it was removed, or you may not read it").props("disable").mark(
                    "proc-entity-gone"
                )
        return
    with (
        ui.button(ref.label, icon=icons.get(ref.type) or "label")
        .props("flat dense no-caps icon-right=arrow_drop_down")
        .classes("text-lg")
        .tooltip(f"code {ref.code} · type {ref.type} · id {ref.id}")
        .mark("proc-entity")
    ):
        ActionMenu(entity_context, item=ref)


def _tooltip(run: Run) -> str:
    lines = [f"Started {run.started_text}"]
    seconds = run.duration()
    if seconds is not None:
        lines.append(f"{'Running for' if run.alive else 'Ran for'} {duration_text(seconds)}")
    if run.editable:
        lines.append(f"Editable packages: {', '.join(run.editable)} (this computer only)")
    return "\n".join(lines)


@app.page("/", title="Processes")
async def page() -> None:
    selected: dict[str, Any] = {"id": None}
    # This page's view options: the current entity's runs only; the result open (long output
    # lines wrapped: a setting, the Preferences page).
    options: dict[str, bool] = {"current_only": False, "result_open": False}
    seen: dict[str, Any] = {"rows": None}
    refs: dict[str, EntityRef | None] = {}  # entity id -> the entity (None: not readable)
    icons: dict[str, dict[str, str]] = {}  # "types": entity type -> icon, read once for this page
    runs_by_id: dict[str, Run] = {}
    follow: dict[str, Follow] = {}

    async def entity(entity_id: str) -> EntityRef | None:
        if entity_id not in refs:
            refs[entity_id] = await io(entity_of, entity_id)
        return refs[entity_id]

    async def where(entity_id: str) -> str:
        """The entity's path; its id when it cannot be read."""
        ref = await entity(entity_id)
        return ref.label if ref is not None else (entity_id or "no entity")

    ui.add_css(CSS)
    with (
        ui.column().classes("proc-page w-full flex-1 min-h-0 gap-0 no-wrap"),
        ui.splitter(value=30).classes("w-full flex-1 min-h-0").mark("proc-splitter") as splitter,
    ):
        with splitter.before, ui.column().classes("w-full h-full gap-1 no-wrap"):
            with ui.row().classes("items-center w-full px-2 no-wrap"):
                ui.label("Processes").classes("text-lg font-medium")
                ui.space()

                async def current_only(e: Any) -> None:
                    options["current_only"] = bool(e.value)
                    await render_list(force=True)

                ui.switch("Current only", on_change=current_only).props("dense").tooltip(
                    "Only the runs of the current entity (the context in the header)"
                ).mark("proc-current-only")
            list_box = (
                ui.list().props("dense separator").classes("w-full flex-1 min-h-0 overflow-y-auto").mark("proc-list")
            )
        with splitter.after, ui.column().classes("w-full h-full gap-2 px-3 pb-2 no-wrap"):
            # the run's title stays; below it, everything scrolls together (an open result can be
            # taller than the panel); the output fills what is left, at least ``proc-output-box``'s height
            title_box = ui.column().classes("w-full gap-1 flex-none")
            with ui.column().classes("w-full flex-1 min-h-0 gap-2 no-wrap overflow-y-auto").mark("proc-scroll"):
                info_box = ui.column().classes("w-full gap-1 flex-none").mark("proc-details")
                output_box = ui.column().classes("proc-output-box w-full gap-1 no-wrap")
    with info_box:
        ui.label("Select a process to see its details and output.").classes("opacity-70").mark("proc-select")

    async def stop(run: Run) -> None:
        with ui.dialog() as dialog, ui.card().mark("proc-confirm"):
            ui.label(f"Stop {run.title}?").classes("text-lg")
            ui.label(
                "It is asked to stop, then killed after a few seconds, with the processes it started: "
                "unsaved work may be lost."
            )
            with ui.row():
                ui.button("Stop", color="negative", on_click=lambda: dialog.submit(True)).mark("proc-confirm-stop")
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
        if not await dialog:
            return
        try:
            await io(_agent().terminate, run.id)
        except Exception as e:  # noqa: BLE001 - told to the user
            ui.notify(f"Not stopped: {e}", type="negative")
            return
        ui.notify(f"{run.title} stopped", type="positive")
        await refresh(force=True)

    async def show_info(run: Run) -> None:
        """The selected run's facts, Stop and its actions (rebuilt when its state changes)."""
        ref = await entity(run.entity_id)
        if "types" not in icons:
            icons["types"] = await io(type_icons)
        title_box.clear()
        info_box.clear()
        with title_box:
            with ui.row().classes("items-center gap-2 w-full no-wrap"):
                icon, color = status_icon(run)
                ui.icon(icon, color=color, size="md")
                ui.label(f"{run.title} in").classes("text-lg font-medium").mark("proc-title")
                _entity_button(run.entity_id, ref, icons["types"])
                ui.space()
                if run.alive:
                    ui.button("Stop", icon="stop_circle", on_click=lambda _e=None, r=run: stop(r)).props(
                        "flat dense color=negative"
                    ).tooltip("Asks it to stop; kills it, and what it started, after a few seconds").mark(
                        f"proc-stop-{run.id}"
                    )
        with info_box:
            seconds = run.duration()
            result = await io(run.result_value) if run.entry else None
            facts = [
                ("State", run.state),
                ("Started", run.started_text),
                ("Duration", duration_text(seconds) if seconds is not None else "unknown"),
                ("Command", " ".join(run.argv) or "-"),
                *([("Entry", run.entry)] if run.entry else []),
                *([("Result", "none written")] if run.entry else []),
                *([("Editable", f"{', '.join(run.editable)} (this computer only)")] if run.editable else []),
                ("Process", f"{run.pid or '-'} (run {run.id})"),
            ]
            with ui.grid(columns="auto 1fr").classes("gap-x-4 gap-y-0 text-sm w-full"):
                for name, value in facts:
                    ui.label(name).classes("opacity-70")
                    if name == "Result" and result is not None:
                        show_result(result)
                        continue
                    value_label = ui.label(value).classes("break-all").mark(f"proc-fact-{name.lower()}")
                    if name == "Editable":  # this computer's code: the info color, as its icon
                        value_label.classes("text-info")
            ActionBar(process_context, item=run).mark("proc-actions")

    def show_result(result: RunResult) -> None:
        """Collapsed to one line (what it holds); open: a read-only JSON editor, or the text.
        Open or closed stays from run to run."""

        def toggled(e: Any) -> None:
            options["result_open"] = bool(e.value)

        with (
            ui.expansion(result.summary(), value=options["result_open"], on_value_change=toggled)
            .classes("w-full min-w-0")
            .props("dense header-class=q-px-none")
            .mark("proc-fact-result")
        ):
            if result.kind == "json":
                ui.json_editor(
                    {
                        "content": {"json": result.value},
                        "readOnly": True,
                        "mode": "tree",
                        "mainMenuBar": False,
                        "navigationBar": False,
                    }
                ).classes("w-full").style("max-height: 24rem; overflow: auto").mark(
                    "proc-result-json"
                )  # the editor draws its whole tree: the element itself scrolls
            else:
                ui.label(result.text).classes("font-mono break-all whitespace-pre-wrap").style(
                    "max-height: 24rem; overflow: auto"
                ).mark("proc-result-text")

    def show_output(run: Run) -> None:
        output_box.clear()
        follow.clear()
        f = Follow(run.id)
        follow["current"] = f
        with output_box:
            ui.label("Output").classes("font-medium flex-none")
            f.lines = ui.code("", language="text").classes("w-full flex-1 min-h-0 overflow-auto").mark("proc-output")
            if current_prefs().wrap_lines:
                f.lines.classes(add="proc-wrap")

    async def select(run: Run) -> None:
        selected["id"] = run.id
        await show_info(run)
        show_output(run)
        await render_list(force=True)
        await read_output()

    async def read_output() -> None:
        f = follow.get("current")
        if f is None:
            return
        try:
            chunk = await io(_agent().output, f.run_id, f.offset)
        except Exception as e:  # noqa: BLE001 - the run may be gone (cleaned up)
            log.debug("output of %s: %s", f.run_id, e)
            return
        if chunk is None or not chunk.get("text"):
            return
        f.text = (f.text + chunk["text"])[-MAX_OUTPUT:]
        f.offset = int(chunk["next"])
        if f.lines is not None:
            f.lines.set_content(f.text)

    async def render_list(force: bool = False) -> None:
        current = app.context.entity
        runs = [
            r
            for r in runs_by_id.values()
            if not options["current_only"] or (current is not None and r.entity_id == current.id)
        ]
        # The key follows the context too: with "Current only", picking another entity changes the list.
        key = [(r.id, r.status, r.exit_code) for r in runs] + [selected["id"], current.id if current else None]
        if key == seen["rows"] and not force:
            return
        seen["rows"] = key
        places = {r.id: await where(r.entity_id) for r in runs}
        list_box.clear()
        with list_box:
            if not runs and options["current_only"]:
                text = f"Nothing was started for {current.label} yet." if current else "No current entity."
                ui.label(text).classes("opacity-70 p-2").mark("proc-none")
            elif not runs:
                ui.label("Nothing was started for this organization yet.").classes("opacity-70 p-2").mark("proc-none")
            for run in runs:
                active = " active" if run.id == selected["id"] else ""
                # The first parameter gets the click event: the run is the second one.
                with (
                    ui.item(on_click=lambda _e=None, r=run: select(r))
                    .props("clickable" + active)
                    .mark(f"proc-{run.id}")
                ):
                    with ui.item_section().props("avatar"):
                        icon, color = status_icon(run)
                        with ui.icon(icon, color=color).mark(f"proc-icon-{run.id}"):
                            ui.tooltip(_tooltip(run)).classes("whitespace-pre-line")
                    with ui.item_section():
                        ui.item_label(f"{run.title} in {places[run.id]}").mark(f"proc-what-{run.id}")
                        ui.item_label(run.state).props("caption").mark(f"proc-state-{run.id}")

    async def refresh(force: bool = False) -> None:
        try:
            rows = await io(lambda: _agent().runs(app.context.org_url))
        except Exception as e:  # noqa: BLE001 - told in the page
            list_box.clear()
            with list_box:
                ui.label(f"The runs could not be read: {e}").classes("text-negative p-2").mark("proc-error")
            return
        if rows is None:  # the client is stopping
            return
        before = runs_by_id.get(selected["id"] or "")
        runs_by_id.clear()
        runs_by_id.update((r.id, r) for r in (Run.from_json(row) for row in rows))
        await render_list(force=force)
        current = runs_by_id.get(selected["id"] or "")
        if current is not None and (force or before is None or before.status != current.status):
            await show_info(current)

    async def tick() -> None:
        await refresh()
        await read_output()

    await refresh(force=True)
    ui.timer(REFRESH, tick)
