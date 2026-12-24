"""Storage (V3-D63): the org's storages on this computer, their files, and their definitions.

======================================  =========================================================
``/`` (Storages)                        each storage: this computer's local folder and the
                                        type's client fields, Browse; admins (``storage:admin``):
                                        New, Edit, Delete, who may use it
``/browse/{name}?path=``               a storage's folder (:mod:`.browse`): what is in the
                                        storage, here, or both; Pull, Push, New, Delete
``StorageService``                      other apps move files by storage name
``storage.item_menu``,                  action contexts (``StorageItemRef``): a browser
``storage.folder_toolbar``,             item's menu, the browsed folder's toolbar and menu
``storage.folder_menu``,                (``folder_menu``), a missing
``storage.missing_item_toolbar``,       item's toolbar and menu, a storage's row in Browse
``storage.missing_item_menu``,          Files; this app's commands are actions there,
``storage.path_toolbar``                other apps add theirs
Browse Files                            an action in the Entity Browser's details: the
                                        entity's folder in each storage (V3-D64)
``@app.on_org_events``                  ``storage.Storage`` and ``access.Tuple``: shown again
======================================  =========================================================

Every operation goes through ``tgzr.libs.storage``: the org decides who uses a storage and
issues its credentials; the admin's forms are the type's own models (its backend is installed
here by its module), with a picker of the org's secrets.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from nicegui import ui
from pydantic import BaseModel, ValidationError
from tgzr.edge.nice_client.actions import ActionBar, ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host, HostUnavailable
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.edge.nice_client.services import ServicePriority
from tgzr.libs.naming import NamingError, NamingService
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm
from tgzr.libs.storage import NotConfigured, StorageError, Storages, StorageService
from tgzr.libs.storage.paths import local_path
from tgzr.libs.storage.service import BoundStorageService
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import access
from tgzr.orgs.contract.builtins.secrets import list_secrets
from tgzr.orgs.modules.storage import contract
from tgzr.orgs.modules.storage.contract import (
    CreateStorage,
    StorageItemRef,
    StorageRow,
    TypeRow,
    UpdateStorage,
    storage_object,
)

from .core import storages_of
from .forms import form_factory

log = logging.getLogger("tgzr.edge.nice_apps.storage")

app = NiceApp(
    "storage",
    title="Storage",
    description="The org's storages on this computer: local folders, browse, pull and push; admins define them.",
    icon="cloud_sync",
    client_api=">=4,<5",  # 3.2: actions (the browser's menus); 3.3: the folder tile offered for an item
    layout=ShellLayout(left_drawer=Panel(open=False)),  # the listing needs the width
)
host = app.require(Host)  # the folder picker, showing a local file or folder
naming = app.require(NamingService)  # Browse Files (V3-D64)

# Where other packages' actions show (V3-D58): part of this app's API.
item_menu = app.action_context(
    "item_menu",
    kind="menu",
    item=StorageItemRef,
    title="Storage item",
    description="The menu of a file or folder in a storage's browser: this app's commands (Open, "
    "Details, Reveal in File Manager, Copy the local path, Delete) and other apps' actions",
)
folder_toolbar = app.action_context(
    "folder_toolbar",
    kind="toolbar",
    item=StorageItemRef,
    title="Storage folder",
    description="The toolbar of the folder a storage's browser shows (it may not exist yet): this "
    "app's commands (Refresh, Pull, Push, Create Folder, Reveal in File Manager) and other apps' actions",
)
folder_menu = app.action_context(
    "folder_menu",
    kind="menu",
    item=StorageItemRef,
    title="Storage folder menu",
    description="The menu of the folder a storage's browser shows: this app's commands (New folder, "
    "New file, Delete from the storage) and other apps' actions",
)
missing_item_toolbar = app.action_context(
    "missing_item_toolbar",
    kind="toolbar",
    item=StorageItemRef,
    title="Missing storage item",
    description="The toolbar of a file the browser was asked to show that exists neither in the storage "
    "nor on this computer (Create empty file; other apps: create it with a default content)",
)
missing_item_menu = app.action_context(
    "missing_item_menu",
    kind="menu",
    item=StorageItemRef,
    title="Missing storage item menu",
    description="The menu of a file the browser was asked to show that does not exist yet",
)
path_toolbar = app.action_context(
    "path_toolbar",
    kind="toolbar",
    item=StorageItemRef,
    title="Storage path",
    description="The toolbar of a storage's row in the Browse Files dialog (Show in Storage)",
)

EVERY_MEMBER = "org:self#member"
PERM_ADMIN = "storage:admin"


class ClientStorageService(BoundStorageService):
    """The client's storages (Storage's own implementation)."""

    def storages_api(self) -> Storages:
        return storages_of(self.provider.context)


app.provide(StorageService, ClientStorageService, priority=ServicePriority.DEFAULT)


@dataclass
class State:
    """Counts what may change the shown storages; open pages follow it."""

    changes: int = 0


state = State()


@app.on_org_events("storage.Storage", "access.Tuple")
def storages_changed(_events: list[Any]) -> None:
    state.changes += 1


# -- what the page shows --------------------------------------------------------------------------


@dataclass
class View:
    rows: list[StorageRow]
    types: dict[str, TypeRow]
    admin: bool
    secrets: list[str] | None = None  # the org's secret names; None: the caller may not see them
    holders: dict[str, list[str]] = field(default_factory=dict)  # storage id -> direct "user" subjects


def load_view(storages: Storages) -> View:
    """Everything the Storages page shows, read from the org (blocking)."""
    session = storages.session
    rows = storages.definitions()
    types = {t.name: t for t in session.query(contract.types, NoParams())}
    admin = session.query(access.check, access.CheckParams(permission=PERM_ADMIN)).allowed
    view = View(rows=rows, types=types, admin=admin)
    if admin:
        # Secret names are for org admins and secret managers: a storage manager may not read them.
        if session.query(access.check, access.CheckParams(permission="secrets:read")).allowed:
            view.secrets = [s.name for s in session.query(list_secrets, NoParams())]
        for row in rows:
            holders = session.query(access.who, access.WhoParams(object=storage_object(row.id)))
            view.holders[row.id] = [h.subject for h in holders if h.relation == "user" and h.inherited_from is None]
    return view


def _goto(url: str) -> Callable[[], None]:
    return lambda: ui.navigate.to(url)


def _who(subject: str) -> str:
    if subject == EVERY_MEMBER:
        return "Every member"
    kind, _, rest = subject.partition(":")
    return f"{kind.capitalize()} {rest.rsplit('|', 1)[-1]}"


async def _send(what: str, call: Callable[[], Any]) -> Any:
    """Run an org command; a refusal is told, not raised (None)."""
    try:
        return await io(call)
    except Exception as e:  # noqa: BLE001 - told to the user (a refusal, the org down)
        ui.notify(f"{what}: {e}", type="negative", multi_line=True)
        return None


# -- the Storages page -------------------------------------------------------------------------------


@app.page("/", title="Storage")
async def page() -> None:
    ui.label("Storages").classes("text-2xl")
    body = ui.column().classes("w-full gap-4").mark("st-body")
    seen = {"changes": -1}

    async def show() -> None:
        seen["changes"] = state.changes
        try:
            storages = storages_of(app.context)
            view = await io(load_view, storages)
        except Exception as e:  # noqa: BLE001 - told in the page
            body.clear()
            with body:
                ui.label(str(e)).classes("text-negative").mark("st-error")
            return
        if view is None:  # the client is stopping
            return
        body.clear()
        with body:
            if not view.rows:
                ui.label("The org has no storage yet." + ("" if view.admin else " Ask an admin to define one.")).mark(
                    "st-none"
                )
            for broken in storages.broken:
                ui.label(f"Backend {broken.entry_point} did not load: {broken.error}").classes("text-negative")
            for row in view.rows:
                _storage_card(storages, view, row, show)
            if view.admin:
                _new_storage(storages, view, show)

    async def tick() -> None:
        if state.changes != seen["changes"]:
            await show()

    await show()
    ui.timer(POLL_INTERVAL, tick)


Reload = Callable[[], Awaitable[None]]


def _storage_card(storages: Storages, view: View, row: StorageRow, reload: Reload) -> None:
    type_row = view.types.get(row.type)
    backend = storages.backends.get(row.type)
    with ui.card().classes("w-full").mark(f"st-storage-{row.name}"):
        with ui.row().classes("items-center gap-3 w-full"):
            ui.label(row.name).classes("text-lg font-medium")
            ui.badge(type_row.title if type_row else row.type).props("outline")
            if row.description:
                ui.label(row.description).classes("text-sm opacity-70")
            ui.space()
            ui.button("Browse", icon="folder_open", on_click=_goto(f"/apps/storage/browse/{row.name}")).props(
                "flat dense"
            ).mark(f"st-browse-{row.name}")
            if view.admin:
                ui.button(icon="edit", on_click=partial(_edit, storages, view, row, reload)).props(
                    "flat dense"
                ).tooltip("Edit").mark(f"st-edit-{row.name}")
                ui.button(icon="delete", on_click=partial(_delete, storages, row, reload)).props("flat dense").tooltip(
                    "Delete"
                ).mark(f"st-delete-{row.name}")
        if backend is None:
            ui.label(
                f"No backend for {row.type} on this computer: restart the client after its module installed it."
            ).classes("text-warning").mark(f"st-no-backend-{row.name}")
        _local_folder(storages, row)
        if backend is not None and backend.type.client.model_fields:
            _client_fields(storages, row, backend.type.client)
        if view.admin:
            _grants(storages, view, row, reload)


def _local_folder(storages: Storages, row: StorageRow) -> None:
    current = storages.local_root(row.name)
    with ui.row().classes("items-center gap-2 w-full"):
        entry = (
            ui.input("Local folder (this computer)", value=str(current) if current else "")
            .classes("grow")
            .props("dense")
            .mark(f"st-local-{row.name}")
        )

        async def pick() -> None:
            try:
                folder = await io(host.get().pick_folder)
            except HostUnavailable as e:
                ui.notify(str(e), type="warning")
                return
            if folder is not None:
                entry.value = str(folder)

        async def save() -> None:
            raw = (entry.value or "").strip()
            if raw and not Path(raw).expanduser().is_absolute():
                ui.notify("Give the whole path of a folder, e.g. /home/me/projects or D:\\projects", type="warning")
                return
            try:  # checks the folder, writes its marker (V3-D71); asks the org
                await io(storages.set_local_root, row.name, str(Path(raw).expanduser()) if raw else None)
            except StorageError as e:
                ui.notify(str(e), type="negative", multi_line=True)
                return
            ui.notify(f"{row.name}: local folder {'saved' if raw else 'forgotten'}", type="positive")

        ui.button(icon="folder", on_click=pick).props("flat dense").tooltip("Choose a folder")
        ui.button("Save", on_click=save).props("flat dense").mark(f"st-local-save-{row.name}")


def _client_fields(storages: Storages, row: StorageRow, model: type[BaseModel]) -> None:
    """The type's fields for this computer (a user's own token: in the keyring)."""
    try:
        current: Any = storages.config.client(row.name, model)
    except NotConfigured:
        current = model

    def save(value: BaseModel) -> None:
        storages.config.set_client(row.name, model, {name: getattr(value, name) for name in model.model_fields})
        ui.notify(f"{row.name}: saved for this computer", type="positive")

    with ui.expansion("This computer's settings", icon="tune").classes("w-full").props("dense"):
        PydanticForm(current, factory=form_factory(), on_submit=save).mark(f"st-client-{row.name}")


def _grants(storages: Storages, view: View, row: StorageRow, reload: Reload) -> None:
    holders = view.holders.get(row.id, [])
    obj = storage_object(row.id)
    session = storages.session

    async def change(ref: Any, subject: str) -> None:
        payload = {"object": obj, "relation": "user", "subject": subject}
        if await _send("Not changed", lambda: session.command(ref, payload)) is not None:
            await reload()

    with ui.row().classes("items-center gap-2 w-full").mark(f"st-grants-{row.name}"):
        ui.label("May use it:").classes("text-sm")
        if not holders:
            ui.label("only org admins").classes("text-sm opacity-70").mark(f"st-holders-none-{row.name}")
        for subject in holders:
            ui.chip(_who(subject), removable=True, on_value_change=partial(change, access.revoke, subject)).props(
                "dense"
            ).mark(f"st-holder-{row.name}")
        if EVERY_MEMBER not in holders:
            ui.button("Every member", icon="group_add", on_click=partial(change, access.grant, EVERY_MEMBER)).props(
                "flat dense"
            ).mark(f"st-grant-members-{row.name}")
    ui.label(f"Other grants (a group, a member, a service): the org's Admin > Access, object {obj}").classes(
        "text-xs opacity-60"
    )


def _config_form(storages: Storages, view: View, type_name: str, value: dict[str, Any] | None) -> PydanticForm | None:
    """The type's configuration form, from its backend's model; None (told) when it is missing."""
    backend = storages.backends.get(type_name)
    if backend is None:
        ui.label(f"No backend for {type_name} on this computer: restart the client to get it.").classes("text-warning")
        return None
    model = backend.type.config
    start: Any = model
    if value is not None:
        try:
            start = model.model_validate(value)
        except ValidationError:
            start = model.model_construct(**value)  # the admin fixes it in the form
    return PydanticForm(start, factory=form_factory(view.secrets), show_submit=False)


def _new_storage(storages: Storages, view: View, reload: Reload) -> None:
    choices = {t.name: t.title for t in sorted(view.types.values(), key=lambda t: t.title)}
    with ui.expansion("New storage", icon="add").classes("w-full").mark("st-new"):
        name = ui.input("Name", placeholder="renders").classes("w-full").mark("st-new-name")
        description = ui.input("Description").classes("w-full").mark("st-new-description")
        kind = ui.select(choices, label="Type", value=next(iter(choices), None)).classes("w-full").mark("st-new-type")
        box = ui.column().classes("w-full")
        forms: dict[str, PydanticForm | None] = {}

        def show_form() -> None:
            box.clear()
            with box:
                forms["config"] = _config_form(storages, view, kind.value, None) if kind.value else None

        kind.on_value_change(show_form)
        show_form()
        every = ui.checkbox("Every member may use it", value=True).mark("st-new-every")

        async def create() -> None:
            form = forms.get("config")
            config = form.validate() if form is not None else None
            if config is None:
                return
            try:
                payload = CreateStorage(
                    name=(name.value or "").strip(),
                    type=kind.value,
                    config=config.model_dump(mode="json"),
                    description=(description.value or "").strip(),
                )
            except ValidationError:
                ui.notify("A name is 2 to 41 lowercase letters, digits, - or _, starting with a letter", type="warning")
                return
            session = storages.session
            done = await _send("Not created", lambda: session.command(contract.create_storage, payload))
            if done is None:
                return
            if every.value:
                grant = {"object": storage_object(done.aggregate_id), "relation": "user", "subject": EVERY_MEMBER}
                await _send("Created, but not granted", lambda: session.command(access.grant, grant))
            ui.notify(f"Storage {payload.name} created", type="positive")
            await reload()

        ui.button("Create", icon="check", on_click=create).mark("st-new-create")


async def _edit(storages: Storages, view: View, row: StorageRow, reload: Reload) -> None:
    with ui.dialog() as dialog, ui.card().classes("w-[40rem]").mark("st-edit-dialog"):
        ui.label(f"Edit {row.name}").classes("text-lg")
        description = ui.input("Description", value=row.description).classes("w-full").mark("st-edit-description")
        form = _config_form(storages, view, row.type, row.config)
        payload: dict[str, UpdateStorage] = {}

        def save() -> None:
            config = form.validate() if form is not None else None
            if config is not None:  # else the form shows what to fix
                text = (description.value or "").strip()
                payload["update"] = UpdateStorage(config=config.model_dump(mode="json"), description=text)
                dialog.submit(True)

        with ui.row():
            ui.button("Save", icon="check", on_click=save).mark("st-edit-save")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    await dialog
    dialog.delete()  # before reload(), which clears the card holding it
    if "update" not in payload:
        return
    update = partial(storages.session.command, contract.update_storage, payload["update"], aggregate_id=row.id)
    if await _send("Not saved", update) is not None:
        ui.notify(f"{row.name} saved", type="positive")
        await reload()


async def _delete(storages: Storages, row: StorageRow, reload: Reload) -> None:
    with ui.dialog() as dialog, ui.card().mark("st-delete-dialog"):
        ui.label(f"Delete storage {row.name}?").classes("text-lg")
        ui.label("Its files stay where they are; apps naming it stop working.").classes("text-sm opacity-70")
        with ui.row():
            ui.button("Delete", color="negative", on_click=lambda: dialog.submit(True)).mark("st-delete-confirm")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    confirmed = await dialog
    dialog.delete()  # before reload(), which clears the card holding it
    if not confirmed:
        return
    remove = partial(storages.session.command, contract.delete_storage, {}, aggregate_id=row.id)
    if await _send("Not deleted", remove) is not None:
        ui.notify(f"{row.name} deleted", type="positive")
        await reload()


# -- Browse Files (the Entity Browser's details, V3-D64) -----------------------------------


async def _storage_paths(entity_id: str) -> tuple[str, list[tuple[str, str | None]]]:
    """The entity's folder (the same in every storage), and each storage's local folder for it
    on this computer (None: no local folder set)."""
    folder = await io(naming.get().folder, entity_id)
    core = storages_of(app.context)
    rows = await io(core.definitions)
    out: list[tuple[str, str | None]] = []
    for row in sorted(rows, key=lambda r: r.name):
        root = core.local_root(row.name)
        out.append((row.name, str(local_path(root, folder)) if root is not None else None))
    return folder, out


def _copy_row(label: str, value: str, marker: str) -> None:
    def copy() -> None:
        ui.clipboard.write(value)
        ui.notify(f"Copied {value}")

    with ui.row().classes("items-center gap-2 no-wrap w-full"):
        ui.label(label).classes("w-32 shrink-0 opacity-70")
        ui.label(value).classes("font-mono text-sm break-all").mark(f"{marker}-value")
        ui.space()
        ui.button(icon="content_copy", on_click=copy).props("flat dense round").tooltip("Copy").mark(marker)


@app.action(
    "browse_files",
    title="Browse Files",
    icon="cloud_sync",
    contexts=["entity_browser.detail_pane", "entity_collections.member_entity"],
    item=EntityRef,
    modules=["naming", "storage"],
    tooltip="The entity's folder in each storage, and on this computer (one storage set on this "
    "computer: its browser there)",
)
async def browse_files(ctx: ActionCtx) -> ActionResult | None:
    """A dialog: the entity's storage path, and its local folder for each storage. With exactly
    one storage set on this computer, its browser at that path instead (Show in Storage)."""
    from .browse import show_url  # the Browse page's module imports this one

    client = ui.context.client  # the pane may redraw while the org answers: the page holds the dialog
    try:
        folder, rows = await _storage_paths(ctx.item.id)
    except (NamingError, StorageError) as e:  # NoHome, a path a storage refuses...
        return ActionResult.notify(str(e), type="warning")
    set_here = [name for name, local in rows if local is not None]
    if len(set_here) == 1:
        return ActionResult.navigate(show_url(set_here[0], folder))
    with client, ui.dialog() as dialog, ui.card().classes("min-w-[36rem]").mark("st-paths-dialog"):
        ui.label(f"Select storage for {ctx.item.label}").classes("text-lg")
        _copy_row("In every storage", folder, "st-paths-storage")
        ui.separator()
        if not rows:
            ui.label("The org has no storages.").classes("opacity-70").mark("st-paths-none")
        for name, local in rows:  # each storage: its local folder, its toolbar (Show in Storage...)
            with ui.row().classes("items-center gap-2 no-wrap w-full").mark(f"st-paths-row-{name}"):
                ui.label(name).classes("w-32 shrink-0 opacity-70")
                if local is None:
                    ui.label("No local folder on this computer").classes("opacity-60").mark(f"st-paths-unset-{name}")
                else:
                    ui.label(local).classes("font-mono text-sm break-all").mark(f"st-paths-local-{name}-value")
                ui.space()
                ActionBar(path_toolbar, item=StorageItemRef(name, folder, True, local))
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat").mark("st-paths-close")
    dialog.on("hide", dialog.delete)
    dialog.open()
    return None
