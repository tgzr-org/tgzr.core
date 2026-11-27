"""The Outbox page: what you sent, read-only; per recipient, delivered and first read (V3-D45)."""

from __future__ import annotations

from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.messages import views
from tgzr.edge.nice_apps.messages.app import app, session, state
from tgzr.edge.nice_apps.messages.inbox_page import MODULES, PAGE_SIZE
from tgzr.orgs.modules.messages import contract


class Outbox:
    def __init__(self) -> None:
        self.text = ""
        self.rows: list[contract.SentRow] = []
        self.selected: contract.SentRow | None = None  # with its receipts
        self.error = ""
        self.seen = -1

    def _load(self) -> list[contract.SentRow]:
        params = contract.OutboxParams(filter=contract.MessageFilter(text=self.text), limit=PAGE_SIZE)
        return session().q(contract.outbox, params)

    async def reload(self) -> None:
        self.seen = state.version
        try:
            self.rows = await run.io_bound(self._load)
            self.error = ""
        except Exception as e:  # noqa: BLE001 - shown in the list
            self.error = str(e)
        self.message_list.refresh()
        if self.selected is not None:
            await self.select(self.selected.id)  # newer receipts

    async def follow(self) -> None:
        if state.version != self.seen:
            await self.reload()

    async def search(self, text: str) -> None:
        self.text = text
        await self.reload()

    async def build(self) -> None:
        with ui.column().classes("w-full h-[calc(100vh-7rem)] gap-2 no-wrap").mark("messages-outbox"):
            search = ui.input(placeholder="Search what you sent").props("dense clearable debounce=400 outlined")
            search.classes("w-full").mark("messages-outbox-search")
            with search.add_slot("prepend"):
                ui.icon("search")
            search.on_value_change(lambda e: self.search(e.value or ""))
            with ui.splitter(value=36, limits=(20, 70)).classes("w-full grow") as splitter:
                with splitter.before, ui.scroll_area().classes("w-full h-full"):
                    self.message_list()
                with splitter.after, ui.scroll_area().classes("w-full h-full"):
                    with ui.column().classes("w-full px-4"):
                        self.message_view()
        await self.reload()
        # Receipts change on the recipients' side: their events are not the sender's to see,
        # so the page asks again from time to time while it is open.
        ui.timer(0.5, self.follow)
        ui.timer(15.0, self.reload)

    @ui.refreshable_method
    def message_list(self) -> None:
        if self.error:
            ui.label(f"The outbox cannot be read: {self.error}").classes("text-negative").mark("messages-error")
            return
        if not self.rows:
            ui.label("Nothing sent." if not self.text else "No message found.").classes("opacity-60 p-4").mark(
                "messages-empty"
            )
            return
        with ui.list().props("separator").classes("w-full").mark("messages-sent-list"):
            for row in self.rows:
                active = self.selected is not None and self.selected.id == row.id
                item = ui.item(on_click=lambda _e=None, r=row: self.select(r.id)).props(
                    "clickable" + (" active" if active else "")
                )
                with item.mark(f"messages-sent-{row.id}"):
                    with ui.item_section():
                        ui.item_label("To " + ", ".join(row.to_names)).props("lines=1")
                        ui.item_label(row.subject or views.ERASED).props("caption lines=1")
                    with ui.item_section().props("side top"):
                        ui.item_label(views.when(row.sent_at)).props("caption")

    async def select(self, message_id: str) -> None:
        try:
            self.selected = await run.io_bound(lambda: session().q(contract.sent, {"id": message_id}))
        except Exception as e:  # noqa: BLE001
            ui.notify(f"Cannot open the message: {e}", type="negative")
            self.selected = None
        self.message_list.refresh()
        self.message_view.refresh()

    @ui.refreshable_method
    def message_view(self) -> None:
        row = self.selected
        if row is None:
            ui.label("Select a message.").classes("opacity-60 p-4").mark("messages-none")
            return
        with ui.column().classes("w-full gap-2 py-2").mark("messages-sent-view"):
            ui.label(row.subject or views.ERASED).classes("text-xl")
            with ui.row().classes("items-center gap-2 text-sm"):
                ui.label("To " + ", ".join(row.to_names))
                ui.label(row.sent_at.astimezone().strftime("%Y-%m-%d %H:%M")).classes("opacity-60")
                for tag in row.tags:
                    ui.chip(tag, icon="sell").props("dense outline")
                if row.entity_id:
                    views.entity_chip(row.entity_id)
            receipts(row.receipts)
            ui.separator()
            views.body(row.body, row.body_format)


def receipts(rows: list[contract.Receipt]) -> None:
    read = sum(1 for r in rows if r.first_read_at)
    with ui.expansion(f"Read by {read} of {len(rows)}", icon="done_all").classes("w-full").mark("messages-receipts"):
        columns: list[dict[str, Any]] = [
            {"name": "name", "label": "Recipient", "field": "name", "align": "left"},
            {"name": "delivered", "label": "Delivered", "field": "delivered", "align": "left"},
            {"name": "read", "label": "First read", "field": "read", "align": "left"},
        ]
        ui.table(
            columns=columns,
            rows=[
                {
                    "name": r.name,
                    "delivered": r.delivered_at.astimezone().strftime("%Y-%m-%d %H:%M"),
                    "read": r.first_read_at.astimezone().strftime("%Y-%m-%d %H:%M") if r.first_read_at else "not yet",
                }
                for r in rows
            ],
            row_key="name",
        ).props("dense flat").classes("w-full").mark("messages-receipts-table")


@app.page("/outbox", title="Outbox")
async def outbox_page() -> None:
    if not await app.modules_available(MODULES):
        return
    await Outbox().build()
