"""Demo data: projects, episodes, shots, assets and their tasks to test with (entity
collections, views, browsers).

=====================  ===========================================================================
``/`` Create Entities   **Create Project** (code, name, episodes, shots per episode) under the org
                        root; **Create Episodes** and **Create Shots** under the current entity
                        (picked in the header), after a confirmation naming its path; **Create
                        Assets** in the current entity's project (the missing ones only)
``/types`` Entity Types the episodic project entity types (:data:`.plan.EPISODIC_TYPES`) and
                        **Set up episodic project entity types**: defines the missing ones, adds
                        the missing parents to the defined ones (``task``: shot, asset)
=====================  ===========================================================================

Each entity is one ``entities.Entity.create`` command, sent in order (parents first); the org
checks each one's permission and refuses an entity type that does not accept its parent. A
refusal stops the run and says how many were created. Plans and codes are in :mod:`.plan`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from nicegui import ui
from tgzr.edge.nice_apps.demo_data import plan
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import (
    PATH_SEPARATOR,
    ChildrenParams,
    CreateEntity,
    EntityRef,
    EntityRow,
    EntityTypeRow,
    PathParams,
)

log = logging.getLogger("tgzr.edge.nice_apps.demo_data")

app = NiceApp(
    "demo_data",
    title="Demo Data",
    description="Create projects, episodes and shots to test with.",
    icon="dataset",
    client_api=">=3,<4",
)


@dataclass
class State:
    """Counts what may change the pages (entity types, the context); open pages follow it.
    ``positions``: the log position of this app's last command, per org URL (read your own
    writes)."""

    changes: int = 0
    positions: dict[str, int] = field(default_factory=dict[str, int])

    @property
    def position(self) -> int | None:
        return self.positions.get(app.context.org_url)

    def wrote(self, position: int) -> None:
        self.positions[app.context.org_url] = position


state = State()


@app.on_org_events("entities.EntityType")
def types_changed(_events: list[Any]) -> None:
    state.changes += 1


@app.on_context_change
def context_changed(_entity: Any) -> None:
    state.changes += 1


# -- the org (blocking: call through io) ---------------------------------------------------


def _session() -> Any:
    session = app.context.session
    if session is None:
        raise RuntimeError("not signed in")
    return session


def _types() -> list[EntityTypeRow]:
    return _session().query(entities.entity_types, {}, min_position=state.position)


def _child_codes(parent_id: str, kind: str) -> list[str]:
    params = ChildrenParams(parent_id=parent_id, type=kind, include_archived=True)
    return [r.code for r in _session().query(entities.children, params, min_position=state.position)]


def _project_of(entity_id: str) -> EntityRef | None:
    """The project above ``entity_id`` (itself when it is one), or None."""
    rows = _session().query(entities.path, PathParams(id=entity_id), min_position=state.position)
    for n, row in enumerate(rows):
        if row.type == "project":
            return EntityRef.from_path(rows[: n + 1])
    return None


def _children(parent_id: str, kind: str) -> list[EntityRow]:
    return _session().query(
        entities.children, ChildrenParams(parent_id=parent_id, type=kind), min_position=state.position
    )


def _existing_assets(project_id: str) -> plan.ExistingAssets:
    """What the project already has of the demo assets (archived entities do not count)."""
    container = next((r for r in _children(project_id, "assets") if r.code == plan.ASSETS_CODE), None)
    if container is None:
        return plan.ExistingAssets()
    types = {r.code: r.id for r in _children(container.id, "asset_type")}
    assets = frozenset((code, r.code) for code, type_id in types.items() for r in _children(type_id, "asset"))
    return plan.ExistingAssets(assets_id=container.id, types=types, assets=assets)


def _create(item: plan.Planned, parent_id: str | None) -> str:
    payload = CreateEntity(type=item.type, code=item.code, name=item.name, parent_id=parent_id)
    result = _session().command(entities.create_entity, payload)
    state.wrote(result.position)
    return result.aggregate_id


def _path_of(entity_id: str) -> str:
    """The readable path of an existing entity ("Project X / EP03")."""
    rows = _session().query(entities.path, PathParams(id=entity_id), min_position=state.position)
    return PATH_SEPARATOR.join(r.code for r in rows)


def _define(spec: entities.DefineEntityType) -> None:
    result = _session().command(entities.define_type, spec)
    state.wrote(result.position)


def _update_type(type_id: str, update: entities.UpdateEntityType) -> None:
    result = _session().command(entities.update_type, update, aggregate_id=type_id)
    state.wrote(result.position)


async def _read_types() -> list[EntityTypeRow] | str:
    """The org's entity types, or why they cannot be read."""
    try:
        return await io(_types)
    except Exception as e:  # noqa: BLE001 - told in the page (not signed in, org down, refused)
        return f"The entity types could not be read: {e}"


def _shown(body: ui.element, rows: list[EntityTypeRow] | str) -> bool:
    """Clear ``body`` for a new rendering; False (the reason shown) when the types are missing.
    No await between this and the rendering: overlapping refreshes never mix."""
    body.clear()
    if isinstance(rows, str):
        with body:
            ui.label(rows).classes("text-negative").mark("dd-error")
        return False
    return True


async def _run(items: list[plan.Planned], parent_id: str | None, progress: ui.label) -> bool:
    """Create ``items`` in order under ``parent_id``; True when all were created. A refusal
    stops the run and is told."""
    ids: list[str] = []
    paths: list[str] = []  # of the items created, for their children's
    existing: dict[str, str] = {}  # an existing parent's id -> its path, read once
    for n, item in enumerate(items):
        try:
            if isinstance(item.parent, int):
                parent = ids[item.parent]  # created earlier in this run
                above = paths[item.parent]
            else:
                parent = item.parent or parent_id  # an existing entity, or the run's parent
                if parent is not None and parent not in existing:
                    existing[parent] = await io(_path_of, parent) or ""
                above = existing[parent] if parent is not None else ""
            path = f"{above}{PATH_SEPARATOR}{item.code}" if above else item.code
            paths.append(path)
            progress.set_text(f"{n + 1}/{len(items)} - Creating {path} ({item.type})")
            ids.append(await io(_create, item, parent))
        except Exception as e:  # noqa: BLE001 - a refusal or the org down: told, the run stops
            message = f"Created {n} of {len(items)}; {item.type} {item.code} was refused: {e}"
            progress.set_text(message)
            ui.notify(message, type="negative", multi_line=True)
            return False
    return True


def _following(show: Callable[[], Any]) -> None:
    """Show again when the types or the context change."""
    seen = {"changes": state.changes}

    async def tick() -> None:
        if state.changes != seen["changes"]:
            seen["changes"] = state.changes
            await show()

    ui.timer(POLL_INTERVAL, tick)


# -- Create Entities -----------------------------------------------------------------------


@app.page("/", title="Create Entities")
async def create_page() -> None:
    ui.label("Create Entities").classes("text-2xl")
    body = ui.column().classes("w-full gap-4").mark("dd-body")
    host = ui.element().mark("dd-dialogs")  # the dialogs: outside the body, which refreshes clear

    async def show() -> None:
        rows = await _read_types()
        if not _shown(body, rows):
            return
        assert not isinstance(rows, str)
        problems = plan.type_problems(rows)
        here = app.context.entity

        def usable(button: str) -> bool:
            return not any(name in problems for name in plan.NEEDS[button])

        with body:
            if problems:
                with ui.card().classes("w-full").mark("dd-missing-types"):
                    ui.label("Entity types to set up").classes("font-medium text-warning")
                    for name, problem in problems.items():
                        ui.label(problem).mark(f"dd-problem-{name}")
                    ui.link("Set them up on the Entity Types page", app.url("/types")).mark("dd-types-link")
            if here is None:
                ui.label("No current entity: pick one in the header to add episodes, shots or assets.").classes(
                    "opacity-70"
                ).mark("dd-no-context")
            else:
                ui.label(f"Current entity: {here.type} {here.label}").mark("dd-context")
            with ui.row().classes("gap-2"):
                ui.button("Create Project", icon="folder", on_click=lambda: project_dialog(host)).mark(
                    "dd-create-project"
                ).set_enabled(usable("project"))
                ui.button("Create Episodes", icon="movie", on_click=lambda: children_dialog(host, "episode")).mark(
                    "dd-create-episodes"
                ).set_enabled(here is not None and usable("episode"))
                ui.button("Create Shots", icon="videocam", on_click=lambda: children_dialog(host, "shot")).mark(
                    "dd-create-shots"
                ).set_enabled(here is not None and usable("shot"))
                ui.button("Create Assets", icon="inventory_2", on_click=lambda: assets_dialog(host)).mark(
                    "dd-create-assets"
                ).set_enabled(here is not None and usable("assets"))

    await show()
    _following(show)


def _enable(row: ui.row, enabled: bool) -> None:
    """Enable or disable the dialog's buttons while a run goes."""
    for button in row.descendants():
        if isinstance(button, ui.button):
            button.set_enabled(enabled)


def _count(label: str, value: int, maximum: int, marker: str) -> ui.number:
    return ui.number(label, value=value, min=0, max=maximum, precision=0, step=1).classes("w-40").mark(marker)


def _int(number: ui.number, maximum: int) -> int | None:
    """The number's whole number, or None (told) when it is not one in ``0..maximum``."""
    value = number.value
    if value is None or value != int(value) or not 0 <= value <= maximum:
        ui.notify(f"{number.props.get('label', 'A count')}: a whole number from 0 to {maximum}", type="warning")
        return None
    return int(value)


async def project_dialog(host: ui.element) -> None:
    with (
        host,
        ui.dialog().props("persistent") as dialog,
        ui.card().classes("w-[32rem] max-w-full").mark("dd-project-dialog"),
    ):
        ui.label("Create a project").classes("text-lg")
        code = ui.input("Project code").classes("w-full").mark("dd-project-code")
        name = ui.input("Project name").classes("w-full").mark("dd-project-name")
        with ui.row().classes("gap-2"):
            episodes = _count("Episodes", 3, plan.MAX_EPISODES, "dd-project-episodes")
            shots = _count("Shots per episode", 10, plan.MAX_SHOTS, "dd-project-shots")
        progress = ui.label("").classes("text-sm opacity-70").mark("dd-progress")

        async def create() -> None:
            text = (code.value or "").strip()
            if not text:
                ui.notify("A project needs a code", type="warning")
                return
            n_episodes = _int(episodes, plan.MAX_EPISODES)
            n_shots = _int(shots, plan.MAX_SHOTS)
            if n_episodes is None or n_shots is None:
                return
            items = plan.plan_project(text, (name.value or "").strip(), n_episodes, n_shots)
            _enable(buttons, False)
            if await _run(items, None, progress):
                ui.notify(f"Created {plan.summary(items)}", type="positive")
                dialog.submit(True)
            else:
                _enable(buttons, True)

        with ui.row() as buttons:
            ui.button("Create", icon="check", on_click=create).mark("dd-project-create")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark("dd-cancel")
    await dialog
    dialog.delete()


async def children_dialog(host: ui.element, kind: str) -> None:
    """Create Episodes (``kind="episode"``, each with its shots) or Create Shots under the
    current entity, after a confirmation naming its path."""
    here: EntityRef | None = app.context.entity
    if here is None:
        ui.notify("Pick an entity in the header first", type="warning")
        return
    try:
        rows: list[EntityTypeRow] = await io(_types)
        existing: list[str] = await io(_child_codes, here.id, kind)
    except Exception as e:  # noqa: BLE001 - told (not signed in, org down, refused)
        ui.notify(f"The {kind}s under {here.label} could not be read: {e}", type="negative", multi_line=True)
        return
    accepted = next((r.allowed_parents for r in rows if r.name == kind), [])
    with (
        host,
        ui.dialog().props("persistent") as dialog,
        ui.card().classes("w-[32rem] max-w-full").mark(f"dd-{kind}-dialog"),
    ):
        ui.label("Create episodes" if kind == "episode" else "Create shots").classes("text-lg")
        if kind == "episode":
            count = _count("Episodes", 3, plan.MAX_EPISODES, "dd-count")
            shots: ui.number | None = _count("Shots per episode", 10, plan.MAX_SHOTS, "dd-shots")
        else:
            count = _count("Shots", 10, plan.MAX_SHOTS, "dd-count")
            shots = None
        confirm = ui.label("").classes("font-medium").mark("dd-confirm")
        progress = ui.label("").classes("text-sm opacity-70").mark("dd-progress")

        def items() -> list[plan.Planned]:
            n = int(count.value or 0)
            if kind == "episode":
                first = plan.next_number(existing, "EP")
                return plan.plan_episodes(n, int(shots.value or 0) if shots else 0, first=first)
            return plan.plan_shots(n, first=plan.next_number(existing, "SH", plan.SHOT_STEP))

        def describe() -> None:
            todo = items()
            codes = [p.code for p in todo if p.type == kind]
            span = f" ({codes[0]} to {codes[-1]})" if len(codes) > 1 else f" ({codes[0]})" if codes else ""
            confirm.set_text(f"Create {plan.summary(todo)}{span} under {here.label}?")

        count.on_value_change(describe)
        if shots is not None:
            shots.on_value_change(describe)
        describe()
        allowed = here.type in accepted
        if not allowed:
            ui.label(
                f"A {kind} cannot be created under a {here.type} (allowed under: {', '.join(accepted) or 'nothing'})."
            ).classes("text-negative").mark("dd-not-allowed")

        async def create() -> None:
            if _int(count, plan.MAX_EPISODES if kind == "episode" else plan.MAX_SHOTS) is None:
                return
            if shots is not None and _int(shots, plan.MAX_SHOTS) is None:
                return
            todo = items()
            _enable(buttons, False)
            if await _run(todo, here.id, progress):
                ui.notify(f"Created {plan.summary(todo)} under {here.label}", type="positive")
                dialog.submit(True)
            else:
                _enable(buttons, True)

        with ui.row() as buttons:
            ui.button("Create", icon="check", on_click=create).mark("dd-children-create").set_enabled(allowed)
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark("dd-cancel")
    await dialog
    dialog.delete()


async def assets_dialog(host: ui.element) -> None:
    """Create Assets in the current entity's project: the ``assets`` entity, the asset types,
    the assets and their tasks that are missing, after a confirmation naming the project."""
    here: EntityRef | None = app.context.entity
    if here is None:
        ui.notify("Pick an entity in the header first", type="warning")
        return
    try:
        project: EntityRef | None = await io(_project_of, here.id)
        existing = await io(_existing_assets, project.id) if project is not None else None
    except Exception as e:  # noqa: BLE001 - told (not signed in, org down, refused)
        ui.notify(f"The assets of {here.label} could not be read: {e}", type="negative", multi_line=True)
        return
    if project is None or existing is None:
        ui.notify(f"{here.label} is not in a project", type="warning")
        return
    todo = plan.plan_assets(existing)
    with (
        host,
        ui.dialog().props("persistent") as dialog,
        ui.card().classes("w-[32rem] max-w-full").mark("dd-assets-dialog"),
    ):
        ui.label("Create assets").classes("text-lg")
        listing = ", ".join(f"{t}/{a}" for t, codes in plan.ASSETS.items() for a in codes)
        ui.label(f"Assets: {listing}; tasks: {', '.join(plan.ASSET_TASKS)}.").classes("text-sm opacity-70")
        if todo:
            ui.label(f"Create {plan.summary(todo)} under {project.label}?").classes("font-medium").mark("dd-confirm")
        else:
            ui.label(f"Every asset already exists under {project.label}.").classes("font-medium").mark("dd-confirm")
        progress = ui.label("").classes("text-sm opacity-70").mark("dd-progress")

        async def create() -> None:
            _enable(buttons, False)
            if await _run(todo, project.id, progress):
                ui.notify(f"Created {plan.summary(todo)} under {project.label}", type="positive")
                dialog.submit(True)
            else:
                _enable(buttons, True)

        with ui.row() as buttons:
            ui.button("Create", icon="check", on_click=create).mark("dd-assets-create").set_enabled(bool(todo))
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark("dd-cancel")
    await dialog
    dialog.delete()


# -- Entity Types --------------------------------------------------------------------------


@app.page("/types", title="Entity Types")
async def types_page() -> None:
    ui.label("Entity Types").classes("text-2xl")
    ui.label(
        "An episodic project: projects under the organization, episodes under a project, shots under an episode, "
        "tasks under a shot; an assets entity under a project, asset types under it, assets under an asset type, "
        "tasks under an asset."
    ).classes("opacity-70")
    body = ui.column().classes("w-full gap-4").mark("dd-types-body")

    async def show() -> None:
        rows = await _read_types()
        if not _shown(body, rows):
            return
        assert not isinstance(rows, str)
        problems = plan.type_problems(rows)
        missing = plan.missing_types(rows)
        extended = plan.extended_types(rows)
        with body:
            for spec in plan.EPISODIC_TYPES:
                with ui.row().classes("items-center gap-3"):
                    ui.icon(spec.icon)
                    ui.label(f"{spec.title} ({spec.name}), under {', '.join(plan.PARENTS[spec.name])}").classes("w-72")
                    status = problems.get(spec.name, "defined").removeprefix(f"{spec.name}: ")
                    ui.label(status).classes("text-positive" if spec.name not in problems else "text-warning").mark(
                        f"dd-type-{spec.name}"
                    )
            if extended:
                ui.label("A defined type keeps its other parents: the missing ones are added to it.").classes(
                    "text-sm opacity-70"
                ).mark("dd-parents-added")

            async def define() -> None:
                button.set_enabled(False)
                try:
                    for spec in missing:
                        await io(_define, spec)
                    for type_id, update in extended:
                        await io(_update_type, type_id, update)
                except Exception as e:  # noqa: BLE001 - a refusal (not an admin): told
                    ui.notify(f"The entity types were not set up: {e}", type="negative", multi_line=True)
                else:
                    ui.notify("Episodic project entity types set up", type="positive")
                await show()

            button = ui.button("Set up episodic project entity types", icon="add", on_click=define)
            button.mark("dd-define-types").set_enabled(bool(missing or extended))

    await show()
    _following(show)
