"""Native Apps (V3-D61): the installed native app plugins, where their apps are on this
computer, what the context's settings ask for, and the Python environments built for them.

======================================  =========================================================
``/`` (Native apps)                     each plugin: versions, executables and editable
                                        packages (this computer), found installs, the
                                        context's settings, Run
``/environments``                       each environment: requirements and where each came
                                        from, resolved packages, who used it (entity paths,
                                        with the ``environment_user`` actions); Update, Remove
``native_apps.environment_user``        an action context (menu, item ``EntityRef``): an
                                        entity that used an environment
``NativeAppsService``                   other apps run an app, or open a file with its app
======================================  =========================================================
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from nicegui import ui
from tgzr.edge.nice_client.actions import ActionCtx, ActionMenu, ActionResult
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host, HostUnavailable
from tgzr.edge.nice_client.runtime import io
from tgzr.edge.nice_client.services import ServicePriority
from tgzr.libs.native_apps import AmbiguousApp, NativeApp, NativeAppError, NativeApps, editable_package
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.modules.native_apps import contract

from .actions import ENTITY_CONTEXTS, GROUP
from .core import native_apps_of, started_message
from .services import AppInfo, NativeAppsService

log = logging.getLogger("tgzr.edge.nice_apps.native_apps")

app = NiceApp(
    "native_apps",
    title="Native Apps",
    description="Run native apps such as Blender in an entity's context, through the plugins you install.",
    icon="apps",
    client_api=">=4,<5",  # 3.2: actions (V3-D58)
)
host = app.require(Host)  # the folder picker for editable packages

# Where other packages' actions show (V3-D58): part of this app's API.
environment_user = app.action_context(
    "environment_user",
    kind="menu",
    item=EntityRef,
    title="Environment user",
    description="An entity that used a Python environment (the Environments page)",
)


@app.action(
    "open",
    title="Open...",
    icon="launch",
    tooltip="Pick which native app to start in this entity's context",
    contexts=ENTITY_CONTEXTS,
    item=EntityRef,
    selection="any",
    group=GROUP,
    order=300,  # first of its group
)
async def open_with(ctx: ActionCtx) -> ActionResult | None:
    """A dialog listing the installed native apps; the chosen one starts in the entity's context."""
    entity = ctx.item
    if not isinstance(entity, EntityRef):
        return ActionResult.notify("Pick an entity first", "warning")
    try:
        core = native_apps_of(ctx.app)
    except NativeAppError as e:
        return ActionResult.notify(str(e), "negative")
    plugins = {p.name: p for p in core.apps()}
    if not plugins:
        return ActionResult.notify("No native app plugin is installed", "warning")
    picked: dict[str, str] = {"name": next(iter(plugins))}
    with ui.dialog() as dialog, ui.card().classes("min-w-[20rem]").mark("na-open-dialog"):
        ui.label(f"Open {entity.label} in...").classes("text-lg")
        items: dict[str, ui.item] = {}

        def pick(name: str) -> None:
            picked["name"] = name
            for n, item in items.items():
                item.props(remove="active") if n != name else item.props("active")

        with ui.list().props("bordered separator").classes("w-full"):
            for name, p in plugins.items():
                with ui.item(on_click=lambda name=name: pick(name)).props("clickable") as item:
                    items[name] = item
                    with ui.item_section().props("avatar"):
                        ui.icon("launch")
                    with ui.item_section():
                        ui.item_label(p.title)
                item.mark(f"na-open-{name}")
                item.on("dblclick", lambda name=name: dialog.submit(name))
        pick(picked["name"])
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            ui.button("Open", on_click=lambda: dialog.submit(picked["name"])).mark("na-open-ok")
    try:
        dialog.open()
        chosen = await dialog
    finally:
        dialog.delete()
    if chosen is None:
        return None
    plugin = plugins[chosen]
    try:
        record = await io(core.run, plugin.name, entity.id)
    except NativeAppError as e:
        return ActionResult.notify(str(e), "negative")
    return ActionResult.notify(*started_message(record, plugin.title, entity.label))


def _entity_id(entity: EntityRef | str) -> str:
    return entity if isinstance(entity, str) else entity.id


class ClientNativeApps(NativeAppsService):
    """The client's native apps (Native Apps' own implementation)."""

    def _core(self) -> NativeApps:
        return native_apps_of(self.provider.context)

    def apps(self) -> list[AppInfo]:
        return [
            AppInfo(name=a.name, title=a.title, extensions=list(a.extensions), versions=dict(a.versions))
            for a in self._core().apps()
        ]

    def apps_for(self, path: str) -> list[str]:
        return [a.name for a in self._core().apps_for(path)]

    async def run(
        self,
        app: str,
        entity: EntityRef | str,
        files: Sequence[str] = (),
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        core = self._core()
        return await io(
            lambda: core.run(app, _entity_id(entity), list(files), background=background, entry=entry, env=env)
        )

    async def open(
        self,
        path: str,
        entity: EntityRef | str,
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any] | None:
        core = self._core()
        entity_id = _entity_id(entity)
        try:
            name = (await io(core.app_for, path, entity_id)).name
        except AmbiguousApp as e:
            if self.provider.context.runtime.host_kind == "headless":
                raise
            chosen = await choose_app(core, e.candidates, path)
            if chosen is None:
                return None
            name = chosen
        return await io(lambda: core.run(name, entity_id, [path], background=background, entry=entry, env=env))


app.provide(NativeAppsService, ClientNativeApps, priority=ServicePriority.DEFAULT)


async def choose_app(core: NativeApps, candidates: Sequence[str], path: str) -> str | None:
    """Ask the user which app opens ``path``; None: cancelled."""
    with ui.dialog() as dialog, ui.card().mark("na-choose"):
        ui.label(f"Open {Path(path).name} with").classes("text-lg")
        for name in candidates:
            title = core.app(name).title
            ui.button(title, on_click=lambda n=name: dialog.submit(n)).props("flat").mark(f"na-choose-{name}")
        ui.label("To choose for every file of this kind, set it in the native apps settings.").classes(
            "text-sm opacity-70"
        )
        ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
    return await dialog


# -- pages ---------------------------------------------------------------------------------------


def _core_or_error() -> NativeApps | None:
    try:
        return native_apps_of(app.context)
    except NativeAppError as e:
        ui.label(str(e)).classes("text-negative").mark("na-error")
        return None


@app.page("/", title="Native apps")
async def page() -> None:
    ui.label("Native apps").classes("text-2xl")
    core = _core_or_error()
    if core is None:
        return
    entity = app.context.entity
    settings: contract.NativeAppsSettings | None = None
    if entity is not None:
        try:
            settings = await io(core.settings, entity.id)
        except Exception as e:  # noqa: BLE001 - told in the page
            ui.label(f"The settings could not be read: {e}").classes("text-negative").mark("na-settings-error")
    where = f"{entity.type} {entity.label}" if entity is not None else ""
    ui.label(
        f"Settings of {where}." if entity is not None else "Pick an entity in the header to run an app in its context."
    ).classes("opacity-70").mark("na-where")
    for broken in core.broken:
        ui.label(f"Plugin {broken.entry_point} did not load: {broken.error}").classes("text-negative").mark(
            f"na-broken-{broken.entry_point}"
        )
    apps = core.apps()
    if not apps:
        ui.label("No native app plugin is installed: install one from the hub (Blender...).").mark("na-none")
    for native in apps:
        _app_card(core, native, entity, settings)
    with ui.row().classes("gap-2"):
        ui.link("Environments", "/apps/native_apps/environments").mark("na-envs-link")


def _app_card(
    core: NativeApps, native: NativeApp, entity: EntityRef | None, settings: contract.NativeAppsSettings | None
) -> None:
    config = core.config.load().app(native.name)
    with ui.card().classes("w-full").mark(f"na-app-{native.name}"):
        with ui.row().classes("items-center gap-3 w-full"):
            ui.label(native.title).classes("text-lg font-medium")
            if native.extensions:
                ui.label(", ".join(native.extensions)).classes("text-sm opacity-70")
            if config.editable:
                ui.badge(f"{len(config.editable)} editable", color="info").tooltip(
                    "Editable packages from this computer replace or add to what the settings ask for"
                ).mark(f"na-editable-badge-{native.name}")
            ui.space()
            if entity is not None:

                async def run_here(name: str = native.name, entity: EntityRef = entity) -> None:
                    try:
                        record = await io(core.run, name, entity.id)
                    except NativeAppError as e:
                        ui.notify(str(e), type="negative", multi_line=True)
                        return
                    text, kind = started_message(record, native.title, entity.label)
                    ui.notify(text, type=kind, multi_line=True)

                ui.button("Run", icon="launch", on_click=run_here).props("flat dense").mark(f"na-run-{native.name}")
        if settings is not None:
            chosen = settings.app(native.name)
            version = chosen.version or native.default_version()
            reqs = chosen.requirements.apply()
            parts = [f"version {version}" if version else "", f"packages: {', '.join(reqs)}" if reqs else ""]
            env = chosen.env.root
            if env:
                parts.append(f"{len(env)} environment variable change(s)")
            text = "; ".join(p for p in parts if p) or "nothing set"
            ui.label(f"This context: {text}").classes("text-sm").mark(f"na-context-{native.name}")
        if native.finds_installs:
            found_box = ui.column().classes("gap-0")

            async def search(box: Any = found_box, n: NativeApp = native) -> None:
                installs = await io(n.find_installs)
                box.clear()
                with box:
                    if not installs:
                        ui.label("No install found on this computer").classes("text-sm opacity-70").mark(
                            f"na-found-none-{n.name}"
                        )
                    for i in installs:
                        ui.label(f"Found {n.title} {i.version or ''}: {i.executable}").classes("text-sm").mark(
                            f"na-found-{n.name}-{i.version}"
                        )

            ui.button("Find installs", icon="search", on_click=search).props("flat dense").mark(
                f"na-search-{native.name}"
            )
        rows = (
            [(v, native.versions[v], config.executables.get(v)) for v in sorted(native.versions, reverse=True)]
            if native.versions
            else [(None, None, config.executable)]
        )
        for version, python, path in rows:
            _executable_row(core, native, version, python, path)
        if any(native.versions.values()):  # editable packages need the app's Python
            # Open when some are set: they change every run of the app here.
            with (
                ui.expansion("Advanced", icon="tune", value=bool(config.editable))
                .classes("w-full")
                .props("dense")
                .mark(f"na-advanced-{native.name}")
            ):
                _editable_section(core, native)


def _editable_section(core: NativeApps, native: NativeApp) -> None:
    """This computer's editable packages for ``native``: project folders installed editable in
    every environment of the app built here (a developer's checkouts)."""
    ui.label("Editable packages (this computer only)").classes("font-medium")
    ui.label(
        "Project folders installed editable in every run of this app here: your code is used as it is "
        "at each start. A package the settings require is replaced by its editable folder."
    ).classes("text-sm opacity-70")
    box = ui.column().classes("w-full gap-1")

    def render() -> None:
        box.clear()
        with box:
            for folder in core.config.load().app(native.name).editable:
                with ui.row().classes("items-center gap-2 w-full"):
                    try:
                        what = editable_package(folder).name
                    except NativeAppError as e:
                        ui.label(str(e)).classes("text-negative text-sm").mark(f"na-editable-error-{native.name}")
                    else:
                        ui.label(what).classes("font-mono").mark(f"na-editable-{native.name}-{what}")
                    ui.label(folder).classes("text-sm opacity-70 grow")

                    def remove(f: str = folder) -> None:
                        core.config.remove_editable(native.name, f)
                        render()

                    ui.button(icon="delete", on_click=remove).props("flat dense").tooltip("Remove").mark(
                        f"na-editable-remove-{native.name}"
                    )

    render()
    with ui.row().classes("items-center gap-2 w-full"):
        field = ui.input("Project folder").classes("grow").props("dense").mark(f"na-editable-input-{native.name}")

        async def browse() -> None:
            try:
                folder = await io(host.get().pick_folder)
            except HostUnavailable as e:
                ui.notify(str(e), type="warning")
                return
            if folder is not None:
                field.value = str(folder)

        def add() -> None:
            raw = (field.value or "").strip()
            try:
                package = editable_package(raw)
            except NativeAppError as e:
                ui.notify(str(e), type="negative", multi_line=True)
                return
            core.config.add_editable(native.name, str(package.folder))
            field.value = ""
            render()

        ui.button("Browse", icon="folder_open", on_click=browse).props("flat dense")
        ui.button("Add", icon="add", on_click=add).props("flat dense").mark(f"na-editable-add-{native.name}")


def _executable_row(
    core: NativeApps, native: NativeApp, version: str | None, python: str | None, path: str | None
) -> None:
    key = f"{native.name}-{version or 'any'}"
    with ui.row().classes("items-center gap-2 w-full"):
        if version is not None:
            ui.label(f"{native.title} {version}").classes("w-32")
            ui.label(f"Python {python}" if python else "no Python").classes("w-24 text-sm opacity-70")
        field = ui.input("Executable", value=path or "").classes("grow").props("dense").mark(f"na-exe-{key}")

        def save(f: Any = field, v: str | None = version) -> None:
            value = (f.value or "").strip()
            core.config.set_executable(native.name, v, value or None)
            ui.notify("Saved" if value else "Removed", type="positive")

        ui.button("Save", on_click=save).props("flat dense").mark(f"na-save-{key}")


def _entity_of(core: NativeApps, entity_id: str) -> EntityRef | None:
    """The entity with its path, or None when it is gone or the user may not read it."""
    try:
        return EntityRef.from_path(core.session.query(entities.path, {"id": entity_id}))
    except Exception:  # noqa: BLE001 - shown as its id
        return None


def _app_title(core: NativeApps, name: str) -> str:
    try:
        return core.app(name).title
    except NativeAppError:  # its plugin was removed since
        return name


def _type_icons(core: NativeApps) -> dict[str, str]:
    """Entity type -> its icon (``entities.types``: one query for every type); empty when the
    org does not answer (the buttons use a generic icon)."""
    try:
        return {t.name: t.icon for t in core.session.query(entities.entity_types, {}) if t.icon}
    except Exception:  # noqa: BLE001 - the icons are a nicety
        return {}


def _entity_button(entity_id: str, ref: EntityRef | None, icons: dict[str, str]) -> None:
    """The entity's type icon and path; its actions (``environment_user``) in the dropdown (the
    menu says "No actions" when none applies). Not readable: the same button in the warning
    color, its menu saying the entity cannot be found."""
    if ref is None:
        with (
            ui.button(entity_id, icon="help_outline", color="warning")
            .props("flat dense no-caps icon-right=arrow_drop_down")
            .mark(f"na-env-user-{entity_id}")
        ):
            with ui.menu():
                ui.menu_item(f"{entity_id} cannot be found: it was removed, or you may not read it").props(
                    "disable"
                ).mark(f"na-env-user-gone-{entity_id}")
        return
    with (
        ui.button(ref.label, icon=icons.get(ref.type) or "label")
        .props("flat dense no-caps icon-right=arrow_drop_down")
        .tooltip(f"code {ref.code} · type {ref.type} · id {ref.id}")
        .mark(f"na-env-user-{entity_id}")
    ):
        ActionMenu(environment_user, item=ref)


@app.page("/environments", title="Native app environments")
async def environments_page() -> None:
    ui.label("Native app environments").classes("text-2xl")
    core = _core_or_error()
    if core is None:
        return
    ui.label(
        "Built on this computer from the requirements of the settings and the plugins; shared by every "
        "entity asking for the same packages, and kept until the requirements change or you update them."
    ).classes("opacity-70")
    body = ui.column().classes("w-full gap-3")

    async def show() -> None:
        manifests = await io(core.environments.list)
        ids = list(dict.fromkeys(u.entity_id for m in manifests for u in m.users[:10]))
        refs = {i: await io(_entity_of, core, i) for i in ids}
        icons = await io(_type_icons, core) if ids else {}
        body.clear()
        with body:
            if not manifests:
                ui.label("No environment yet.").mark("na-envs-none")
            for m in manifests:
                with ui.card().classes("w-full").mark(f"na-env-{m.key}"):
                    with ui.row().classes("items-center gap-3 w-full"):
                        ui.label(f"Python {m.python_version}").classes("font-medium")
                        if m.editable:
                            ui.badge("editable", color="info").mark(f"na-env-editable-{m.key}")
                        ui.label(f"updated {m.updated_at}").classes("text-sm opacity-70")
                        ui.space()

                        async def update(key: str = m.key) -> None:
                            try:
                                await io(core.environments.update, key)
                            except NativeAppError as e:
                                ui.notify(str(e), type="negative", multi_line=True)
                                return
                            await show()

                        async def remove(key: str = m.key) -> None:
                            await io(core.environments.remove, key)
                            await show()

                        ui.button("Update", icon="update", on_click=update).props("flat dense").mark(
                            f"na-env-update-{m.key}"
                        )
                        ui.button("Remove", icon="delete", on_click=remove).props("flat dense").mark(
                            f"na-env-remove-{m.key}"
                        )
                    ui.label("Requirements").classes("font-medium")
                    for s in m.sources:
                        ui.label(f"{s.op} {s.requirement}  ({s.label})").classes("text-sm").mark("na-env-source")
                    for name, folder in m.editable.items():
                        ui.label(f"Editable: {name} from {folder} (this computer only)").classes(
                            "text-sm text-info"
                        ).mark(f"na-env-editable-{m.key}-{name}")
                    ui.label("Installed: " + ", ".join(f"{n}=={v}" for n, v in m.resolved.items())).classes(
                        "text-sm"
                    ).mark(f"na-env-resolved-{m.key}")
                    ui.label("Used by").classes("font-medium")
                    with ui.column().classes("gap-0").mark(f"na-env-users-{m.key}"):
                        for u in m.users[:10]:
                            ref = refs.get(u.entity_id)
                            with ui.row().classes("items-center gap-1 text-sm"):
                                ui.label(f"{_app_title(core, u.app)} in")
                                _entity_button(u.entity_id, ref, icons)

    await show()
