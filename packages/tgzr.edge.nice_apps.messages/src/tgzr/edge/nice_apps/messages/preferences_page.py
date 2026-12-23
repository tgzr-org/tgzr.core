"""The Preferences page (a user document): an icon and a color per category, the mini inbox's
filter, notifications."""

from __future__ import annotations

from nicegui import run, ui
from tgzr.edge.nice_apps.messages import views
from tgzr.edge.nice_apps.messages.app import app, preferences, session, state
from tgzr.edge.nice_apps.messages.model import CategoryStyle, Preferences
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm
from tgzr.orgs.modules.messages import contract


def _categories() -> list[str]:
    s = session()
    return s.q(contract.categories, {}) if s is not None else []


@app.page("/preferences", title="Preferences")
async def preferences_page() -> None:
    ui.label("Preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")
    try:
        known = await run.io_bound(_categories)
    except Exception:  # noqa: BLE001 - the categories already styled still show
        known = []
    seen = state.version

    def saved(message: str) -> None:
        nonlocal seen
        state.changed()
        seen = state.version
        ui.notify(message, type="positive")
        content.refresh()

    def save(value: Preferences) -> None:
        preferences.save(value)
        saved("Preferences saved")

    def save_style(value: Preferences, category: str, style: CategoryStyle) -> None:
        preferences.save(value.model_copy(update={"categories": value.categories | {category: style}}))
        saved(f"{views.category_label(category)}: saved")

    def revert() -> None:
        preferences.delete()
        saved("Back to the default preferences")

    @ui.refreshable
    def content() -> None:
        try:
            value, own = preferences.load(), preferences.exists()
        except DocumentInvalid as e:
            ui.label(f"The stored preferences cannot be used: {e}").classes("text-negative").mark(
                "messages-preferences-invalid"
            )
            value, own = None, True
        if value is not None:
            ui.label("Categories").classes("text-lg mt-4")
            ui.label(
                "An icon (a Material icon name) and a color for each of your categories; "
                "Header shows its unread count at the top of every page."
            ).classes("opacity-70 text-sm")
            for category in sorted({"", *known, *value.categories}, key=lambda c: (c != "", c.lower())):
                style = value.categories.get(category) or CategoryStyle(icon="inbox" if not category else "label")
                with ui.row().classes("items-center gap-2").mark(f"messages-style-{category or 'inbox'}"):
                    views.category_icon(value, category).classes("text-2xl")
                    ui.label(views.category_label(category)).classes("w-40")
                    icon = ui.input("Icon", value=style.icon).props("dense").classes("w-40")
                    color = ui.input("Color", value=style.color, placeholder="#3388ff or primary").props("dense")
                    color.classes("w-40")
                    ui.button(
                        icon="save",
                        on_click=lambda _e=None, c=category, i=icon, k=color, v=value, st=style: save_style(
                            v,
                            c,
                            st.model_copy(
                                update={"icon": (i.value or "label").strip(), "color": (k.value or "").strip()}
                            ),
                        ),
                    ).props("flat round dense").mark(f"messages-style-save-{category or 'inbox'}")
                    ui.switch(
                        "Header",
                        value=style.in_header,
                        on_change=lambda e, c=category, v=value, st=style: save_style(
                            v, c, st.model_copy(update={"in_header": e.value})
                        ),
                    ).mark(f"messages-style-header-{category or 'inbox'}").tooltip(
                        "Show this category's unread count in the header, on every page"
                    )
            ui.label("Mini inbox, notifications").classes("text-lg mt-4")
            ui.label("The mini inbox (in the right drawer) shows the messages matching its search.").classes(
                "opacity-70 text-sm"
            )
            PydanticForm(value, on_submit=save, exclude=["categories"]).mark("messages-preferences-form")
        ui.button("Revert to default", icon="restart_alt", on_click=revert).props("flat").mark(
            "messages-preferences-revert"
        ).set_enabled(own)

    def follow() -> None:  # changed from the inbox (By category), or another machine
        nonlocal seen
        if state.version != seen:
            seen = state.version
            content.refresh()

    content()
    ui.timer(1.0, follow)
