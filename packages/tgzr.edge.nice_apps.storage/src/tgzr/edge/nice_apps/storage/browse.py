"""The Browse page: a storage's folder, in the storage and on this computer together.

``/apps/storage/browse/<name>?path=<folder>``: the URL holds the folder, so a reload, Back and
a link open it again. Each item shows where it is with one icon (:data:`STATES`): in the
storage only, here only, and for a file on both sides its status since its last copy (in sync,
changed here, changed in the storage, both, never copied by tgzr). The folder's commands are in
its toolbar; each item's in its own (Pull, Push) and its menu: an ``ActionMenu`` of the
``storage.item_menu`` context, where this app's actions (Open, Details, Reveal in File Manager,
Copy the local path, Delete) and other apps' show alike (V3-D58). A pull or push that would
overwrite changed files asks first.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

from nicegui import background_tasks, ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.actions import ActionBar, ActionCtx, ActionMenu, ActionResult
from tgzr.edge.nice_client.host import HostUnavailable
from tgzr.edge.nice_client.runtime import io
from tgzr.libs.nice.controls.pydantic_ui import ColorField
from tgzr.libs.storage import Conflict, Details, InvalidPath, Item, Storage, StorageError
from tgzr.libs.storage.paths import child, local_path, parent, storage_path
from tgzr.orgs.modules.storage.contract import StorageItemRef, member_names

from .app import app, folder_menu, folder_toolbar, host, item_menu, missing_item_menu, missing_item_toolbar, state
from .core import storages_of

__all__ = ["STATES", "browse_url", "show_url"]

STATES = {  # Item.state -> icon, color, tooltip
    "storage": ("cloud", "grey-7", "In the storage only: pull it"),
    "local": ("cloud_off", "warning", "On this computer only: push it"),
    "both": ("cloud_queue", "grey-7", "In the storage and on this computer"),  # a folder
    "in_sync": ("cloud_done", "positive", "In sync since the last copy"),
    "changed_here": ("drive_folder_upload", "warning", "Changed on this computer: push it"),
    "changed_there": ("download_for_offline", "info", "Changed in the storage: pull it"),
    "conflict": ("sync_problem", "negative", "Changed on both sides since the last copy"),
    "unknown": ("help_outline", "grey-7", "On both sides, never copied by tgzr from here: see Details"),
}
MISSING = ("add_circle_outline", "warning", "Does not exist yet")  # an item asked for (?item=)
CONFLICTS_SHOWN = 12


def _when(value: Any) -> str:
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S") if value is not None else "?"


def browse_url(name: str, path: str = "", item: str = "") -> str:
    """The Browse page of storage ``name`` at folder ``path`` (which may not exist yet), showing
    ``item`` (a file name in it) even when it does not exist yet."""
    query = {k: v for k, v in (("path", path), ("item", item)) if v}
    url = f"/apps/storage/browse/{name}"
    return f"{url}?{urllib.parse.urlencode(query, safe='/')}" if query else url


# One open storage per browser client and storage: kept from folder to folder (an FTP storage
# stays connected), opened again when a definition or a grant changed, closed when the client goes.
_open: dict[tuple[str, str], tuple[int, Storage]] = {}


def _close(storage: Storage) -> None:
    background_tasks.create(io(storage.close), name="storage close")  # may wait on the network


def _forget(key: tuple[str, str]) -> None:
    cached = _open.pop(key, None)
    if cached is not None:
        _close(cached[1])


async def _storage(name: str) -> Storage | None:
    client = ui.context.client
    key = (client.id, name)
    cached = _open.get(key)
    if cached is not None and cached[0] == state.changes:
        return cached[1]
    changes = state.changes
    storage = await io(storages_of(app.context).storage, name)
    if storage is None:  # the client is stopping
        return None
    if cached is None:
        client.on_disconnect(partial(_forget, key))
    else:
        _close(cached[1])
    _open[key] = (changes, storage)
    return storage


def _size(item: Item) -> str:
    if item.is_dir:
        return ""
    return _size_of(item.entry.size if item.entry is not None else (item.local.stat().st_size if item.local else 0))


def _size_of(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _mtime(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _iso(text: str) -> datetime:
    return datetime.fromisoformat(text)


@app.page("/browse/{name}", title="Storage")
async def browse_page(name: str, path: str = "", item: str = "") -> None:
    with ui.column().classes("w-full gap-2"):
        await _browse(name, path, item)


# One operation at a time per page and storage (a pull, a push, a delete...).
_busy: set[tuple[str, str]] = set()


async def _run(name: str, what: str, call: Callable[[], Any], raising: tuple[type[Exception], ...] = ()) -> Any:
    """``call`` in a thread, alone on this page's storage; errors told (None), but for
    ``raising`` ones."""
    key = (ui.context.client.id, name)
    if key in _busy:
        ui.notify("Wait for the current operation to end", type="warning")
        return None
    _busy.add(key)
    try:
        return await io(call)
    except raising:
        raise
    except StorageError as e:
        ui.notify(f"{what}: {e}", type="negative", multi_line=True)
        return None
    finally:
        _busy.discard(key)


async def _overwrite(name: str, kind: str, refused: Conflict) -> bool:
    """Ask before a pull or push overwrites files changed on the other side."""
    where = "on this computer" if kind == "Pull" else f"in {name}"
    with _dialog() as dialog, ui.card().mark("st-conflict-dialog"):
        ui.label(f"{kind}: {len(refused.paths)} file(s) would be overwritten").classes("text-lg")
        ui.label(
            f"They changed {where} since their last copy, or were never copied by tgzr from here and "
            "differ. Nothing was copied yet."
        ).classes("text-sm opacity-70")
        with ui.column().classes("gap-0 font-mono text-sm"):
            for p in refused.paths[:CONFLICTS_SHOWN]:
                ui.label(p)
            if len(refused.paths) > CONFLICTS_SHOWN:
                ui.label(f"... and {len(refused.paths) - CONFLICTS_SHOWN} more")
        with ui.row():
            ui.button("Overwrite", color="negative", on_click=lambda: dialog.submit(True)).mark("st-conflict-overwrite")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    confirmed = bool(await dialog)
    dialog.delete()
    return confirmed


async def _transfer(storage: Storage, kind: str, item_path: str, show: Callable[[str], None]) -> list[str] | None:
    """Pull or push ``item_path``, asking before overwriting; ``show`` gets the progress text
    (from the page's loop). The files copied, or None."""
    text = {"value": ""}

    def on_progress(done: int, total: int, current: str) -> None:  # a worker thread
        text["value"] = f"{kind} {done}/{total} {current}".strip()

    method = storage.pull if kind == "Pull" else storage.push
    force = False
    files = None
    while True:
        with ui.context.client:
            timer = ui.timer(0.2, lambda: show(text["value"]))
        try:
            files = await _run(
                storage.name,
                f"{kind} {item_path or storage.name}",
                partial(method, item_path, force=force, on_progress=on_progress),
                raising=(Conflict,),
            )
        except Conflict as refused:
            files = None
            force = await _overwrite(storage.name, kind, refused)
        finally:
            timer.cancel()
            show("")
        if files is not None or not force:
            break
    return files


def _copied(storage: Storage, kind: str, files: list[str]) -> str:
    return f"{len(files)} file(s) copied to {'this computer' if kind == 'Pull' else storage.name}"


def _exists(storage: Storage, path: str) -> bool:
    """In the storage or on this computer (blocking: the storage is asked)."""
    return local_path(storage.local_root, path).exists() or storage.stat(path) is not None


def _folder_ref(storage: Storage, folder: str) -> StorageItemRef:
    """The browsed folder as an item: where it is (blocking: the storage is asked)."""
    here = local_path(storage.local_root, folder)
    in_storage = not folder or storage.stat(folder) is not None
    return StorageItemRef(storage.name, folder, True, str(here) if here.is_dir() else None, in_storage)


def _crumb_states(storage: Storage, folder: str) -> list[tuple[str, str, bool]]:
    """Each part of the folder: (name, path, exists). Blocking."""
    out, done = [], ""
    for part in [p for p in folder.split("/") if p]:
        done = child(done, part)
        out.append((part, done, _exists(storage, done)))
    return out


async def _browse(name: str, path: str, wanted: str) -> None:
    with ui.row().classes("items-center gap-2"):
        ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/apps/storage")).props("flat dense").tooltip(
            "Storages"
        )
        ui.label(name).classes("text-2xl")
    try:
        folder = storage_path(path)
        wanted_path = storage_path(child(folder, wanted)) if wanted else ""
        storage = await _storage(name)
    except StorageError as e:
        ui.label(str(e)).classes("text-negative").mark("st-browse-error")
        return
    if storage is None:
        return
    try:
        crumbs = await io(_crumb_states, storage, folder)
    except StorageError as e:
        ui.label(str(e)).classes("text-negative").mark("st-browse-error")
        return

    with ui.row().classes("items-center gap-2").mark("st-crumbs"):  # links: a new tab works too
        ui.link(name, browse_url(name)).mark("st-crumb-root")
        for part, done, exists in crumbs or []:
            ui.label("/").classes("opacity-50")
            link = ui.link(part, browse_url(name, done)).mark(f"st-crumb-{done}")
            if not exists:
                link.classes("text-warning").mark(f"st-crumb-missing-{done}")
                link.tooltip("Does not exist yet")

    toolbar = ui.row().classes("items-center gap-1 w-full").mark("st-toolbar")  # the folder's actions
    progress = ui.label("").classes("text-sm opacity-70").mark("st-progress")
    listing = ui.column().classes("w-full gap-0").mark("st-listing")

    async def transfer(kind: str, item_path: str) -> None:
        files = await _transfer(storage, kind, item_path, progress.set_text)
        if files is not None:
            ui.notify(_copied(storage, kind, files), type="positive")
            await show()

    def item_row(item: Item) -> None:
        icon, color, where = STATES[item.state]
        with ui.row().classes("items-center gap-2 w-full no-wrap").mark(f"st-entry-{item.path}"):
            ui.icon(icon, color=color).tooltip(where).mark(f"st-where-{item.state}-{item.path}")  # aligned
            ui.icon("folder" if item.is_dir else "description").classes("opacity-70")
            if item.is_dir:
                ui.link(item.name, browse_url(name, item.path)).mark(f"st-open-{item.path}")
            else:
                ui.label(item.name)
            ui.label(_size(item)).classes("text-sm opacity-60")
            ui.space()
            # The item's toolbar: always both buttons, disabled when there is nothing to copy (aligned).
            ui.button(icon="cloud_download", on_click=partial(transfer, "Pull", item.path)).props(
                "flat dense round"
            ).tooltip("Pull to this computer").mark(f"st-pull-{item.path}").set_enabled(item.entry is not None)
            ui.button(icon="cloud_upload", on_click=partial(transfer, "Push", item.path)).props(
                "flat dense round"
            ).tooltip("Push to the storage").mark(f"st-push-{item.path}").set_enabled(item.local is not None)
            ref = StorageItemRef(
                name, item.path, item.is_dir, str(item.local) if item.local else None, item.entry is not None
            )
            with ui.button(icon="more_vert").props("flat dense round").mark(f"st-menu-{item.path}"):
                ActionMenu(item_menu, item=ref)  # this app's actions and other apps' (V3-D58)

    def missing_row(item_path: str) -> None:
        """A file the page was asked to show that exists nowhere yet: its own toolbar and menu."""
        ref = StorageItemRef(name, item_path, False, None, False)
        with ui.row().classes("items-center gap-2 w-full no-wrap").mark(f"st-entry-{item_path}"):
            ui.icon(MISSING[0], color=MISSING[1]).tooltip(MISSING[2]).mark(f"st-where-missing-{item_path}")
            ui.icon("description").classes("opacity-70")
            ui.label(item_path.rsplit("/", 1)[-1]).classes("text-warning")
            ui.space()
            ActionBar(missing_item_toolbar, item=ref)
            with ui.button(icon="more_vert").props("flat dense round").mark(f"st-menu-{item_path}"):
                ActionMenu(missing_item_menu, item=ref)

    async def show() -> None:
        ref = await _run(name, "Folder", partial(_folder_ref, storage, folder))
        if ref is None:
            return
        toolbar.clear()
        with toolbar:
            ActionBar(folder_toolbar, item=ref)  # this app's actions and other apps' (V3-D58)
            with ui.button(icon="more_vert").props("flat dense round").mark("st-folder-menu"):
                ActionMenu(folder_menu, item=ref)
        missing = ref.local is None and not ref.in_storage
        items = [] if missing else await _run(name, "List", lambda: storage.browse(folder))
        listing.clear()
        if items is None:
            return
        with listing:
            if missing:
                ui.label("This folder does not exist yet").classes("text-warning").mark("st-missing-folder")
            elif not items:
                ui.label("Empty folder").classes("opacity-70").mark("st-empty")
            for i in items:
                item_row(i)
            if wanted_path and not any(i.path == wanted_path for i in items):
                missing_row(wanted_path)

    await show()


# -- This app's actions (V3-D58) ------------------------------------------------------------------
# Higher ``order`` first: this app's commands, then other apps' actions (order 100 by default),
# then Delete.

ITEM_MENU = ["storage.item_menu"]
FOLDER = ["storage.folder_toolbar"]
FOLDER_MENU = ["storage.folder_menu"]
MISSING_ITEM = ["storage.missing_item_toolbar"]


async def _reveal(target: Path) -> None:
    try:
        await io(host.get().reveal, target)
    except HostUnavailable as e:
        ui.notify(str(e), type="warning")


def _dialog() -> ui.dialog:
    """A dialog on the page itself: the menu that ran the action may be redrawn meanwhile."""
    with ui.context.client:
        return ui.dialog()


@app.action(
    "open_folder",
    title="Open",
    icon="folder_open",
    contexts=ITEM_MENU,
    item=StorageItemRef,
    when=lambda ctx: ctx.item.is_dir,
    order=1040,
)
async def open_folder(ctx: ActionCtx) -> ActionResult:
    return ActionResult.navigate(browse_url(ctx.item.storage, ctx.item.path))


@app.action(
    "details",
    title="Details",
    icon="info",
    contexts=ITEM_MENU,
    item=StorageItemRef,
    when=lambda ctx: not ctx.item.is_dir,
    order=1030,
    tooltip="Sizes, dates, the last copy and push, and whether both sides hold the same content",
)
async def details(ctx: ActionCtx) -> ActionResult | None:
    ref: StorageItemRef = ctx.item
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    try:
        d: Details = await io(storage.details, ref.path)
        pusher = "?"
        if d.stamp is not None and d.stamp.pushed_by:
            names = await io(storage.storages.session.query, member_names, {"ids": [d.stamp.pushed_by]})
            pusher = (names or {}).get(d.stamp.pushed_by, "a former member")
    except StorageError as e:
        return ActionResult.notify(f"Details: {e}", type="negative")
    rows: list[tuple[str, str]] = [("Path", d.path)]
    if d.status:
        rows.append(("Status", STATES[d.status][2].split(":", 1)[0]))
    if d.local is not None and d.local.is_file():
        st = d.local.stat()
        rows.append(("On this computer", f"{_size_of(st.st_size)}, changed {_when(_mtime(st.st_mtime))}"))
    if d.entry is not None and not d.entry.is_dir:
        rows.append(("In the storage", f"{_size_of(d.entry.size)}, changed {_when(d.entry.modified)}"))
    if d.recorded is not None:
        rows.append(("Last copy from here", f"{d.recorded.copied}, {_when(_iso(d.recorded.copied_at))}"))
    if d.stamp is not None:
        rows.append(("Last push", f"by {pusher}, {_when(d.stamp.pushed_at)}"))
        rows.append(("Content hash", d.stamp.hash))
    elif d.entry is not None and not d.entry.is_dir:
        rows.append(("Last push", "not by tgzr, or changed since by something else"))
    if d.same_content is not None:
        rows.append(("Content", "the same on both sides" if d.same_content else "different on each side"))
    with _dialog() as dialog, ui.card().mark("st-details-dialog"):
        ui.label(d.path.rsplit("/", 1)[-1]).classes("text-lg")
        with ui.grid(columns="auto 1fr").classes("gap-x-4 gap-y-1 text-sm"):
            for label, value in rows:
                ui.label(label).classes("opacity-70")
                ui.label(value).classes("break-all").mark(f"st-details-{label}")
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.on("hide", dialog.delete)
    dialog.open()
    return None


@app.action(
    "reveal_in_file_manager",
    title="Reveal in File Manager",
    icon="folder_open",
    contexts=ITEM_MENU + FOLDER,
    item=StorageItemRef,
    when=lambda ctx: ctx.item.local is not None,
    order=1020,
    tooltip="Show it in the file manager",
)
async def reveal_in_file_manager(ctx: ActionCtx) -> None:
    await _reveal(Path(ctx.item.local))


@app.action(
    "copy_local_path",
    title="Copy the local path",
    icon="content_copy",
    contexts=ITEM_MENU,
    item=StorageItemRef,
    order=1010,
    tooltip="Its path on this computer, where Pull puts it, even before it is there",
)
async def copy_local_path(ctx: ActionCtx) -> ActionResult | None:
    storage = await _storage(ctx.item.storage)
    if storage is None:
        return None
    target = local_path(storage.local_root, ctx.item.path)
    ui.clipboard.write(str(target))
    return ActionResult.notify(f"Copied {target}")


@app.action(
    "delete",
    title="Delete from the storage",
    icon="delete",
    contexts=ITEM_MENU + FOLDER_MENU,
    item=StorageItemRef,
    when=lambda ctx: ctx.item.in_storage and bool(ctx.item.path),
    order=-1000,  # last
    tooltip="The copy on this computer stays",
)
async def delete(ctx: ActionCtx) -> ActionResult | None:
    ref: StorageItemRef = ctx.item
    with _dialog() as dialog, ui.card():
        ui.label(f"Delete {ref.path} from {ref.storage}?" + (" With its content." if ref.is_dir else ""))
        ui.label("The copy on this computer stays.").classes("text-sm opacity-70")
        with ui.row():
            ui.button("Delete", color="negative", on_click=lambda: dialog.submit(True)).mark("st-del-confirm")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    confirmed = await dialog
    dialog.delete()
    if not confirmed:
        return None
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    try:
        await io(storage.delete, ref.path)
    except StorageError as e:
        return ActionResult.notify(f"Delete: {e}", type="negative")
    done = f"{ref.path} deleted from {ref.storage}"
    if ctx.context.full_name == FOLDER_MENU[0]:  # the folder shown: its parent now
        return ActionResult.navigate(browse_url(ref.storage, parent(ref.path)), notify=done)
    return ActionResult.refresh_page(notify=done)


# -- The folder's toolbar (``storage.folder_toolbar``) -------------------------------------------


def _missing(ref: StorageItemRef) -> bool:
    return ref.local is None and not ref.in_storage


@app.action("refresh", title="Refresh", icon="refresh", contexts=FOLDER, item=StorageItemRef, order=2000)
async def refresh(ctx: ActionCtx) -> ActionResult:
    return ActionResult.refresh_page()


async def _folder_transfer(ctx: ActionCtx, kind: str) -> ActionResult | None:
    ref: StorageItemRef = ctx.item
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    with ctx.progress(f"{kind} {ref.path or ref.storage}") as progress:
        files = await _transfer(storage, kind, ref.path, lambda text: progress.update(0, text))
    return None if files is None else ActionResult.refresh_page(notify=_copied(storage, kind, files))


@app.action(
    "pull",
    title="Pull",
    icon="cloud_download",
    contexts=FOLDER,
    item=StorageItemRef,
    when=lambda ctx: ctx.item.in_storage,
    order=1900,
    tooltip="Copy this folder from the storage to this computer",
)
async def pull(ctx: ActionCtx) -> ActionResult | None:
    return await _folder_transfer(ctx, "Pull")


@app.action(
    "push",
    title="Push",
    icon="cloud_upload",
    contexts=FOLDER,
    item=StorageItemRef,
    when=lambda ctx: ctx.item.local is not None,
    order=1890,
    tooltip="Copy this folder from this computer to the storage",
)
async def push(ctx: ActionCtx) -> ActionResult | None:
    return await _folder_transfer(ctx, "Push")


@app.action(
    "create_folder",
    title="Create Folder",
    icon="create_new_folder",
    contexts=FOLDER,
    item=StorageItemRef,
    when=lambda ctx: _missing(ctx.item),
    order=1880,
    tooltip="Create this folder on this computer (Push puts it in the storage)",
)
async def create_folder(ctx: ActionCtx) -> ActionResult | None:
    ref: StorageItemRef = ctx.item
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    target = local_path(storage.local_root, ref.path)
    try:
        await io(partial(target.mkdir, parents=True, exist_ok=True))
    except OSError as e:
        return ActionResult.notify(f"Create Folder: {e}", type="negative")
    return ActionResult.refresh_page(notify=f"Created {target}")


async def _new_entry(ctx: ActionCtx, is_folder: bool) -> ActionResult | None:
    """A folder or an empty file on this computer, in the folder shown (Push puts it in the
    storage)."""
    ref: StorageItemRef = ctx.item
    with _dialog() as dialog, ui.card():
        entry = ui.input("Folder name" if is_folder else "File name").mark("st-new-entry-name")
        with ui.row():
            ui.button("Create", on_click=lambda: dialog.submit(entry.value)).mark("st-new-entry-create")
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
    entry_name = ((await dialog) or "").strip()
    dialog.delete()
    if not entry_name:
        return None
    try:
        new_path = storage_path(child(ref.path, entry_name))
    except InvalidPath as e:
        return ActionResult.notify(str(e), type="warning")
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    target = local_path(storage.local_root, new_path)

    def create() -> None:
        if is_folder:
            target.mkdir(parents=True, exist_ok=False)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=False)

    try:
        await io(create)
    except FileExistsError:
        return ActionResult.notify(f"{entry_name} exists on this computer", type="warning")
    except OSError as e:
        return ActionResult.notify(f"Create: {e}", type="negative")
    return ActionResult.refresh_page(notify=f"Created {target}")


@app.action(
    "new_folder",
    title="New folder",
    icon="create_new_folder",
    contexts=FOLDER_MENU,
    item=StorageItemRef,
    when=lambda ctx: not _missing(ctx.item),
    order=1800,
    tooltip="A folder on this computer, in this folder (Push puts it in the storage)",
)
async def new_folder(ctx: ActionCtx) -> ActionResult | None:
    return await _new_entry(ctx, True)


@app.action(
    "new_file",
    title="New file",
    icon="note_add",
    contexts=FOLDER_MENU,
    item=StorageItemRef,
    when=lambda ctx: not _missing(ctx.item),
    order=1790,
    tooltip="An empty file on this computer, in this folder (Push puts it in the storage)",
)
async def new_file(ctx: ActionCtx) -> ActionResult | None:
    return await _new_entry(ctx, False)


# -- A missing item's toolbar (``storage.missing_item_toolbar``) ----------------------------------


@app.action(
    "create_empty_file",
    title="Create empty file",
    icon="note_add",
    contexts=MISSING_ITEM,
    item=StorageItemRef,
    order=1000,
    tooltip="Create it, empty, on this computer (its folders too; Push puts it in the storage)",
)
async def create_empty_file(ctx: ActionCtx) -> ActionResult | None:
    ref: StorageItemRef = ctx.item
    storage = await _storage(ref.storage)
    if storage is None:
        return None
    target = local_path(storage.local_root, ref.path)

    def create() -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=False)

    try:
        await io(create)
    except OSError as e:
        return ActionResult.notify(f"Create empty file: {e}", type="negative")
    return ActionResult.refresh_page(notify=f"Created {target}")


# -- A storage's row in Browse Files (``storage.path_toolbar``) ----------------------------


@app.action(
    "show_in_storage",
    title="Show in Storage",
    icon="cloud_sync",
    contexts=["storage.path_toolbar"],
    item=StorageItemRef,
    order=1000,
    tooltip="Open this storage's browser there, even if it does not exist yet",
)
async def show_in_storage(ctx: ActionCtx) -> ActionResult:
    return ActionResult.navigate(show_url(ctx.item.storage, ctx.item.path))


def show_url(storage: str, path: str) -> str:
    """The Browse page showing ``path``, which may not exist yet: a path with an extension is a
    file (its folder, showing it), else a folder (itself)."""
    name = path.rsplit("/", 1)[-1]
    if PurePosixPath(name).suffix:
        return browse_url(storage, parent(path), name)
    return browse_url(storage, path)


# -- The folder tile (a widget, offered in the folder's menu: Add to Home Screen) ------------------


class FolderTile(BaseModel):
    storage: str = Field(default="", description="The storage (its name)")
    path: str = Field(default="", description="A folder in it (empty: its root)")
    color: Annotated[str, ColorField.Options()] = Field(
        default="", description="The icon's color (CSS); empty: the theme's"
    )


@app.widget(
    "folder",
    title="Storage folder",
    icon="folder_special",
    description="Opens a folder of a storage in the Storage app.",
    options=FolderTile,
    item=StorageItemRef,
    offered_in=["storage.folder_menu"],
    options_for=lambda ref: FolderTile(storage=ref.storage, path=ref.path),
)
def folder_tile(options: FolderTile) -> None:
    if not options.storage:
        with ui.column().classes("w-full h-full items-center justify-center gap-1 opacity-60").mark("st-tile-unset"):
            ui.icon("folder_off").classes("text-3xl")
            ui.label("Choose a storage in this tile's options").classes("text-xs text-center")
        return
    name = options.path.rsplit("/", 1)[-1] if options.path else options.storage
    target = browse_url(options.storage, options.path)
    with (
        ui.link(target=target)
        .classes("no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1")
        .mark(f"st-tile-{options.storage}-{options.path}")
    ):
        icon = ui.icon("folder").classes("text-4xl")
        if options.color:
            icon.style(f"color: {options.color}")
        ui.label(name).classes("text-sm text-center leading-tight break-all")
        if options.path:
            ui.label(options.storage).classes("text-xs opacity-60")
        ui.tooltip(f"{options.storage}: {options.path or '/'}")
