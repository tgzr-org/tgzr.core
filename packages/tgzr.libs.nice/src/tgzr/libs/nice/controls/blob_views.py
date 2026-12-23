"""The Blobs pages' content (read-only), shared by the org's admin UI and the Manage app.

:func:`blobs_view` draws what the ``org.blob_store`` and ``org.blob_links`` queries answer,
given as plain dicts (``model_dump(mode="json")``) by two loaders the page provides; a loader
returns None when it failed (the page has shown why).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from nicegui import ui

__all__ = ["blobs_view", "human_size"]

PAGE_SIZE = 50

StoreLoader = Callable[[], Awaitable[dict[str, Any] | None]]
LinksLoader = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


def human_size(n: int | None) -> str:
    if n is None:
        return "?"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"  # not reached


async def blobs_view(load_store: StoreLoader, load_links: LinksLoader) -> None:
    """The store (settings, reachable now or why not), totals per purpose, and the links."""
    state: dict[str, Any] = {"text": "", "purpose": "", "offset": 0}

    @ui.refreshable
    async def store_view() -> None:
        info = await load_store()
        if info is None:
            return
        state["purposes"] = [p["purpose"] for p in info.get("purposes", [])]
        if info["backend"] == "none":
            ui.label(
                "Blobs are off in this org. Its administrator turns them on with BLOB_STORE=local or s3 "
                "(deployment guide, §4)."
            ).classes("opacity-70").mark("blobs-off")
            return
        with ui.card().classes("w-full").mark("blob-store"):
            with ui.row().classes("items-center gap-3"):
                ui.label(f"Store: {info['backend']}").classes("text-lg font-medium").mark("blob-backend")
                if info["reachable"]:
                    ui.badge("reachable", color="positive").mark("blob-reachable")
                else:
                    ui.badge("unreachable", color="negative").mark("blob-unreachable")
                ui.button("Check again", icon="refresh", on_click=store_view.refresh).props("flat dense").mark(
                    "blob-check"
                )
            if info.get("error"):
                ui.label(info["error"]).classes("text-negative").mark("blob-error")
            with ui.grid(columns=2).classes("gap-x-6 gap-y-0"):
                for k, v in {**info.get("settings", {}), "largest blob": human_size(info["max_blob_bytes"])}.items():
                    ui.label(k).classes("opacity-70")
                    ui.label(v).classes("font-mono").mark(f"blob-setting-{k}")
            ui.label(f"{info['blobs']} linked blobs, {human_size(info['bytes'])}, in {info['links']} links").mark(
                "blob-totals"
            )
        purposes = info.get("purposes", [])
        if purposes:
            ui.label("Purposes").classes("text-lg mt-2")
            rows = [
                {
                    "purpose": p["purpose"] + ("" if p["declared"] else " (module not installed)"),
                    "write": p["write"],
                    "read": p["read"],
                    "links": p["links"],
                    "blobs": p["blobs"],
                    "size": human_size(p["bytes"])
                    + (f" (+{p['unknown_sizes']} unknown)" if p["unknown_sizes"] else ""),
                }
                for p in purposes
            ]
            cols = ["purpose", "write", "read", "links", "blobs", "size"]
            ui.table(
                columns=[{"name": c, "label": c.capitalize(), "field": c, "align": "left"} for c in cols],
                rows=rows,
                row_key="purpose",
            ).classes("w-full").props("dense flat").mark("blob-purposes")
        filters.refresh()
        await links_view.refresh()

    @ui.refreshable
    def filters() -> None:
        with ui.row().classes("items-end gap-2 mt-2"):
            text = ui.input("Search", placeholder="start of a sha256, or an object", value=state["text"])
            text.classes("w-80").props("clearable dense").mark("blob-search")
            options = {"": "All purposes", **{p: p for p in state.get("purposes", [])}}
            purpose = ui.select(options, value=state["purpose"] if state["purpose"] in options else "", label="Purpose")
            purpose.classes("w-64").props("dense").mark("blob-purpose-filter")

            async def apply(_e: Any = None) -> None:
                state.update(text=(text.value or "").strip(), purpose=purpose.value or "", offset=0)
                await links_view.refresh()

            text.on("keydown.enter", apply)
            text.on("clear", apply)
            purpose.on_value_change(apply)
            ui.button("Search", icon="search", on_click=apply).props("flat dense").mark("blob-search-go")

    @ui.refreshable
    async def links_view() -> None:
        params = {"text": state["text"], "purpose": state["purpose"], "offset": state["offset"], "limit": PAGE_SIZE}
        page = await load_links(params)
        if page is None:
            return
        total, rows = page["total"], page["rows"]
        if not rows:
            ui.label("No links match." if state["text"] or state["purpose"] else "No blob is linked yet.").classes(
                "opacity-70"
            ).mark("blob-links-none")
            return
        cols = [
            ("sha256", "Blob"),
            ("purpose", "Purpose"),
            ("object", "Object"),
            ("uploader", "Uploaded by"),
            ("created_at", "Date"),
            ("size", "Size"),
            ("content_type", "Type"),
        ]
        table_rows = [
            {
                "key": f"{r['sha256']}|{r['purpose']}|{r['object']}",
                "sha": r["sha256"],
                "sha256": r["sha256"][:12] + "…",
                "purpose": r["purpose"],
                "object": r["object"],
                "uploader": r.get("uploader_name") or r["uploader"],
                "created_at": str(r["created_at"])[:16].replace("T", " "),
                "size": human_size(r.get("size")),
                "content_type": r.get("content_type") or "?",
            }
            for r in rows
        ]
        table = ui.table(
            columns=[{"name": c, "label": label, "field": c, "align": "left"} for c, label in cols],
            rows=table_rows,
            row_key="key",
        )
        table.classes("w-full").props("dense flat").mark("blob-links")
        table.add_slot(
            "body-cell-sha256",
            r"""<q-td :props="props"><span class="font-mono cursor-pointer" :title="props.row.sha + ' (click to copy)'"
                @click="() => $parent.$emit('copy', props.row.sha)">{{ props.value }}</span></q-td>""",
        )

        def copy(e: Any) -> None:
            ui.clipboard.write(e.args)
            ui.notify("Copied the blob's sha256")

        table.on("copy", copy)
        first, last = state["offset"] + 1, state["offset"] + len(rows)
        with ui.row().classes("items-center gap-2"):

            async def move(delta: int) -> None:
                state["offset"] = max(0, state["offset"] + delta)
                await links_view.refresh()

            prev_button = ui.button(icon="chevron_left", on_click=lambda: move(-PAGE_SIZE)).props("flat dense round")
            prev_button.mark("blob-links-prev")
            prev_button.set_enabled(state["offset"] > 0)
            ui.label(f"{first}–{last} of {total}").mark("blob-links-range")
            next_button = ui.button(icon="chevron_right", on_click=lambda: move(PAGE_SIZE)).props("flat dense round")
            next_button.mark("blob-links-next")
            next_button.set_enabled(last < total)

    await store_view()
    ui.label("Links").classes("text-lg mt-2")
    filters()
    await links_view()
