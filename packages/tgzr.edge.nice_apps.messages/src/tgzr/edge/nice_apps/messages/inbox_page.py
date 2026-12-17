"""The Inbox page: the list on the left, the message on the right (resizable), a search box,
an advanced search, unread only, archived, grouped by category; read, file, archive, reply."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.messages import views
from tgzr.edge.nice_apps.messages.app import app, current_preferences, save_preferences, session, state
from tgzr.edge.nice_apps.messages.compose import compose
from tgzr.libs.nice.controls.mentions import Suggestion
from tgzr.libs.nice.controls.pydantic_ui import PydanticDialog
from tgzr.orgs.modules.messages import contract

MODULES = ["messages"]
PAGE_SIZE = 200


class Inbox:
    """One open Inbox page."""

    def __init__(self, selected: str | None = None, category: str | None = None) -> None:
        self.filter = contract.MessageFilter(category=category)
        self.rows: list[contract.DeliveryRow] = []
        self.categories: list[str] = []
        self.selected = selected
        self.error = ""
        self.seen = -1

    @property
    def current(self) -> contract.DeliveryRow | None:
        return next((r for r in self.rows if r.id == self.selected), None)

    # -- data ------------------------------------------------------------------------------

    def _load(self) -> tuple[list[contract.DeliveryRow], list[str]]:
        s = session()
        params = contract.InboxParams(filter=self.filter, limit=PAGE_SIZE)
        return s.q(contract.inbox, params), s.q(contract.categories, {})

    async def reload(self) -> None:
        self.seen = state.version
        try:
            self.rows, self.categories = await run.io_bound(self._load)
            self.error = ""
        except Exception as e:  # noqa: BLE001 - shown in the list
            self.error = str(e)
        self.message_list.refresh()
        self.message_view.refresh()

    async def follow(self) -> None:
        if state.version != self.seen:
            await self.reload()

    async def set_filter(self, **changes: Any) -> None:
        """From the toolbar's own fields: they show the value already (no rebuild while typing)."""
        self.filter = self.filter.model_copy(update=changes)
        self.summary.refresh()
        await self.reload()

    async def replace_filter(self, value: contract.MessageFilter) -> None:
        """Advanced search, Clear: the whole toolbar shows the new filter."""
        self.filter = value
        self.toolbar.refresh()
        await self.reload()

    # -- the page --------------------------------------------------------------------------

    async def build(self) -> None:
        with ui.column().classes("w-full h-[calc(100vh-7rem)] gap-2 no-wrap").mark("messages-inbox"):
            self.toolbar()
            with ui.splitter(value=36, limits=(20, 70)).classes("w-full grow") as splitter:
                splitter.mark("messages-splitter")
                with splitter.before, ui.scroll_area().classes("w-full h-full"):
                    self.message_list()
                with splitter.after, ui.scroll_area().classes("w-full h-full"):
                    with ui.column().classes("w-full px-4"):
                        self.message_view()
        await self.reload()
        ui.timer(0.5, self.follow)
        opened = self.current  # ?selected=<id>: from the mini inbox
        if opened is not None and not opened.read:
            await views.act(contract.mark_read, opened.id, quiet=True)

    @ui.refreshable_method
    def toolbar(self) -> None:
        f = self.filter
        preferences = current_preferences()
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.button("New", icon="edit", on_click=self.new_message).props("color=primary").mark("messages-new")
            search = ui.input(placeholder="Search", value=f.text).props("dense clearable debounce=400 outlined")
            search.classes("grow").mark("messages-search")
            with search.add_slot("prepend"):
                ui.icon("search")
            search.on_value_change(lambda e: self.set_filter(text=e.value or ""))
            ui.button(icon="tune", on_click=self.advanced).props("flat round").mark("messages-advanced").tooltip(
                "Advanced search"
            )
            ui.switch(
                "Unread only", value=f.unread_only, on_change=lambda e: self.set_filter(unread_only=e.value)
            ).mark("messages-unread-only")
            ui.switch(
                "Archived", value=f.include_archived, on_change=lambda e: self.set_filter(include_archived=e.value)
            ).mark("messages-show-archived")
            ui.switch("By category", value=preferences.group_by_category, on_change=lambda e: self.group(e.value)).mark(
                "messages-group"
            )
        self.summary()

    @ui.refreshable_method
    def summary(self) -> None:
        """The advanced search's fields in words, and Clear (the box and the switches too)."""
        active = self.describe_filter()
        if active:
            with ui.row().classes("items-center gap-1"):
                ui.label(f"Searching: {active}").classes("text-sm opacity-70").mark("messages-filter")
                ui.button("Clear", on_click=lambda: self.replace_filter(contract.MessageFilter())).props(
                    "flat dense size=sm"
                ).mark("messages-filter-clear")

    def describe_filter(self) -> str:
        f = self.filter
        parts = [
            f"{name} ~ {value!r}"
            for name, value in (("from", f.from_), ("subject", f.subject), ("body", f.body))
            if value
        ]
        if f.tags:
            parts.append("tags " + ", ".join(f.tags))
        if f.category is not None:
            parts.append(f"in {views.category_label(f.category)}")
        if f.entity_id:
            parts.append("about an entity")
        return "; ".join(parts)

    async def advanced(self) -> None:
        dialog = PydanticDialog(self.filter, title="Search messages", submit_label="Search")
        result = await dialog
        dialog.delete()
        if result is not None:
            await self.replace_filter(result)

    def group(self, on: bool) -> None:
        save_preferences(group_by_category=on)  # state.changed(): the list follows

    @ui.refreshable_method
    def message_list(self) -> None:
        if self.error:
            ui.label(f"The inbox cannot be read: {self.error}").classes("text-negative").mark("messages-error")
            return
        if not self.rows:
            ui.label("No message." if not self.describe_filter() else "No message found.").classes(
                "opacity-60 p-4"
            ).mark("messages-empty")
            return
        preferences = current_preferences()
        with ui.list().props("separator").classes("w-full").mark("messages-list"):
            if not preferences.group_by_category:
                for row in self.rows:
                    self.item(row, preferences)
                return
            groups: dict[str, list[contract.DeliveryRow]] = defaultdict(list)
            for row in self.rows:
                groups[row.category].append(row)
            for category in sorted(groups, key=lambda c: (c != "", c.lower())):
                rows = groups[category]
                unread = sum(1 for r in rows if not r.read)
                with (
                    ui.item()
                    .props("dense")
                    .classes("bg-grey-2 dark:bg-grey-9")
                    .mark(f"messages-group-{category or 'inbox'}")
                ):
                    with ui.item_section().props("avatar"):
                        views.category_icon(preferences, category)
                    with ui.item_section():
                        ui.item_label(views.category_label(category) + (f" ({unread})" if unread else "")).classes(
                            "font-bold"
                        )
                for row in rows:
                    self.item(row, preferences)

    def item(self, row: contract.DeliveryRow, preferences: Any) -> None:
        views.delivery_item(
            row, preferences, selected=row.id == self.selected, on_click=lambda _e=None, r=row: self.select(r)
        )

    async def select(self, row: contract.DeliveryRow) -> None:
        self.selected = row.id
        self.message_list.refresh()
        self.message_view.refresh()
        if not row.read:
            await views.act(contract.mark_read, row.id, quiet=True)

    @ui.refreshable_method
    def message_view(self) -> None:
        row = self.current
        if row is None:
            ui.label("Select a message.").classes("opacity-60 p-4").mark("messages-none")
            return
        preferences = current_preferences()
        with ui.column().classes("w-full gap-2 py-2").mark("messages-view"):
            ui.label(row.subject or views.ERASED).classes("text-xl").mark("messages-view-subject")
            with ui.row().classes("items-center gap-2 text-sm"):
                ui.label(f"From {row.sender_name}").mark("messages-view-from")
                ui.label(row.sent_at.astimezone().strftime("%Y-%m-%d %H:%M")).classes("opacity-60")
                with ui.row().classes("items-center gap-1"):
                    views.category_icon(preferences, row.category)
                    ui.label(views.category_label(row.category)).mark("messages-view-category")
                for tag in row.tags:
                    ui.chip(tag, icon="sell").props("dense outline").mark(f"messages-tag-{tag}")
                if row.entity_id:
                    views.entity_chip(row.entity_id)
            self.actions(row)
            ui.separator()
            views.body(row.body, row.body_format)

    def actions(self, row: contract.DeliveryRow) -> None:
        with ui.row().classes("items-center gap-1"):
            ui.button("Reply", icon="reply", on_click=lambda: self.reply(row)).props("flat dense").mark(
                "messages-reply"
            )
            if row.read:
                ui.button(
                    "Mark unread", icon="mark_email_unread", on_click=lambda: views.act(contract.mark_unread, row.id)
                ).props("flat dense").mark("messages-mark-unread")
            else:
                ui.button(
                    "Mark read", icon="mark_email_read", on_click=lambda: views.act(contract.mark_read, row.id)
                ).props("flat dense").mark("messages-mark-read")
            with ui.button("Category", icon="label").props("flat dense").mark("messages-category"):
                with ui.menu().mark("messages-category-menu"):
                    for category in ["", *self.categories]:
                        ui.menu_item(
                            views.category_label(category),
                            on_click=lambda _e=None, c=category: self.file(row, c),
                        ).mark(f"messages-file-{category or 'inbox'}")
                    ui.separator()
                    ui.menu_item("New category…", on_click=lambda: self.new_category(row)).mark("messages-file-new")
            if row.archived:
                ui.button("Unarchive", icon="unarchive", on_click=lambda: views.act(contract.unarchive, row.id)).props(
                    "flat dense"
                ).mark("messages-unarchive")
            else:
                ui.button("Archive", icon="archive", on_click=lambda: views.act(contract.archive, row.id)).props(
                    "flat dense"
                ).mark("messages-archive")

    async def file(self, row: contract.DeliveryRow, category: str) -> None:
        await views.act(contract.set_category, row.id, contract.SetCategory(category=category))

    async def new_category(self, row: contract.DeliveryRow) -> None:
        with ui.dialog() as dialog, ui.card():
            name = ui.input("Category").props("autofocus").mark("messages-new-category")
            name.on("keydown.enter", lambda: dialog.submit(name.value))
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                ui.button("File", on_click=lambda: dialog.submit(name.value)).mark("messages-new-category-ok")
        value = await dialog
        dialog.delete()
        if value and value.strip():
            await self.file(row, value.strip())

    async def reply(self, row: contract.DeliveryRow) -> None:
        subject = row.subject or ""
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        to = (
            [] if row.sender.startswith("service:") else [Suggestion("member", f"member:{row.sender}", row.sender_name)]
        )
        await compose(to, subject, in_reply_to=row.message_id)

    async def new_message(self) -> None:
        await compose()


@app.page("/", title="Inbox")
async def inbox_page(selected: str | None = None, category: str | None = None) -> None:
    """``?selected=<delivery id>``: open on that message (the mini inbox links here);
    ``?category=<name>``: that category only (``?category=`` : the uncategorized ones; the
    header's counts link here)."""
    if not await app.modules_available(MODULES):
        return
    await Inbox(selected, category).build()
