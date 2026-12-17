"""The example app: one ``NiceApp`` and its handlers, one of each kind.

=====================  ==========================================================
``@app.setup``         open the note store in the org's ``apps/example`` folder
``@app.startup``       remember when the client became ready (async)
``@app.connect``       count the UI connections
``@app.page("/")``     main page ``/apps/example``: status, links, a widget
``@app.page("/notes")``           ``/apps/example/notes``: add and remove notes
``@app.page("/notes/{index}")``   ``/apps/example/notes/0``: one note (path parameter)
``@app.page("/widgets")``         ``/apps/example/widgets``: every installed widget
``@app.page("/preferences")``        ``/apps/example/preferences``: a user document, edited in a form
``@app.page("/context")``         ``/apps/example/context``: the picked context (client API 3), a
                                  "Run Python here" button (``app.context.agent.run``)
``@app.on_context_change``        follow the context the user picks in the header
``app.require(Host)``             notifications through the window (desktop, browser or headless)
``app.document(...)``  the app's preferences: kept for the user, synced by the org to their other machines
``@app.header``        a note counter on every page (highlighted on the app's own), kept up to date by a binding
``@app.header_menu``   "New note" (a dialog) and "About"
``@app.right_panel``   its tab in the right drawer: the latest notes, a "New note" button (the menu's dialog),
                       the count as a badge on the tab
``@app.widget(...)``   ``widget:example:clock``, ``widget:example:note_count``,
                       ``widget:example:latest_notes`` for other apps
=====================  ==========================================================

``layout=ShellLayout(...)`` opens the right drawer when the app is first shown.
To make an app the client's home page (``/``), call
``app.context.shell.set_launcher_app(app.name)`` in ``@setup`` or ``@startup``;
this example does not, so it never takes over the user's ``/``.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from nicegui import run, ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.example.notes import NoteStore
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout, WidgetNotFound
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host, HostUnavailable
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm

log = logging.getLogger("tgzr.edge.nice_apps.example")

app = NiceApp(
    "example",
    title="Example app",
    description="Showcases what a tgzr.edge.nice_client app can do: pages, header, menu and widgets.",
    icon="science",
    client_api=">=3,<4",  # 3: the context, the Host service, the agent, OrgSession
    # Header and left drawer open (the defaults), the right drawer open too; every toggle icon shown.
    layout=ShellLayout(right_drawer=Panel(open=True)),
)


class Preferences(BaseModel):
    """What the user sets on the Preferences page. Every field has a default:
    they are the preferences until the user saves something."""

    panel_notes: int = Field(default=5, ge=1, le=20, description="Notes listed in the right panel")
    newest_first: bool = Field(default=False, description="List the newest note first on the Notes page")
    header_counter: bool = Field(default=True, description="Show the note counter in the header")


# A user document: a file in the app's folder (apps/example/documents/preferences.json),
# synced by the org to the user's other machines. An app may declare several.
preferences = app.document("preferences", Preferences)


class State:
    """Process-wide state of the app (one client process serves one user)."""

    def __init__(self) -> None:
        self.notes = NoteStore(None)
        self.ready_at: float | None = None
        self.connections = 0
        self.preferences_changes = 0  # counts the changes of the preferences: open pages follow it
        # The header counter follows it with a binding: the header is only rebuilt when the page changes.
        self.header_counter = True

    def preferences_changed(self) -> None:
        """The preferences changed (here or on another machine): the pages follow."""
        self.preferences_changes += 1
        self.header_counter = current_preferences().header_counter


def current_preferences() -> Preferences:
    """The user's preferences; the defaults when the stored document cannot be used."""
    try:
        return preferences.load()
    except DocumentInvalid as e:
        log.warning("example app: using the default preferences: %s", e)
        return Preferences()


state = State()


# -- lifecycle ----------------------------------------------------------------------


@app.setup
def open_store() -> None:
    """At load, before the client is ready. Raising here would refuse the app."""
    apps_dir = app.context.runtime.apps_dir()
    # The org's apps/ folder belongs to plugins (D51); no home only in tests.
    path = apps_dir / app.name / "notes.json" if apps_dir is not None else None
    state.notes = NoteStore(path)
    state.header_counter = current_preferences().header_counter
    log.info("example app: %d notes (%s)", state.notes.count, path or "in memory")


@preferences.on_change
def preferences_changed_elsewhere(value: Preferences) -> None:
    """Another machine of the user changed (or deleted) the preferences, and a
    sync brought them here. This runs outside any page: only note it, the
    open pages follow ``state.preferences_changes``."""
    state.preferences_changed()
    log.info("example app: preferences received from the org: %s", value)


@app.startup
async def remember_ready() -> None:
    state.ready_at = time.time()


@app.connect
def count_connection() -> None:
    state.connections += 1


# -- header -------------------------------------------------------------------------


@app.header
def note_counter(shown: NiceApp, path: str) -> None:
    """On every page, whichever app is shown: highlighted on the example's own pages.
    Hidden while the user's preferences say so (bound: it follows a change at once)."""
    mine = shown is app
    with ui.link(target=app.url("/notes")).classes("no-underline").bind_visibility_from(state, "header_counter"):
        chip = ui.chip(icon="sticky_note_2", color="white", text_color="primary" if mine else "white")
        chip.props("" if mine else "outline").mark("example-header")
        chip.bind_text_from(state.notes, "count", backward=lambda n: f"{n} note{'s' if n != 1 else ''}")
        chip.tooltip("Example notes" + ("" if mine else f" (you are on {path})"))


@app.header_menu
def menu() -> None:
    ui.menu_item("New note", on_click=new_note_dialog).mark("example-menu-new")
    ui.menu_item("About the example app", on_click=about_dialog).mark("example-menu-about")


@app.right_panel
def latest_panel(tab: ui.tab, shown: NiceApp, path: str) -> None:
    """The example's tab in the right drawer, on every page: a badge with the count on the tab."""
    with tab:
        ui.badge(outline=True).mark("example-tab-badge").bind_text_from(state.notes, "count", str)
    with ui.row().classes("items-center justify-between w-full"):
        ui.label("Latest notes").classes("text-lg")
        ui.button("New note", icon="add", on_click=new_note_dialog).props("flat dense").mark("example-panel-new")
    latest_notes(LatestNotesOptions(limit=current_preferences().panel_notes))
    ui.link("All notes", app.url("/notes"))


async def new_note_dialog() -> None:
    with ui.dialog() as dialog, ui.card().classes("w-96"):
        ui.label("New note").classes("text-lg")
        text = ui.textarea("Text").classes("w-full").mark("example-dialog-text")
        with ui.row():
            ui.button("Add", on_click=lambda: dialog.submit(text.value)).mark("example-dialog-add")
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
    result = await dialog
    dialog.delete()
    if result:
        try:
            state.notes.add(result)
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        ui.notify("Note added", type="positive")


def about_dialog() -> None:
    with ui.dialog() as dialog, ui.card():
        ui.label(app.title).classes("text-lg")
        ui.label(app.description)
        ui.link("Source and docs", "https://github.com/tgzr-org/tgzr.edge.nice_apps.example", new_tab=True)
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.on("hide", dialog.delete)
    dialog.open()


# -- pages --------------------------------------------------------------------------


@app.page("/", title="Example")
async def main_page() -> None:
    ctx = app.context
    ui.label(app.title).classes("text-2xl").mark("example-title")
    ui.label(app.description).classes("opacity-70")
    with ui.card().classes("gap-1"):
        ui.label(f"Org: {ctx.org_url}")
        ready = datetime.fromtimestamp(state.ready_at).strftime("%H:%M:%S") if state.ready_at else "not yet"
        ui.label(f"Client ready at: {ready}").mark("example-ready")
        ui.label(f"UI connections since start: {state.connections}").mark("example-connections")
        who = ui.label("Signed in as: ...").mark("example-who")
    with ui.row().classes("gap-4"):
        ui.link("Notes", app.url("/notes")).mark("example-go-notes")
        ui.link("Widgets", app.url("/widgets")).mark("example-go-widgets")
        ui.link("Preferences", app.url("/preferences")).mark("example-go-preferences")
        ui.link("All apps", "/")
    ui.label("This app's own widget, embedded by its id:").classes("mt-4 opacity-70")
    app.render_widget(app.widget_id("note_count"))
    # A page handler may be async: slow calls go off the event loop.
    who.set_text(f"Signed in as: {await run.io_bound(_who)}")


def _who() -> str:
    session = app.context.session
    if session is None:
        return "no session"
    try:
        return session.subject() if session.signed_in() else "nobody (signed out)"
    except Exception as e:  # noqa: BLE001 - the org may be down: show why
        return f"unknown ({type(e).__name__})"


@app.page("/notes", title="Notes")
def notes_page() -> None:
    ui.label("Notes").classes("text-2xl")

    @ui.refreshable
    def note_list() -> None:
        notes = list(enumerate(state.notes.all()))  # with their index: the links and Remove use it
        if not notes:
            ui.label("No note yet.").classes("opacity-70").mark("example-no-notes")
        if current_preferences().newest_first:
            notes.reverse()
        for i, note in notes:
            with ui.row().classes("items-center gap-2").mark(f"example-note-{i}"):
                ui.link(note.text.splitlines()[0][:60], app.url(f"/notes/{i}"))
                ui.label(note.created).classes("text-xs opacity-60")
                ui.button(icon="delete", on_click=lambda i=i: remove(i)).props("flat dense round").mark(
                    f"example-remove-{i}"
                )

    def add() -> None:
        try:
            state.notes.add(text.value or "")
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        text.value = ""
        note_list.refresh()

    def remove(index: int) -> None:
        state.notes.remove(index)
        note_list.refresh()

    with ui.row().classes("items-end gap-2"):
        text = ui.input("New note").mark("example-new-text").on("keydown.enter", add)
        ui.button("Add", icon="add", on_click=add).mark("example-add")
    note_list()


@app.page("/notes/{index}")
def note_page(index: str) -> None:
    ui.link("back to the notes", app.url("/notes"))
    try:
        note = state.notes.get(int(index))
    except (ValueError, IndexError):
        ui.label(f"No note #{index}.").classes("text-negative").mark("example-unknown-note")
        return
    ui.label(f"Note #{index}").classes("text-2xl")
    ui.label(note.created).classes("opacity-60")
    ui.label(note.text).classes("whitespace-pre-wrap").mark("example-note-text")


@app.page("/widgets", title="Widgets")
def widgets_page() -> None:
    ui.label("Widgets").classes("text-2xl")
    ui.label("Every widget the installed apps offer, rendered by its id.").classes("opacity-70")
    for other in app.context.manager.apps:
        for name in other.widgets:
            widget_id = other.widget_id(name)
            info = other.widgets[name]
            with ui.card().classes("w-full gap-1"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon(info.icon)
                    ui.label(info.title).classes("font-medium")
                    ui.label(widget_id).classes("font-mono text-sm opacity-70")
                    ui.label(f"{info.size[0]}x{info.size[1]}").classes("text-xs opacity-60")
                if info.description:
                    ui.label(info.description).classes("text-sm opacity-70")
                try:
                    app.render_widget(widget_id)
                except Exception as e:  # noqa: BLE001 - e.g. a widget that needs arguments
                    ui.label(f"cannot render here: {type(e).__name__}: {e}").classes("opacity-60")
    ui.label("A missing widget raises WidgetNotFound:").classes("mt-4 opacity-70")
    try:
        app.render_widget("widget:no_such_app:clock")
    except WidgetNotFound as e:
        ui.label(str(e)).classes("text-negative").mark("example-missing-widget")


@app.page("/preferences", title="Preferences")
def preferences_page() -> None:
    """The app's preferences, a user document: saved in the app's folder at once,
    then synced by the org; deleting it gives the defaults again, everywhere."""
    ui.label("Preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")
    seen = state.preferences_changes

    def changed(message: str) -> None:
        nonlocal seen
        state.preferences_changed()
        seen = state.preferences_changes
        ui.notify(message, type="positive")
        form.refresh()

    def save(value: Preferences) -> None:
        preferences.save(value)
        changed("Preferences saved")

    def revert() -> None:
        preferences.delete()
        changed("Back to the default preferences")

    @ui.refreshable
    def form() -> None:
        try:
            value, own = preferences.load(), preferences.exists()
        except DocumentInvalid as e:  # e.g. saved by another version of the app: Revert is the way out
            ui.label(f"The stored preferences cannot be used: {e}").classes("text-negative").mark(
                "example-preferences-invalid"
            )
            value, own = None, True
        if value is not None:
            ui.label("Your own preferences." if own else "The default preferences.").classes("opacity-70").mark(
                "example-preferences-state"
            )
            PydanticForm(value, on_submit=save).mark("example-preferences-form")
        ui.button("Revert to default", icon="restart_alt", on_click=revert).props("flat").mark(
            "example-preferences-revert"
        ).set_enabled(own)

    def follow() -> None:  # preferences received from the org while the page is open
        nonlocal seen
        if state.preferences_changes != seen:
            seen = state.preferences_changes
            form.refresh()

    form()
    ui.timer(1.0, follow)


# -- widgets ------------------------------------------------------------------------


class LatestNotesOptions(BaseModel):
    """The options of ``widget:example:latest_notes``: a host (a home screen) edits them."""

    limit: int = Field(default=3, ge=1, le=20, description="Notes listed")


@app.widget("clock", title="Clock", icon="schedule", description="The time, to the second.", size=(2, 1))
def clock() -> None:
    """Fits its text to the space it is given: the root is a CSS size container,
    and the font size is in container units (cqw, cqh), so the browser resizes
    it with the tile, with no server round trip. The min-height keeps it visible
    where the parent gives no height (a page, a panel): there the container's
    height counts as 0 (cqh = 0), so the font falls back to 1.5rem (capped by
    the width)."""
    root = ui.element("div").classes("w-full h-full min-h-[2.5rem] flex items-center justify-center")
    root.style("container-type: size;")
    with root:
        label = (
            ui.label()
            .style(
                "font-size: max(min(20cqw, 70cqh), min(20cqw, 1.5rem)); line-height: 1; white-space: nowrap; font-variant-numeric: tabular-nums;"
            )
            .mark("example-clock")
        )

    def tick() -> None:
        label.set_text(datetime.now().strftime("%H:%M:%S"))

    tick()
    ui.timer(1.0, tick)


@app.widget(
    "note_count",
    title="Note count",
    icon="sticky_note_2",
    description="How many notes the example app holds.",
    size=(2, 1),
)
def note_count() -> None:
    ui.label().bind_text_from(state.notes, "count", backward=lambda n: f"{n} note(s) in the example app").mark(
        "example-note-count"
    )


@app.widget(
    "latest_notes",
    title="Latest notes",
    icon="notes",
    description="The newest notes.",
    size=(2, 2),
    min_size=(2, 1),
    options=LatestNotesOptions,
)
def latest_notes(options: LatestNotesOptions) -> None:
    notes = state.notes.all()[-options.limit :]
    with ui.column().classes("gap-0").mark("example-latest-notes"):
        for note in reversed(notes):
            ui.label(f"• {note.text.splitlines()[0][:60]}")
        if not notes:
            ui.label("No note yet.").classes("opacity-70")


# -- client API 3: the context, the agent, the Host service ----------------------------

host = app.require(Host)  # provided by the builtin manage app, one implementation per window mode


class ContextState:
    """What the context page shows: the picked context, and how often it changed."""

    def __init__(self) -> None:
        self.changes = 0
        self.last: EntityRef | None = None
        self.runs: list[str] = []


context_state = ContextState()


@app.on_context_change
def context_changed(entity: EntityRef | None) -> None:
    """The user picked another context (the header's picker, or a tgzr:// link)."""
    context_state.changes += 1
    context_state.last = entity


@app.page("/context", title="Context")
def context_page() -> None:
    ui.label("Context").classes("text-2xl")
    label = ui.label("").mark("example-context")
    status = ui.label("").classes("opacity-70").mark("example-run-status")
    seen = {"changes": -1}

    def show() -> None:
        seen["changes"] = context_state.changes
        entity = app.context.entity
        label.set_text(f"{entity.type} {entity.label}" if entity else "No context picked: use the header's picker.")
        run_button.set_enabled(entity is not None and app.context.agent is not None)

    async def run_here() -> None:
        entity, agent = app.context.entity, app.context.agent
        if entity is None or agent is None:
            return
        argv = ["-c", "import os; print('hello from', os.environ.get('TGZR_ENTITY_ID'))"]
        try:
            record = await run.io_bound(agent.run, entity, "python", argv)
        except Exception as e:  # noqa: BLE001 - say why on the page
            status.set_text(f"Could not start: {e}")
            return
        context_state.runs.append(str(record.get("id", "")))
        status.set_text(f"Started (pid {record.get('pid')})")
        try:
            host.get().notify("Python started", entity.label)
        except HostUnavailable:
            pass

    run_button = ui.button("Run Python here", icon="terminal", on_click=run_here).mark("example-run-python")
    show()
    ui.timer(1.0, lambda: show() if context_state.changes != seen["changes"] else None)
