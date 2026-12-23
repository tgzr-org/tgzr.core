"""The hub: find and install apps (D70).

Pages: Discover (``/``: featured, topics, new and updated, everything, a
search box), a topic (``/topic/{topic}``), an app's page (``/app/{name}``)
and Installed (``/installed``). Widgets: ``new_apps`` and ``updates``.

Everything the user reads is plain: "apps", never "packages"; versions,
licences and sources only under "Details". Installing goes through the
client's :class:`~tgzr.edge.nice_client.installer.PackageInstaller` (one
call, nothing changes on failure), then the user restarts.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
import webbrowser
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from nicegui import app as nicegui_app
from nicegui import run, ui
from tgzr.edge.nice_apps.hub.source import HubSource, IndexSource, is_newer, search
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.installer import InstallError, Origin, PackageInstaller, PackageState, PackageStatus
from tgzr.libs.package_management.catalog import TOPICS, CatalogEntry, Kind
from tgzr.libs.package_management.org_modules import parse_module_spec
from tgzr.orgs.contract.builtins import access

__all__ = ["app", "state"]

app = NiceApp(
    "hub",
    title="Hub",
    description="Find and install apps.",
    icon="storefront",
    client_api=">=4,<5",  # the PackageInstaller service (installs are overlay locks, V3-D22)
)
installer = app.require(PackageInstaller)

# Shown first on Discover when the catalog has them (canonical names).
FEATURED = ("tgzr-edge-nice-apps-discover", "tgzr-edge-nice-apps-talky")

KIND_LABELS = {
    Kind.APP: "App",
    Kind.LOOK_AND_FEEL: "Look and feel",
    Kind.ORG_MODULE: "Org module",  # V3-D42: advertised, not installed from the hub
    Kind.REACTOR: "Reactor",
    Kind.EXTENSION: "Extension",  # V3-D59: actions or services for other apps
}
KIND_FILTER_LABELS = {
    Kind.APP: "Apps",
    Kind.LOOK_AND_FEEL: "Look and feel",
    Kind.ORG_MODULE: "Org modules",
    Kind.REACTOR: "Reactors",
    Kind.EXTENSION: "Extensions",
}
ORG_SIDE_ICONS = {Kind.ORG_MODULE: "dns", Kind.REACTOR: "bolt"}
LINKS = (  # HubLinks field, label, icon
    ("website", "Website", "language"),
    ("documentation", "Documentation", "menu_book"),
    ("help", "Help", "help_outline"),
    ("report_problem", "Report a problem", "flag"),
    ("community", "Community", "forum"),
    ("changelog", "What's new", "history"),
)
GRID = "w-full grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-4"
POLL = 1.0  # seconds


class _State:
    source: HubSource | None = None  # set by @setup (tests set their own)
    assets: Path | None = None  # the folder served at ASSETS_URL
    busy: dict[str, str] = {}  # name -> "Installing..." while a change runs
    kind_filter: Kind | None = None  # the type filter, the same on every page (not saved: until restart)


state = _State()


def _cache_folder() -> Path:
    home = app.context.home
    if home is not None:
        return home / "cache" / "hub"
    return Path.home() / ".cache" / "tgzr" / "hub"


# The cached icons and screenshots, served from one route added at setup: the
# client's catch-all page is registered after the apps' setup.
ASSETS_URL = "/_hub/assets"


def _load_indexes() -> str:
    load = getattr(installer.get(), "load_indexes", None)  # a client before 0.304 has none
    return load() if load is not None else ""


@app.setup
def _setup() -> None:
    if state.source is None:
        src = IndexSource(_cache_folder(), lambda: installer.get().indexes(), load=_load_indexes)
        src.catalog.assets_dir.mkdir(parents=True, exist_ok=True)
        if state.assets is None:
            nicegui_app.add_static_files(ASSETS_URL, src.catalog.assets_dir)
            state.assets = src.catalog.assets_dir.resolve()
        state.source = src


def source() -> HubSource:
    assert state.source is not None, "the hub is not set up"
    return state.source


# -- small parts --------------------------------------------------------------------------


def _color(name: str) -> str:
    hue = int(hashlib.sha256(name.encode()).hexdigest()[:4], 16) % 360
    return f"hsl({hue} 55% 45%)"


_served: dict[Path, str] = {}


def file_url(path: Path) -> str:
    """A URL serving a cached image: under :data:`ASSETS_URL`, else one route
    per file."""
    if state.assets is not None and state.assets in path.resolve().parents:
        return f"{ASSETS_URL}/{quote(path.resolve().relative_to(state.assets).as_posix())}"
    if path not in _served:
        _served[path] = nicegui_app.add_static_file(local_file=path)
    return _served[path]


def image(path: Path) -> ui.element:
    """A plain ``<img>``: it sizes SVGs without width or height too."""
    return ui.element("img").props(f'src="{file_url(path)}" alt=""')


def app_icon(entry: CatalogEntry, size: int = 64) -> None:
    """The entry's icon, or a colored tile with its initials."""
    style = f"width:{size}px;height:{size}px;border-radius:{size * 0.22:.0f}px;flex-shrink:0"
    path = source().asset(entry.icon)
    if path is not None:
        image(path).style(style + ";object-fit:cover").mark(f"icon-{entry.name}")
        return
    with (
        ui.element("div")
        .style(f"{style};background:{_color(entry.name)}")
        .classes("flex items-center justify-center text-white font-bold select-none")
        .mark(f"tile-{entry.name}")
    ):
        side = next((ORG_SIDE_ICONS[k] for k in entry.kinds if k in ORG_SIDE_ICONS), None)
        if side is not None and not entry.installable:
            ui.icon(side).style(f"font-size:{size * 0.5:.0f}px")
        elif Kind.LOOK_AND_FEEL in entry.kinds and Kind.APP not in entry.kinds:
            ui.icon("palette").style(f"font-size:{size * 0.5:.0f}px")
        elif entry.kinds == [Kind.EXTENSION]:
            ui.icon("extension").style(f"font-size:{size * 0.5:.0f}px")
        else:
            ui.label(entry.initials).style(f"font-size:{size * 0.38:.0f}px")


def kind_badge(entry: CatalogEntry) -> None:
    """Every card says what it is: App, Look and feel, Org module, Reactor (the type filter's
    kinds); a package of several kinds shows each."""
    kinds = [k for k in entry.kinds if k in KIND_LABELS]
    if not kinds and not entry.deprecated:
        return
    with ui.row().classes("gap-1").mark(f"badge-{entry.name}"):
        for k in kinds:
            ui.badge(KIND_LABELS[k]).props("outline").classes("text-xs").mark(f"badge-{entry.name}-{k.value}")
        if entry.deprecated:  # its publisher says it should no longer be installed
            ui.badge("Deprecated", color="warning").classes("text-xs").tooltip(entry.deprecated).mark(
                f"badge-{entry.name}-deprecated"
            )


def type_filter(entries: list[CatalogEntry], redraw: Callable[[], None]) -> list[CatalogEntry]:
    """Toggle chips of the kinds among ``entries`` ("All" first; none when one kind only), and the
    entries of the chosen kind. The choice (``state.kind_filter``) follows the user from page to
    page until the client restarts; a page without that kind shows everything, and keeps it."""
    present = [k for k in KIND_FILTER_LABELS if any(k in e.kinds for e in entries)]
    if len(present) < 2:
        return entries
    chosen = state.kind_filter if state.kind_filter in present else None

    def choose(kind: Kind | None) -> None:
        state.kind_filter = kind
        redraw()

    with ui.row().classes("gap-2").mark("hub-type-filter"):
        for kind, label in [(None, "All"), *((k, KIND_FILTER_LABELS[k]) for k in present)]:
            ui.button(label, on_click=lambda kind=kind: choose(kind)).props(
                "rounded no-caps " + ("unelevated color=primary" if kind == chosen else "outline")
            ).mark(f"hub-type-{kind.value if kind else 'all'}")
    return [e for e in entries if chosen is None or chosen in e.kinds]


def _open(entry: CatalogEntry) -> None:
    ui.navigate.to(app.url(f"/app/{entry.name}"))


def app_card(entry: CatalogEntry) -> None:
    with (
        ui.card()
        .classes("w-full cursor-pointer hover:shadow-lg transition-shadow")
        .on("click", lambda e=entry: _open(e))
        .mark(f"card-{entry.name}")
    ):
        with ui.row().classes("w-full items-center no-wrap gap-4"):
            app_icon(entry, 56)
            with ui.column().classes("gap-0 min-w-0"):
                ui.label(entry.title).classes("text-base font-medium truncate w-full")
                ui.label(entry.tagline).classes("text-sm opacity-70 line-clamp-2")
                kind_badge(entry)
                if entry.publisher:
                    ui.label(entry.publisher).classes("text-xs opacity-50 truncate w-full")


def featured_card(entry: CatalogEntry) -> None:
    shot = source().asset(entry.screenshots[0]) if entry.screenshots else None
    with (
        ui.card()
        .tight()
        .classes("w-full cursor-pointer hover:shadow-lg transition-shadow overflow-hidden")
        .on("click", lambda e=entry: _open(e))
        .mark(f"featured-{entry.name}")
    ):
        if shot is not None:
            image(shot).classes("w-full h-40").style("object-fit:cover")
        else:
            ui.element("div").classes("w-full h-24").style(
                f"background:linear-gradient(135deg,{_color(entry.name)},{_color(entry.name[::-1])})"
            )
        with ui.row().classes("w-full items-center no-wrap gap-4 p-4"):
            app_icon(entry, 48)
            with ui.column().classes("gap-0 min-w-0"):
                ui.label(entry.title).classes("text-lg font-medium")
                ui.label(entry.tagline).classes("text-sm opacity-70 line-clamp-2")
                kind_badge(entry)


def grid(entries: list[CatalogEntry], *, marker: str) -> None:
    with ui.grid().classes(GRID).mark(marker):
        for e in entries:
            app_card(e)


def restart_banner() -> None:
    inst = installer.get()
    if not inst.restart_needed:
        return

    def restart() -> None:
        try:
            inst.restart()
        except InstallError as e:
            ui.notify(e.message, type="negative")

    with ui.card().classes("w-full bg-primary text-white").mark("hub-restart-banner"):
        with ui.row().classes("w-full items-center no-wrap gap-4"):
            ui.icon("restart_alt").classes("text-2xl")
            ui.label("Your changes are ready. Restart to finish.").classes("grow")
            ui.button("Restart now", on_click=restart).props(
                "unelevated rounded no-caps color=white text-color=primary"
            ).mark("hub-restart")


def catalog_notice() -> None:
    src = source()
    if src.refreshing:
        with ui.row().classes("items-center gap-2 opacity-60 text-sm").mark("hub-refreshing"):
            ui.spinner(size="1em")
            ui.label("Looking for new apps...")
    elif src.errors:
        ui.label("Some sources could not be reached: you see what was found before.").classes(
            "opacity-60 text-sm"
        ).mark("hub-source-errors").tooltip("\n".join(src.errors.values()))


def live(draw: Callable[[], None]) -> None:
    """Draw now, then again whenever the catalog or an install changes."""
    seen = {"key": None}

    def key() -> Any:
        inst = installer.get()
        return (source().version, source().refreshing, tuple(sorted(state.busy.items())), inst.restart_needed)

    def tick() -> None:
        if key() != seen["key"]:
            seen["key"] = key()
            draw()

    tick()
    ui.timer(POLL, tick)


def page_title(text: str, *, back: str | None = None) -> None:
    with ui.row().classes("w-full items-center gap-2"):
        if back is not None:
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to(back)).props("flat round").mark("hub-back")
        ui.label(text).classes("text-3xl font-bold")


# -- installing ---------------------------------------------------------------------------


def _error(title: str, e: InstallError) -> None:
    with ui.dialog() as dialog, ui.card().classes("min-w-[24rem]").mark("hub-error"):
        ui.label(title).classes("text-lg font-medium")
        ui.label(e.message).mark("hub-error-message")
        if e.details:
            with ui.expansion("Details").classes("w-full"):
                ui.label(e.details).classes("whitespace-pre-wrap text-xs font-mono")
        with ui.row().classes("w-full justify-end"):
            ui.button("OK", on_click=dialog.close).props("flat")
    dialog.open()


async def _change(entry: CatalogEntry, verb: str, fn: Callable[[str], None], done: str) -> None:
    if entry.name in state.busy:
        return
    # The button is redrawn away while it runs: speak from the page itself.
    anchor = ui.context.client.layout
    state.busy[entry.name] = verb
    try:
        await run.io_bound(fn, entry.name)
    except InstallError as e:
        with anchor:
            _error(f"{entry.title} could not be {'installed' if verb != 'Removing' else 'removed'}", e)
    else:
        with anchor:
            ui.notify(done, type="positive")
    finally:
        state.busy.pop(entry.name, None)


async def get(entry: CatalogEntry) -> None:
    await _change(entry, "Installing", installer.get().install, f"{entry.title} is installed. Restart to use it.")


async def update(entry: CatalogEntry) -> None:
    await _change(
        entry,
        "Updating",
        lambda n: installer.get().install(f"{n}>={entry.version}"),
        f"{entry.title} is updated. Restart to use it.",
    )


async def remove(entry: CatalogEntry) -> None:
    await _change(entry, "Removing", installer.get().remove, f"{entry.title} is removed. Restart to finish.")


def _main_app(entry: CatalogEntry) -> str | None:
    """The URL of the entry's app, when it is running and has a main page."""
    for name in entry.apps:
        try:
            loaded = app.context.manager.get_app(name)
        except Exception:  # noqa: BLE001 - not loaded (yet)
            continue
        if "/" in loaded.pages:
            return loaded.url()
    return None


def short_path(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home) :] if path.startswith(home + "/") else path


def dev_warning(status: PackageStatus) -> None:
    """Under ``tgzr --dev-repo`` the client runs the repository's .venv: what the hub
    changes is saved, but only applies when TGZR runs without it."""
    if not installer.get().dev_environment():
        return
    if status.editable:
        text = (
            f"Installed as editable from {short_path(status.editable)}. This client runs the repository's "
            "environment (--dev-repo): updating or removing here does not replace it. The change is saved "
            "and applies when TGZR runs without --dev-repo."
        )
    else:
        text = (
            "This client runs the repository's environment (--dev-repo): what you change here is saved "
            "and applies when TGZR runs without it, not in this client."
        )
    with ui.row().classes("items-start gap-2 no-wrap max-w-xl").mark("hub-dev-warning"):
        ui.icon("warning", color="warning")
        ui.label(text).classes("text-sm")


def action_buttons(entry: CatalogEntry, status: PackageStatus) -> None:
    """Get / Open / Update / Remove, as the entry's state allows."""
    busy = state.busy.get(entry.name)
    if busy:
        with ui.row().classes("items-center gap-2").mark("hub-busy"):
            ui.spinner()
            ui.label(f"{busy}... this can take a minute.")
        return
    why = installer.get().unavailable()
    main = _main_app(entry)
    big = "unelevated rounded no-caps color=primary size=lg"
    with ui.row().classes("items-center no-wrap gap-2"):
        if status.state is PackageState.AVAILABLE:
            b = ui.button("Get", on_click=lambda: get(entry)).props(big).classes("px-8").mark("hub-get")
            if why:
                b.disable()
                ui.label(why).classes("text-sm opacity-60").mark("hub-unavailable")
            return
        if status.state in (PackageState.INSTALL_PENDING, PackageState.REMOVE_PENDING):
            text = (
                "Installed: restart to use it"
                if status.state is PackageState.INSTALL_PENDING
                else ("Removed: restart to finish")
            )
            ui.chip(text, icon="restart_alt").props("outline").mark("hub-pending")
            return
        if main is not None:
            ui.button("Open", on_click=lambda: ui.navigate.to(main)).props(big).classes("px-8").mark("hub-open")
        if status.state is PackageState.PROVIDED:
            text = {Origin.ORG: "Provided by your organization", Origin.CLIENT: "Part of TGZR"}.get(
                status.origin, "Installed"
            )  # type: ignore[arg-type]
            ui.chip(text, icon="verified").props("outline").mark("hub-provided")
            return
        if is_newer(entry.version, status.installed):
            ui.button("Update", on_click=lambda: update(entry)).props(
                "unelevated rounded no-caps color=primary" + ("" if main else " size=lg")
            ).mark("hub-update")
        elif main is None:
            ui.chip("Installed", icon="check").props("outline").mark("hub-installed")
        ui.button("Remove", on_click=lambda: remove(entry)).props("flat rounded no-caps color=negative").mark(
            "hub-remove"
        ).set_enabled(not why)


def open_link(url: str) -> None:
    from tgzr.edge.nice_client.host import Host, HostUnavailable

    try:  # the desktop: the user's browser; a browser tab: a new tab
        app.context.manager.service(Host).open(url)
    except HostUnavailable:
        webbrowser.open(url)


# -- pages --------------------------------------------------------------------------------


@app.page("/", title="Discover")
async def discover() -> None:
    src = source()
    src.refresh()
    with ui.column().classes("w-full max-w-6xl mx-auto gap-6 p-4"):
        page_title("Discover")
        query = (
            ui.input(placeholder="Search apps")
            .props("outlined rounded clearable debounce=250")
            .classes("w-full text-lg")
            .mark("hub-search")
        )
        with query.add_slot("prepend"):
            ui.icon("search")
        body = ui.column().classes("w-full gap-6")

    def draw() -> None:
        body.clear()
        entries = src.entries()
        with body:
            restart_banner()
            catalog_notice()
            text = (query.value or "").strip()
            if text:
                found = search(entries, text)
                if found:
                    grid(found, marker="hub-results")
                else:
                    ui.label(f"Nothing found for “{text}”.").classes("text-lg opacity-70").mark("hub-no-results")
                return
            if not entries:
                with ui.column().classes("w-full items-center gap-2 py-16").mark("hub-empty"):
                    ui.icon("storefront").classes("text-6xl opacity-40")
                    if src.refreshing:
                        ui.label("Looking for apps...").classes("text-lg opacity-70")
                    elif src.unavailable:
                        ui.label(src.unavailable).classes("text-lg opacity-70").mark("hub-unavailable")
                    else:
                        ui.label("No apps yet.").classes("text-lg opacity-70")
                return
            entries = type_filter(entries, draw)
            featured = [e for name in FEATURED if (e := next((x for x in entries if x.name == name), None))]
            featured += [e for e in entries if e.screenshots and e not in featured]
            featured = [e for e in featured if not e.deprecated]  # never put forward
            if featured:
                ui.label("Featured").classes("text-xl font-medium")
                with (
                    ui.grid()
                    .classes("w-full grid-cols-[repeat(auto-fill,minmax(20rem,1fr))] gap-4")
                    .mark("hub-featured")
                ):
                    for e in featured[:3]:
                        featured_card(e)
            topics = [t for t in TOPICS if any(t in e.topics for e in entries)]
            if len(topics) > 1:
                ui.label("Browse by topic").classes("text-xl font-medium")
                with ui.row().classes("gap-2").mark("hub-topics"):
                    for t in topics:
                        ui.button(TOPICS[t], on_click=lambda t=t: ui.navigate.to(app.url(f"/topic/{t}"))).props(
                            "outline rounded no-caps"
                        ).mark(f"topic-{t}")
            browse_buttons("Browse by publisher", publishers(entries), "publisher", "hub-publishers")
            browse_buttons("Browse by source", sources(entries), "source", "hub-sources")
            newest = sorted(entries, key=lambda e: -e.seen_at)[:6]
            if len(entries) > 6:
                ui.label("New and updated").classes("text-xl font-medium")
                grid(newest, marker="hub-new")
            ui.label("Everything").classes("text-xl font-medium")
            grid(entries, marker="hub-all")

    query.on_value_change(lambda _: draw())
    live(draw)


def slug(text: str) -> str:
    """A URL-safe key for a publisher or a source (their pages' paths)."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "-"


def source_label(index_url: str) -> str:
    """A package index as users read it: its last two path parts (``andartech/beta``,
    devpi's user/index), else its host; "This computer" for an installed package."""
    if not index_url:
        return "This computer"
    parts = [p for p in urlsplit(index_url).path.split("/") if p and p not in ("+simple", "simple")]
    return "/".join(parts[-2:]) if parts else (urlsplit(index_url).netloc or index_url)


def publishers(entries: list[CatalogEntry]) -> dict[str, str]:
    """slug -> publisher name, of the entries that name one, by name."""
    found = {slug(e.publisher): e.publisher for e in entries if e.publisher}
    return dict(sorted(found.items(), key=lambda kv: kv[1].lower()))


def sources(entries: list[CatalogEntry]) -> dict[str, str]:
    """slug -> source label, by label."""
    found = {slug(source_label(e.index_url)): source_label(e.index_url) for e in entries}
    return dict(sorted(found.items(), key=lambda kv: kv[1].lower()))


def browse_buttons(title: str, choices: dict[str, str], path: str, marker: str) -> None:
    if len(choices) < 2:  # one publisher (or source) only: nothing to choose
        return
    ui.label(title).classes("text-xl font-medium")
    with ui.row().classes("gap-2").mark(marker):
        for key, name in choices.items():
            ui.button(name, on_click=lambda key=key: ui.navigate.to(app.url(f"/{path}/{key}"))).props(
                "outline rounded no-caps"
            ).mark(f"{path}-{key}")


def filtered_page(
    title_of: Callable[[list[CatalogEntry]], str], keep: Callable[[CatalogEntry], bool], empty: str
) -> None:
    """A page listing the entries ``keep`` selects (a topic, a publisher, a source)."""
    src = source()
    src.refresh()
    with ui.column().classes("w-full max-w-6xl mx-auto gap-6 p-4"):
        header = ui.column().classes("w-full")
        body = ui.column().classes("w-full gap-4")

    def draw() -> None:
        entries = src.entries()
        header.clear()
        with header:
            page_title(title_of(entries), back=app.url())
        body.clear()
        with body:
            restart_banner()
            found = type_filter([e for e in entries if keep(e)], draw)
            if found:
                grid(found, marker="hub-filtered")
            else:
                ui.label(empty).classes("opacity-70").mark("hub-filtered-empty")

    live(draw)


@app.page("/publisher/{key}")
async def publisher_page(key: str) -> None:
    filtered_page(
        lambda entries: publishers(entries).get(key, "Publisher"),
        lambda e: bool(e.publisher) and slug(e.publisher) == key,
        "No apps from this publisher.",
    )


@app.page("/source/{key}")
async def source_page(key: str) -> None:
    filtered_page(
        lambda entries: f"From {sources(entries).get(key, 'this source')}",
        lambda e: slug(source_label(e.index_url)) == key,
        "No apps from this source.",
    )


@app.page("/topic/{topic}")
async def topic_page(topic: str) -> None:
    filtered_page(
        lambda _entries: TOPICS.get(topic, topic.title()),
        lambda e: topic in e.topics,
        "No apps in this topic yet.",
    )


@dataclass
class OrgFacts:
    """What the hub knows of the user's org, to tell what an app needs from it (V3-D40)."""

    modules: dict[str, str]  # namespace -> module version
    granted: dict[str, bool]  # permission -> granted to the user across the org (access.check)

    def holds(self, permission: str) -> bool | None:
        """True or False as the org answered; None when it was not asked or could not say."""
        return self.granted.get(permission)


def org_facts(permissions: Iterable[str] = ()) -> OrgFacts | None:
    """Blocking. None when the org cannot say (not signed in, unavailable): the hub then
    lists what an app needs without telling what the org has. Each permission is asked
    with ``access.check`` on ``org:self``, so every relation bound to it on ``org`` counts
    (``entities:read`` for every member, a module relation, admin)."""
    try:
        rt = app.context.runtime
        modules = rt.read_org_modules()
        session = rt.require_session()
    except Exception:  # noqa: BLE001 - only information: the page shows the rest
        return None
    granted: dict[str, bool] = {}
    for permission in permissions:
        try:
            granted[permission] = session.q(access.check, {"permission": permission}).allowed
        except Exception:  # noqa: BLE001 - unanswered: shown without a mark
            continue
    return OrgFacts(modules, granted)


def spec_namespace(spec: str) -> str:
    try:
        return parse_module_spec(spec).namespace
    except ValueError:
        return spec


def unmet(spec: str, facts: OrgFacts | None) -> str | None:
    """Why the org does not meet a module spec, in words; None when it does or cannot say."""
    if facts is None:
        return None
    try:
        return parse_module_spec(spec).unmet(facts.modules)
    except ValueError:  # validated when the catalog read it
        return None


def missing_modules(entry: CatalogEntry, facts: OrgFacts | None) -> list[str]:
    return [why for spec in entry.org_modules if (why := unmet(spec, facts)) is not None]


def needs_section(entry: CatalogEntry, facts: OrgFacts | None) -> None:
    """The org modules and permissions the app's pages need: information only."""
    if not entry.org_modules and not entry.permissions:
        return
    with ui.column().classes("gap-1").mark("hub-needs"):
        ui.label("What it needs from your organization").classes("text-xl font-medium")
        for spec in entry.org_modules:
            gone = unmet(spec, facts)
            with ui.row().classes("items-center gap-2 no-wrap").mark(f"hub-needs-module-{spec}"):
                ui.icon("extension_off" if gone else "extension", color="warning" if gone else None)
                namespace = spec_namespace(spec)
                module_entry = next(
                    (m for m in source().entries() if Kind.ORG_MODULE in m.kinds and m.namespace == namespace), None
                )
                label = ui.label(f"The {spec} module")
                if module_entry is not None:  # the hub lists it (V3-D42): its page
                    label.classes("cursor-pointer hover:underline").on("click", lambda m=module_entry: _open(m)).mark(
                        f"hub-needs-module-link-{namespace}"
                    )
                if gone:
                    ui.label(f"{gone}: ask an admin to install it").classes("text-sm opacity-70").mark(
                        "hub-module-missing"
                    )
        for permission, why in entry.permissions.items():
            held = facts.holds(permission) if facts is not None else None
            with ui.row().classes("items-center gap-2 no-wrap").mark(f"hub-needs-permission-{permission}"):
                ui.icon("check_circle" if held else "help_outline", color="positive" if held else None)
                ui.label(f"{why} ({permission})")
                if held is False:
                    ui.label(
                        "not granted to you across the organization: it may be on some entities, or ask an admin"
                    ).classes("text-sm opacity-70").mark("hub-permission-not-held")


def copy_line(text: str, marker: str) -> None:
    """A command or requirement to copy, in a monospace box with a copy button."""
    with ui.row().classes("items-center gap-1 no-wrap max-w-full").mark(marker):
        ui.label(text).classes("font-mono text-sm px-2 py-1 rounded-borders bg-grey-5/20 break-all")
        ui.button(icon="content_copy", on_click=lambda: (ui.clipboard.write(text), ui.notify("Copied"))).props(
            "flat dense round size=sm"
        ).tooltip("Copy")


def index_option(entry: CatalogEntry) -> str:
    return f" --index {entry.index_url}" if entry.index_url else ""


def org_side_panel(entry: CatalogEntry, facts: OrgFacts | None) -> None:
    """What the hub says of an org module or a reactor (V3-D42): nobody installs it here."""
    requirement = f"{entry.distribution}=={entry.version}"
    with ui.column().classes("gap-2 mt-3").mark("hub-org-side"):
        # A contract-first module installs its server side with its [org] extra.
        org_requirement = f"{entry.distribution}[org]=={entry.version}" if "org" in entry.extras else requirement
        if Kind.ORG_MODULE in entry.kinds:
            installed = facts.modules.get(entry.namespace) if facts is not None and entry.namespace else None
            if facts is not None and entry.namespace:
                if installed:
                    ui.label(f"Your organization has it (module version {installed}).").classes("text-positive").mark(
                        "hub-module-installed"
                    )
                else:
                    ui.label("Your organization does not have it.").mark("hub-module-not-installed")
            if not installed:
                ui.label("A module is installed on the organization: ask your organization's admin, with:").classes(
                    "text-sm opacity-80"
                )
                copy_line(org_requirement + index_option(entry), "hub-module-requirement")
        if Kind.REACTOR in entry.kinds:
            script = entry.commands[0] if entry.commands else entry.distribution
            index = f"--index {entry.index_url} " if entry.index_url else ""
            ui.label(
                "A reactor runs beside your organization, as a service: ask your organization's admin. It runs with:"
            ).classes("text-sm opacity-80")
            copy_line(f"uvx {index}--from {requirement} {script}", "hub-reactor-command")
            if entry.links.documentation:
                ui.button(
                    "How to set it up", icon="menu_book", on_click=lambda: open_link(entry.links.documentation or "")
                ).props("flat no-caps").mark("hub-reactor-docs")


def _app_links(entries: list[CatalogEntry], label: str, marker: str, link: str = "hub-service-link") -> None:
    with ui.row().classes("items-center gap-1 flex-wrap text-sm").mark(marker):
        ui.label(label).classes("opacity-70")
        for other in entries:
            ui.button(other.title, on_click=lambda o=other: _open(o)).props("flat dense no-caps").mark(
                f"{link}-{other.name}"
            )


def services_section(entry: CatalogEntry, entries: list[CatalogEntry]) -> None:
    """The client services (D65) the app provides and needs, as its hub data says (V3-D43), with
    the other apps on each side: who uses it, who else provides it, who provides what it needs."""
    if not entry.services_provided and not entry.services_required:
        return
    others = [e for e in entries if e.name != entry.name]
    with ui.column().classes("gap-2").mark("hub-services"):
        ui.label("Services").classes("text-xl font-medium")
        for contract, title in entry.services_provided.items():
            with ui.column().classes("gap-0").mark(f"hub-service-provides-{contract}"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("output", color="positive")
                    ui.label(f"Provides: {title}")
                users = [e for e in others if contract in e.services_required]
                alternatives = [e for e in others if contract in e.services_provided]
                if users:
                    _app_links(users, "Used by", f"hub-service-users-{contract}")
                if alternatives:
                    _app_links(alternatives, "Also provided by", f"hub-service-alternatives-{contract}")
        for contract, title in entry.services_required.items():
            with ui.column().classes("gap-0").mark(f"hub-service-requires-{contract}"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("input")
                    ui.label(f"Needs: {title}")
                if contract.startswith("tgzr.edge.nice_client."):
                    ui.label("Provided by TGZR").classes("text-sm opacity-70").mark(f"hub-service-builtin-{contract}")
                    continue
                providers = [e for e in others if contract in e.services_provided]
                if providers:
                    _app_links(providers, "Provided by", f"hub-service-providers-{contract}")
                else:
                    ui.label("No app in the hub provides it").classes("text-sm text-warning").mark(
                        f"hub-service-unprovided-{contract}"
                    )


def _matches(pattern: str, name: str) -> bool:
    return fnmatch.fnmatchcase(name, pattern)


def actions_section(entry: CatalogEntry, entries: list[CatalogEntry]) -> None:
    """The actions (V3-D58) the package adds to other apps, with the apps offering the places
    they go; and the places this app offers, with the packages adding actions there (V3-D59)."""
    if not entry.actions and not entry.action_contexts:
        return
    others = [e for e in entries if e.name != entry.name]
    with ui.column().classes("gap-2").mark("hub-actions"):
        ui.label("Actions").classes("text-xl font-medium")
        for key, action in entry.actions.items():
            with ui.column().classes("gap-0").mark(f"hub-action-{key}"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("bolt", color="positive")
                    ui.label(f"Adds: {action.title}")
                hosts = [
                    e
                    for e in [entry, *others]
                    if any(_matches(p, c) for p in action.contexts for c in e.action_contexts)
                ]
                builtin = any(_matches(p, "manage.context") for p in action.contexts)
                if hosts:
                    _app_links(hosts, "In", f"hub-action-hosts-{key}", "hub-action-link")
                if builtin:
                    ui.label("In TGZR's Context page").classes("text-sm opacity-70").mark(f"hub-action-builtin-{key}")
                if not hosts and not builtin:
                    ui.label("For apps not in the hub: " + ", ".join(action.contexts)).classes(
                        "text-sm text-warning"
                    ).mark(f"hub-action-nohost-{key}")
        for name, context in entry.action_contexts.items():
            with ui.column().classes("gap-0").mark(f"hub-action-context-{name}"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("dashboard_customize")
                    ui.label(f"Offers a place for actions: {context.title or name}")
                fillers = [e for e in others if any(_matches(p, name) for a in e.actions.values() for p in a.contexts)]
                if fillers:
                    _app_links(fillers, "Actions from", f"hub-action-fillers-{name}", "hub-action-link")


def _find(name: str) -> CatalogEntry | None:
    src = source()
    return src.entry(name) or next((e for e in src.installed() if e.name == name), None)


@app.page("/app/{name}")
async def app_page(name: str) -> None:
    src = source()
    src.refresh()
    body = ui.column().classes("w-full max-w-5xl mx-auto gap-6 p-4")
    shown = _find(name)
    facts = await run.io_bound(org_facts, list(shown.permissions) if shown is not None else [])

    def draw() -> None:
        body.clear()
        entry = _find(name)
        with body:
            ui.button("Discover", icon="arrow_back", on_click=lambda: ui.navigate.to(app.url())).props(
                "flat no-caps"
            ).mark("hub-back")
            restart_banner()
            if entry is None:
                ui.label("This app is not available.").classes("text-lg opacity-70").mark("hub-unknown")
                return
            status = installer.get().status(entry.name)
            with ui.row().classes("w-full items-start no-wrap gap-6").mark("hub-app"):
                app_icon(entry, 112)
                with ui.column().classes("gap-1 min-w-0 grow"):
                    ui.label(entry.title).classes("text-3xl font-bold").mark("hub-app-title")
                    if entry.tagline:
                        ui.label(entry.tagline).classes("text-lg opacity-80").mark("hub-app-tagline")
                    if entry.deprecated:
                        with ui.row().classes("items-center gap-2 no-wrap text-warning").mark("hub-app-deprecated"):
                            ui.icon("warning")
                            ui.label(f"Deprecated: {entry.deprecated}")
                    with ui.row().classes("items-center gap-2 text-sm opacity-60"):
                        if entry.publisher:
                            ui.label(entry.publisher).classes("cursor-pointer hover:underline").on(
                                "click", lambda e=entry: ui.navigate.to(app.url(f"/publisher/{slug(e.publisher)}"))
                            ).tooltip("More from this publisher").mark("hub-app-publisher")
                        kinds = [KIND_LABELS[k] for k in entry.kinds if k in KIND_LABELS]
                        if kinds:
                            if entry.publisher:
                                ui.label("·")
                            ui.label(", ".join(kinds))
                    if not entry.installable:
                        org_side_panel(entry, facts)  # V3-D42: advertised, not installed here
                    else:
                        with ui.row().classes("mt-3"):
                            action_buttons(entry, status)
                        if status.state is not PackageState.PROVIDED:
                            dev_warning(status)
                    missing = missing_modules(entry, facts)
                    if missing:
                        ui.label(
                            f"Some of its pages need {', '.join(missing)}, which your organization does not have."
                        ).classes("text-sm text-warning").mark("hub-modules-warning")
            shots = [p for p in (src.asset(s) for s in entry.screenshots) if p is not None]
            if shots:
                with ui.scroll_area().classes("w-full h-80").mark("hub-screenshots"):
                    with ui.row().classes("no-wrap gap-4"):
                        for p in shots:
                            image(p).classes("h-72 rounded-xl shadow").style("width:auto;object-fit:contain")
            adds = entry.provides or _default_provides(entry)
            if adds:
                with ui.column().classes("gap-1").mark("hub-provides"):
                    ui.label("What it adds").classes("text-xl font-medium")
                    for line in adds:
                        with ui.row().classes("items-center gap-2"):
                            ui.icon("check_circle", color="positive")
                            ui.label(line)
            needs_section(entry, facts)
            services_section(entry, src.entries())
            actions_section(entry, src.entries())
            links = [
                (label, icon, getattr(entry.links, field))
                for field, label, icon in LINKS
                if getattr(entry.links, field)
            ]
            if links:
                with ui.row().classes("gap-2").mark("hub-links"):
                    for label, icon, url in links:
                        ui.button(label, icon=icon, on_click=lambda u=url: open_link(u)).props(
                            "outline rounded no-caps"
                        ).mark(f"hub-link-{label}")
            if entry.description:
                with ui.column().classes("w-full gap-1"):
                    ui.label("About").classes("text-xl font-medium")
                    ui.markdown(entry.description).classes("w-full").mark("hub-description")
            with ui.expansion("Details", icon="info").classes("w-full").mark("hub-details"):
                with ui.grid(columns="auto 1fr").classes("gap-x-6 gap-y-1 text-sm"):
                    rows = [
                        ("Kind", ", ".join(KIND_LABELS[k] for k in entry.kinds if k in KIND_LABELS)),
                        ("Version", entry.version),
                        ("Installed", (status.installed or "no") if entry.installable else ""),
                        ("Package", entry.distribution),
                        ("Licence", entry.license),
                        ("Python", entry.requires_python),
                        ("Org modules", ", ".join(entry.org_modules)),
                        ("Source", entry.index_url or "this computer"),
                        ("Source code", entry.links.source or ""),
                    ]
                    for label, value in rows:
                        if value:
                            ui.label(label).classes("opacity-60")
                            if label == "Installed" and status.editable:
                                with ui.column().classes("gap-0").mark("hub-installed-editable"):
                                    ui.label(f"{value} (editable, from {short_path(status.editable)})").classes(
                                        "break-all"
                                    )
                                    ui.label("Changes in that folder are used at the next restart.").classes(
                                        "opacity-60"
                                    )
                            else:
                                ui.label(value).classes("break-all")

    live(draw)


def _default_provides(entry: CatalogEntry) -> list[str]:
    out = []
    if Kind.APP in entry.kinds:
        out.append(
            "An app in your TGZR desktop" if len(entry.apps) < 2 else f"{len(entry.apps)} apps in your TGZR desktop"
        )
    if Kind.LOOK_AND_FEEL in entry.kinds:
        out.append("A new look for your TGZR desktop")
    if Kind.ORG_MODULE in entry.kinds:
        out.append("A module for your organization")
    if Kind.REACTOR in entry.kinds:
        out.append("A reactor: a service working beside your organization")
    if Kind.EXTENSION in entry.kinds and Kind.APP not in entry.kinds:
        if entry.actions:
            n = len(entry.actions)
            out.append("An action in other apps" if n == 1 else f"{n} actions in other apps")
        if entry.services_provided:
            out.append("Services other apps use")
        if not entry.actions and not entry.services_provided:
            out.append("An extension for other apps")
    return out


@app.page("/installed", title="Installed")
async def installed_page() -> None:
    src = source()
    src.refresh()
    with ui.column().classes("w-full max-w-5xl mx-auto gap-6 p-4"):
        page_title("Installed")
        body = ui.column().classes("w-full gap-4")

    def row(entry: CatalogEntry, status: PackageStatus) -> None:
        with ui.card().classes("w-full").mark(f"installed-{entry.name}"):
            with ui.row().classes("w-full items-center no-wrap gap-4"):
                with (
                    ui.row()
                    .classes("items-center no-wrap gap-4 grow min-w-0 cursor-pointer")
                    .on("click", lambda e=entry: _open(e))
                ):
                    app_icon(entry, 48)
                    with ui.column().classes("gap-0 min-w-0"):
                        ui.label(entry.title).classes("font-medium")
                        ui.label(entry.tagline).classes("text-sm opacity-70 line-clamp-1")
                action_buttons(entry, status)

    def draw() -> None:
        body.clear()
        inst = installer.get()
        catalog = {e.name: e for e in src.entries() if e.installable}
        mine, provided = [], []
        names = {e.name for e in src.installed()} | set(catalog)
        for name in sorted(names):
            status = inst.status(name)
            if status.state is PackageState.AVAILABLE:
                continue
            entry = catalog.get(name) or next(e for e in src.installed() if e.name == name)
            (provided if status.state is PackageState.PROVIDED else mine).append((entry, status))
        updates = [e for e, s in mine if is_newer(e.version, s.installed)]
        with body:
            restart_banner()
            if updates:
                ui.label(f"{len(updates)} update{'s' if len(updates) > 1 else ''} available").classes(
                    "text-lg font-medium"
                ).mark("hub-updates-count")
            ui.label("Your apps").classes("text-xl font-medium")
            if not mine:
                ui.label("You have not added any app yet. Find some in Discover.").classes("opacity-70").mark(
                    "hub-none-installed"
                )
            for entry, status in sorted(mine, key=lambda m: m[0].title.lower()):
                row(entry, status)
            if provided:
                ui.label("Provided for you").classes("text-xl font-medium")
                for entry, status in sorted(provided, key=lambda m: m[0].title.lower()):
                    row(entry, status)

    live(draw)


@app.page("/preferences", title="Preferences")
async def preferences_page() -> None:
    """The hub's options (more to come): for now, clearing its cache."""
    with ui.column().classes("w-full max-w-5xl mx-auto gap-6 p-4"):
        page_title("Preferences")
        with ui.card().classes("w-full").mark("hub-preferences-cache"):
            ui.label("Cache").classes("text-xl font-medium")
            ui.label(
                "The hub keeps what it read from your organization's package sources on this computer: "
                "the apps' descriptions, icons and screenshots. Clear it when an app does not look right: "
                "the hub then reads everything again."
            ).classes("opacity-80")

            def clear() -> None:
                why = source().clear_cache()
                _served.clear()
                if why:
                    ui.notify(why, type="warning")
                else:
                    ui.notify("Cache cleared: reading the package sources again.", type="positive")

            ui.button("Clear cache", icon="delete_sweep", on_click=clear).props("outline no-caps").mark(
                "hub-clear-cache"
            )


# -- widgets ------------------------------------------------------------------------------


@app.widget(
    "new_apps",
    title="New apps",
    icon="storefront",
    size=(2, 2),
    min_size=(2, 1),
    description="The newest apps in the hub.",
)
def new_apps_widget() -> None:
    entries = sorted((e for e in source().entries() if e.installable), key=lambda e: -e.seen_at)[:3]
    with ui.column().classes("w-full gap-2 p-2").mark("hub-widget-new"):
        ui.label("New apps").classes("font-medium")
        for e in entries:
            with ui.row().classes("items-center no-wrap gap-2 cursor-pointer").on("click", lambda e=e: _open(e)):
                app_icon(e, 32)
                ui.label(e.title).classes("truncate")
        if not entries:
            ui.label("Open the hub to find apps.").classes("opacity-60 text-sm")


@app.widget(
    "updates",
    title="App updates",
    icon="system_update",
    size=(1, 1),
    description="How many of your apps have an update.",
)
def updates_widget() -> None:
    inst = installer.get()
    count = 0
    for e in source().entries():
        if not e.installable:
            continue
        s = inst.status(e.name)
        if s.state is PackageState.INSTALLED and is_newer(e.version, s.installed):
            count += 1
    with (
        ui.column()
        .classes("w-full h-full items-center justify-center gap-0 cursor-pointer p-2")
        .on("click", lambda: ui.navigate.to(app.url("/installed")))
        .mark("hub-widget-updates")
    ):
        ui.label(str(count)).classes("text-3xl font-bold")
        ui.label("update" if count == 1 else "updates").classes("text-sm opacity-70")
