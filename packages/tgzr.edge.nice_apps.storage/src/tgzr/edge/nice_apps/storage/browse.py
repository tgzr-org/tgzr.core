"""The Browse page: a storage's folder, in the storage and on this computer together.

``/apps/storage/browse/<name>?path=<folder>``: the URL holds the folder, so a reload, Back and
a link open it again. Each item shows where it is with one icon (:data:`STATES`): in the
storage only, here only, and for a file on both sides its status since its last copy (in sync,
changed here, changed in the storage, both, never copied by tgzr). The folder's actions are in
its toolbar; each item's in its own (Pull, Push) and its menu (Details, Show, Copy the local path, Delete). A pull or
push that would overwrite changed files asks first.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from nicegui import background_tasks, ui
from tgzr.edge.nice_client.host import HostUnavailable
from tgzr.edge.nice_client.runtime import io
from tgzr.libs.storage import Conflict, Details, InvalidPath, Item, Storage, StorageError
from tgzr.libs.storage.paths import child, local_path, parent, storage_path
from tgzr.orgs.modules.storage.contract import member_names

from .app import app, host, state
from .core import storages_of

__all__ = ["STATES", "browse_url"]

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
CONFLICTS_SHOWN = 12


def _when(value: Any) -> str:
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S") if value is not None else "?"


def browse_url(name: str, path: str = "") -> str:
    """The Browse page of storage ``name`` at folder ``path``."""
    url = f"/apps/storage/browse/{name}"
    return f"{url}?path={urllib.parse.quote(path, safe='/')}" if path else url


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


def _menu_item(text: str, icon: str, on_click: Callable[[], Any], marker: str) -> None:
    with ui.menu_item(on_click=on_click).mark(marker), ui.row().classes("items-center gap-3 no-wrap"):
        ui.icon(icon).classes("opacity-70")
        ui.label(text)


@app.page("/browse/{name}", title="Storage")
async def browse_page(name: str, path: str = "") -> None:
    with ui.column().classes("w-full gap-2"):
        await _browse(name, path)


async def _browse(name: str, path: str) -> None:
    with ui.row().classes("items-center gap-2"):
        ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/apps/storage")).props("flat dense").tooltip(
            "Storages"
        )
        ui.label(name).classes("text-2xl")
    try:
        folder = storage_path(path)
        storage = await _storage(name)
    except StorageError as e:
        ui.label(str(e)).classes("text-negative").mark("st-browse-error")
        return
    if storage is None:
        return
    busy = {"on": False}

    def go(to: str) -> None:
        ui.navigate.to(browse_url(name, to))

    async def run(what: str, call: Callable[[], Any], raising: tuple[type[Exception], ...] = ()) -> Any:
        """One operation at a time on the storage, in a thread; errors told (None), but for
        ``raising`` ones."""
        if busy["on"]:
            ui.notify("Wait for the current operation to end", type="warning")
            return None
        busy["on"] = True
        try:
            return await io(call)
        except raising:
            raise
        except StorageError as e:
            ui.notify(f"{what}: {e}", type="negative", multi_line=True)
            return None
        finally:
            busy["on"] = False

    async def overwrite(kind: str, refused: Conflict) -> bool:
        """Ask before a pull or push overwrites files changed on the other side."""
        where = "on this computer" if kind == "Pull" else f"in {name}"
        with ui.dialog() as dialog, ui.card().mark("st-conflict-dialog"):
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
                ui.button("Overwrite", color="negative", on_click=lambda: dialog.submit(True)).mark(
                    "st-conflict-overwrite"
                )
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
        confirmed = bool(await dialog)
        dialog.delete()
        return confirmed

    async def transfer(kind: str, item_path: str) -> None:
        text = {"value": ""}

        def on_progress(done: int, total: int, current: str) -> None:
            text["value"] = f"{kind} {done}/{total} {current}".strip()

        method = storage.pull if kind == "Pull" else storage.push
        force = False
        while True:
            timer = ui.timer(0.2, lambda: progress.set_text(text["value"]))
            try:
                files = await run(
                    f"{kind} {item_path or name}",
                    partial(method, item_path, force=force, on_progress=on_progress),
                    raising=(Conflict,),
                )
            except Conflict as refused:
                files = None
                force = await overwrite(kind, refused)
            finally:
                timer.cancel()
                progress.set_text("")
            if files is not None or not force:
                break
        if files is not None:
            target = "this computer" if kind == "Pull" else name
            ui.notify(f"{len(files)} file(s) copied to {target}", type="positive")
            await show()

    async def details(item_path: str) -> None:
        d: Details | None = await run("Details", partial(storage.details, item_path))
        if d is None:
            return
        pusher = "?"
        if d.stamp is not None and d.stamp.pushed_by:
            names = await run(
                "Names", partial(storage.storages.session.query, member_names, {"ids": [d.stamp.pushed_by]})
            )
            pusher = (names or {}).get(d.stamp.pushed_by, "a former member")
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
        with ui.dialog() as dialog, ui.card().mark("st-details-dialog"):
            ui.label(d.path.rsplit("/", 1)[-1]).classes("text-lg")
            with ui.grid(columns="auto 1fr").classes("gap-x-4 gap-y-1 text-sm"):
                for label, value in rows:
                    ui.label(label).classes("opacity-70")
                    ui.label(value).classes("break-all").mark(f"st-details-{label}")
            ui.button("Close", on_click=dialog.close).props("flat")
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def remove(item_path: str, is_dir: bool) -> None:
        with ui.dialog() as dialog, ui.card():
            ui.label(f"Delete {item_path} from {name}?" + (" With its content." if is_dir else ""))
            ui.label("The copy on this computer stays.").classes("text-sm opacity-70")
            with ui.row():
                ui.button("Delete", color="negative", on_click=lambda: dialog.submit(True)).mark("st-del-confirm")
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
        confirmed = await dialog
        dialog.delete()  # before show(), which clears the listing holding it
        if not confirmed or not await run("Delete", lambda: storage.delete(item_path) or True):
            return
        if item_path == folder:
            go(parent(folder))
        else:
            await show()

    async def new(is_folder: bool) -> None:
        with ui.dialog() as dialog, ui.card():
            entry = ui.input("Folder name" if is_folder else "File name").mark("st-new-entry-name")
            with ui.row():
                ui.button("Create", on_click=lambda: dialog.submit(entry.value)).mark("st-new-entry-create")
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
        entry_name = ((await dialog) or "").strip()
        dialog.delete()
        if not entry_name:
            return
        try:
            new_path = storage_path(child(folder, entry_name))
        except InvalidPath as e:
            ui.notify(str(e), type="warning")
            return
        if await run("Create", lambda: storage.create(new_path, folder=is_folder) or True):
            await show()

    async def show_here(target: Path) -> None:
        """Show a local file or folder in the file manager (Host.reveal)."""
        try:
            await io(host.get().reveal, target)
        except HostUnavailable as e:
            ui.notify(str(e), type="warning")

    def copy_path(target: Path) -> None:
        """The item's path on this computer, where Pull puts it, even before it is there."""
        ui.clipboard.write(str(target))
        ui.notify(f"Copied {target}")

    async def show_local_folder() -> None:
        here = local_path(storage.local_root, folder)
        await show_here(here if here.exists() else storage.local_root)

    with ui.row().classes("items-center gap-2").mark("st-crumbs"):  # links: a new tab works too
        ui.link(name, browse_url(name)).mark("st-crumb-root")
        done = ""
        for part in [p for p in folder.split("/") if p]:
            done = child(done, part)
            ui.label("/").classes("opacity-50")
            ui.link(part, browse_url(name, done))

    with ui.row().classes("items-center gap-1 w-full").mark("st-toolbar"):  # the folder's actions
        ui.button(icon="refresh", on_click=lambda: show()).props("flat dense").tooltip("Refresh").mark("st-refresh")
        ui.button("Pull", icon="cloud_download", on_click=partial(transfer, "Pull", folder)).props(
            "flat dense"
        ).tooltip("Copy this folder from the storage to this computer").mark("st-pull-here")
        ui.button("Push", icon="cloud_upload", on_click=partial(transfer, "Push", folder)).props("flat dense").tooltip(
            "Copy this folder from this computer to the storage"
        ).mark("st-push-here")
        ui.button("New folder", icon="create_new_folder", on_click=partial(new, True)).props("flat dense").mark(
            "st-new-folder"
        )
        ui.button("New file", icon="note_add", on_click=partial(new, False)).props("flat dense").mark("st-new-file")
        ui.button(icon="folder_open", on_click=show_local_folder).props("flat dense").tooltip(
            f"Show on this computer ({local_path(storage.local_root, folder)})"
        ).mark("st-open-local")
        if folder:
            ui.button(icon="delete", on_click=partial(remove, folder, True)).props("flat dense").tooltip(
                "Delete this folder from the storage"
            ).mark("st-delete-here")
    progress = ui.label("").classes("text-sm opacity-70").mark("st-progress")
    listing = ui.column().classes("w-full gap-0").mark("st-listing")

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
            with ui.button(icon="more_vert").props("flat dense round").mark(f"st-menu-{item.path}"), ui.menu():
                if item.is_dir:
                    _menu_item("Open", "folder_open", partial(go, item.path), f"st-menu-open-{item.path}")
                else:
                    _menu_item("Details", "info", partial(details, item.path), f"st-details-{item.path}")
                if item.local is not None:
                    _menu_item(
                        "Show on this computer",
                        "folder_open" if item.is_dir else "description",
                        partial(show_here, item.local),
                        f"st-show-here-{item.path}",
                    )
                _menu_item(
                    "Copy the local path",
                    "content_copy",
                    partial(copy_path, local_path(storage.local_root, item.path)),
                    f"st-copy-path-{item.path}",
                )
                if item.entry is not None:
                    ui.separator()
                    _menu_item(
                        "Delete from the storage",
                        "delete",
                        partial(remove, item.path, item.is_dir),
                        f"st-del-{item.path}",
                    )

    async def show() -> None:
        items = await run("List", lambda: storage.browse(folder))
        listing.clear()
        if items is None:
            return
        with listing:
            if not items:
                ui.label("Empty folder").classes("opacity-70").mark("st-empty")
            for item in items:
                item_row(item)

    await show()
