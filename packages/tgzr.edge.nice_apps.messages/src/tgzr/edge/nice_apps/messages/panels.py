"""The unread widget (one category, or all) and the mini inbox in the right drawer."""

from __future__ import annotations

from urllib.parse import urlencode

from nicegui import run, ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.messages import views
from tgzr.edge.nice_apps.messages.app import app, current_preferences, session, state, unread
from tgzr.edge.nice_apps.messages.model import CategoryStyle
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.orgs.modules.messages import contract


class UnreadOptions(BaseModel):
    category: str | None = Field(
        default=None, description="Count this category only ('' : the uncategorized ones); empty: all"
    )


@app.widget(
    "unread",
    title="Unread messages",
    icon="mark_email_unread",
    description="How many messages you have not read (all, or one category). Click: the inbox.",
    size=(1, 1),
    max_size=(2, 2),
    options=UnreadOptions,
)
def unread_widget(options: UnreadOptions) -> None:
    category = options.category
    label = "Unread" if category is None else views.category_label(category)
    root = ui.link(target=app.url("/")).classes("no-underline text-inherit w-full h-full")
    with root, ui.column().classes("w-full h-full items-center justify-center gap-0").mark("messages-unread-widget"):
        with ui.row().classes("items-center gap-2 no-wrap"):
            icon = ui.icon("mail") if category is None else views.category_icon(current_preferences(), category)
            icon.classes("text-3xl")
            count = ui.label().classes("text-3xl font-bold").mark("messages-unread-count")
        ui.label(label).classes("text-sm opacity-70")
    error = ui.icon("error", color="negative").classes("absolute top-1 right-1")
    count.bind_text_from(state, "version", backward=lambda _v: str(unread(category)))
    error.bind_visibility_from(state, "error", backward=bool)
    with error:
        ui.tooltip().bind_text_from(state, "error")


def header_url(category: str) -> str:
    return app.url("/?" + urlencode({"category": category}))


@app.header
def header_counts(shown: NiceApp, path: str) -> None:
    """The unread count of each category the user put in the header (Preferences), on every page;
    a click opens the inbox on that category. Follows the preferences and the counts live."""

    def wanted() -> list[tuple[str, CategoryStyle]]:
        preferences = current_preferences()
        return sorted(((c, st) for c, st in preferences.categories.items() if st.in_header), key=lambda x: x[0].lower())

    shown_now = wanted()

    @ui.refreshable
    def chips() -> None:
        preferences = current_preferences()
        for category, _style in shown_now:
            label = views.category_label(category)
            mark = category or "inbox"
            with ui.link(target=header_url(category)).classes("no-underline").mark(f"messages-header-{mark}"):
                chip = ui.chip(color="white").props("dense")
                with chip:
                    views.category_icon(preferences, category).classes("q-mr-xs")
                    ui.label().mark(f"messages-header-count-{mark}").bind_text_from(
                        state, "version", backward=lambda _v, c=category: str(unread(c))
                    )
                chip.tooltip(f"Unread in {label}")

    seen = state.version

    def follow() -> None:  # the preferences changed (here, or on another machine): state.version moved
        nonlocal shown_now, seen
        if state.version == seen:
            return
        seen = state.version
        now = wanted()
        if now != shown_now:
            shown_now = now
            chips.refresh()

    with ui.row().classes("items-center gap-1 no-wrap").mark("messages-header"):
        chips()
    ui.timer(0.5, follow)


@app.right_panel
def mini_inbox(tab: ui.tab, shown: NiceApp, path: str) -> None:
    """The right drawer's tab: the messages matching the saved search (Preferences), newest first."""
    with tab:
        ui.badge(color="primary").mark("messages-tab-badge").bind_text_from(
            state, "version", backward=lambda _v: str(unread()) if unread() else ""
        ).bind_visibility_from(state, "version", backward=lambda _v: unread() > 0)

    seen = -1
    rows: list[contract.DeliveryRow] = []
    error = ""

    def load() -> list[contract.DeliveryRow]:
        preferences = current_preferences()
        params = contract.InboxParams(filter=preferences.mini_inbox, limit=preferences.mini_inbox_size)
        return session().q(contract.inbox, params)

    @ui.refreshable
    def content() -> None:
        if error:
            ui.label(error).classes("text-negative text-sm")
            return
        if not rows:
            ui.label("Nothing here.").classes("opacity-60").mark("messages-mini-empty")
            return
        preferences = current_preferences()
        with ui.list().props("dense separator").classes("w-full").mark("messages-mini"):
            for row in rows:
                views.delivery_item(
                    row,
                    preferences,
                    on_click=lambda _e=None, r=row: ui.navigate.to(app.url(f"/?selected={r.id}")),
                    marker="messages-mini-row",
                )

    async def follow() -> None:
        nonlocal seen, rows, error
        if state.version == seen:
            return
        seen = state.version
        try:
            rows, error = await run.io_bound(load), ""
        except Exception as e:  # noqa: BLE001
            rows, error = [], f"The messages cannot be read: {e}"
        content.refresh()

    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Messages").classes("text-lg")
        ui.link("Inbox", app.url("/")).mark("messages-mini-inbox")
    content()
    ui.timer(0.5, follow)
