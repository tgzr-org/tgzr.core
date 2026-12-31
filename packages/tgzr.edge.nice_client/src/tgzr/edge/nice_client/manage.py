"""The builtin ``manage`` app: the client's own pages (client API 3).

==============================  ==================================================
``/apps/manage``                the org, who you are there, its modules
``/context``                    pick the current context (the header's picker opens it too)
``/modules``                    the installed modules
``/modules/{ns}``               one module: commands, queries, pages (allowed or not)
``/modules/{ns}/pages/{name}``  a module page: a remote_ui document, ``RemoteRenderer``
``/modules/{ns}/run/{kind}/{name}``  run a query or a command with a pydantic_ui form
``/environments``               this computer's environments (the agent's store: the
                                org clients' UI environments)
``/access``                     who has access to the current entity; grant, revoke
``/blobs``                      the org's blob store and its links (``org:blobs:read``)
``/org_relations``              the relations on ``org:self`` and the permissions they
                                grant (read-only, ``access:read``; V3-D84)
``/plugins``                    the apps, the refused plugins, the services
``/packages``                   your own packages (an overlay on the org's UI lock)
``/updates``                    the org's UI environment against the running one
``/preferences``                   the client's preferences (a user document)
``/themes_editor``              the theme editor
==============================  ==================================================

It provides the :class:`~.host.Host` service and the
:class:`~.installer.PackageInstaller` service, and keeps the ``context``,
``theme``, ``preferences`` and ``packages`` user documents. Built by
:func:`build_app` once per client (no module-level app).
"""

from __future__ import annotations

import html
import json
import platform
from typing import Any

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.actions import Action, ActionBar
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import ContextDocument, EntityRef
from tgzr.edge.nice_client.entity_path import ENTITY_PATH_CONTEXT
from tgzr.edge.nice_client.host import ClientHost, Host
from tgzr.edge.nice_client.installer import ClientInstaller, PackageInstaller
from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, ClientRuntime, io
from tgzr.edge.nice_client.schema_model import model_from_schema
from tgzr.edge.nice_client.services import ServicePriority, contract_name
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.edge.nice_client.ui_env import Phase, UserPackages
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm
from tgzr.libs.nice.tools.themes import ThemeEditor, ThemeSwitcher
from tgzr.orgs.contract.builtins import access, blobs, entities
from tgzr.orgs.contract.builtins import org as org_contract

__all__ = ["ManagePreferences", "ThemeDocument", "build_app", "entity_object"]


class ActionsDocument(BaseModel):
    """The ``manage/actions`` user document: the actions this user switched off (V3-D58)."""

    disabled: list[str] = Field(default_factory=list[str])


class ThemeDocument(BaseModel):
    """The user's themes: a ``ThemeManager`` config (None: the defaults)."""

    config: dict[str, Any] | None = None


class ManagePreferences(BaseModel):
    """The user's preferences of the client, on the Preferences page."""

    theme_selector_in_header: bool = Field(default=True, description="Show the theme selector in the header")


class HeaderPrefs:
    """What the header shows, kept up to date with the preferences (the header binds to it)."""

    def __init__(self) -> None:
        self.theme_selector = True
        self.revision = 0


def entity_object(entity: EntityRef | None) -> str:
    """The access object of a context: ``entity:<id>``, ``org:self`` without one."""
    return f"entity:{entity.id}" if entity is not None else "org:self"


def _option_with_tooltip(tips: dict[str, str]) -> str:
    """The ``option`` slot of a ``ui.select``: the label, and ``tips[label]`` in a tooltip."""
    tip = html.escape(f"({json.dumps(tips)})[props.opt.label]")
    return f"""
        <q-item v-bind="props.itemProps">
            <q-item-section><q-item-label v-text="props.opt.label"></q-item-label></q-item-section>
            <q-tooltip v-if="{tip}" anchor="center right" self="center left"><span v-text="{tip}"></span></q-tooltip>
        </q-item>
    """


def _table(rows: list[dict[str, Any]], columns: list[str], marker: str, key: str | None = None) -> ui.table:
    return (
        ui.table(
            columns=[
                {"name": c, "label": c.replace("_", " ").capitalize(), "field": c, "align": "left"} for c in columns
            ],
            rows=[
                {c: _cell(r.get(c)) for c in [*columns, *([key] if key and key not in columns else [])]} for r in rows
            ],
            row_key=key or columns[0],
        )
        .classes("w-full")
        .mark(marker)
    )


def _cell(v: Any) -> Any:
    return v if v is None or isinstance(v, str | int | float | bool) else json.dumps(v, default=str)


def _dump(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_dump(v) for v in value]
    return value


async def _home_section(runtime: ClientRuntime) -> None:
    """This computer's tgzr: the home, the dev repo, the versions (the agent's install, this
    client's environment)."""
    from ._version import __version__

    agent: dict[str, Any] = {}
    if runtime.agent is not None:
        try:
            agent = await io(runtime.agent.client.health)
        except Exception:  # noqa: BLE001 - shown as unknown
            agent = {}
    with ui.column().classes("gap-1").mark("home"):
        ui.label("Home").classes("text-lg")
        ui.label(f"Home: {runtime.home or 'none'}").mark("home-dir")
        ui.label(f"Dev repo: {runtime.dev_repo or 'none'}").mark("home-dev-repo")
        if runtime.agent is None:
            ui.label("Agent: none (not started by the TGZR agent)").mark("home-agent")
        elif not agent:
            ui.label("Agent: not answering").mark("home-agent")
        else:
            versions: dict[str, str] = dict(agent.get("versions") or {})
            # tgzr.edge.desktop: the only window until 0.401.6
            windows = {"tgzr.edge.desktop_qt": "Qt", "tgzr.edge.desktop_rust": "Rust", "tgzr.edge.desktop": "Qt"}
            for dist, window in windows.items():
                if dist in versions:
                    ui.label(f"tgzr {versions.pop(dist)} ({window} window)").mark("home-tgzr")
            versions.pop("tgzr.edge.agent", None)
            python = f" (Python {agent['python']})" if agent.get("python") else ""
            ui.label(f"Agent {agent.get('version', '?')}{python}").mark("home-agent")
            for name, v in sorted(versions.items()):
                ui.label(f"{name} {v}")
        env = "the dev repo's" if runtime.lock_hash == "dev" else (runtime.lock_hash[:12] or "unknown")
        ui.label(f"This client: tgzr.edge.nice_client {__version__} (Python {platform.python_version()})").mark(
            "home-client"
        )
        ui.label(f"UI environment: {env}").mark("home-ui-env")


def build_app() -> NiceApp:
    app = NiceApp(
        "manage",
        title="Manage",
        description="The org, your context, its environments and access, plugins and updates.",
        icon="settings",
    )
    app.provide(PackageInstaller, ClientInstaller, priority=ServicePriority.DEFAULT)
    app.provide(Host, ClientHost, priority=ServicePriority.DEFAULT)

    @app.on_org_events("settings.Value")
    def _settings_changed(_events: list[Any]) -> None:
        """Settings changed somewhere in the org (V3-D49): app.context.settings reads again."""
        app.context.runtime.settings_cache.clear()

    @app.startup
    def _watch_updates() -> None:
        """The header's update chip follows the org without a visit to Updates."""
        runtime = app.context.runtime
        if runtime.ui_env is not None and runtime.window != "headless":
            runtime.ui_env.watch()

    theme_document = app.document("theme", ThemeDocument)
    preferences_document = app.document("preferences", ManagePreferences)
    context_document = app.document("context", ContextDocument)
    packages_document = app.document("packages", UserPackages)
    actions_document = app.document("actions", ActionsDocument)

    # -- actions (V3-D58) -----------------------------------------------------------------

    context_actions = app.action_context(
        "context", kind="toolbar", item=EntityRef, title="Context page", description="Actions on the current context"
    )
    app.action_context(  # placed by tgzr.edge.nice_client.entity_path, in every app (client API 3.5)
        ENTITY_PATH_CONTEXT.split(".", 1)[1],
        kind="menu",
        item=EntityRef,
        title="An entity in a path",
        description="Each code of an entity's path (EntityPath): a right click, or the arrow after the last one",
    )

    def disabled_actions() -> set[str]:
        try:
            return set(actions_document.load().disabled)
        except DocumentInvalid:
            return set()

    @app.setup
    def _wire_actions() -> None:
        app.context.manager.actions.disabled_ids = disabled_actions

    @app.on_context_change
    def _context_actions(_entity: Any) -> None:
        """The actions on the page follow the context (their item)."""
        app.context.manager.actions.refresh_elements()

    @actions_document.on_change
    def _actions_switched(_value: Any) -> None:
        app.context.manager.actions.refresh_elements()

    header_prefs = HeaderPrefs()
    app.theme_document = theme_document  # type: ignore[attr-defined]  # the UI restores the themes from it
    app.packages_document = packages_document  # type: ignore[attr-defined]

    def rt() -> ClientRuntime:
        return app.context.runtime

    def current_preferences() -> tuple[ManagePreferences, str | None]:
        try:
            return preferences_document.load(), None
        except DocumentInvalid as e:
            return ManagePreferences(), str(e)

    def preferences_changed(_value: Any = None) -> None:
        value = current_preferences()[0]
        header_prefs.theme_selector = value.theme_selector_in_header
        header_prefs.revision += 1

    preferences_document.on_change(preferences_changed)

    @app.setup
    def _setup() -> None:
        preferences_changed()
        rt().context.bind_document(context_document)
        if rt().ui_env is not None:
            rt().ui_env.packages_document = packages_document  # type: ignore[union-attr]

    # -- header -------------------------------------------------------------------------

    @app.header
    def header(shown: NiceApp, path: str) -> None:
        update_tag()  # the context is the entity browser's (widget:entity_browser:context)
        with ui.element("div").bind_visibility_from(header_prefs, "theme_selector").mark("header-theme-selector"):
            app.render_widget("widget:manage:theme_selector")

    @app.widget("theme_selector", title="Theme", icon="palette", description="Pick the theme and the mode.")
    def theme_selector() -> None:
        if rt().theme_manager is not None:
            ThemeSwitcher(rt().theme_manager, on_edit=lambda: ui.navigate.to(app.url("/themes_editor")))  # type: ignore[arg-type]

    @app.widget("update_tag", title="Update tag", icon="system_update", description="A chip while an update waits.")
    def update_tag() -> None:
        env = rt().ui_env
        if env is None:
            return
        tag = (
            ui.chip(
                "update available",
                icon="system_update",
                color="orange",
                on_click=lambda: ui.navigate.to(app.url("/updates")),
            )
            .props("dense")
            .mark("update-tag")
        )
        seen = {"version": -1}

        def show() -> None:
            seen["version"] = env.version
            built = env.phase is Phase.BUILT
            available = env.status is not None and env.status.update_available
            tag.set_text("restart to update" if built else "update available")
            tag.set_visibility(available or built)

        def tick() -> None:
            if env.version != seen["version"]:
                show()

        show()
        ui.timer(POLL_INTERVAL, tick)

    # -- overview -----------------------------------------------------------------------

    @app.page("/", title="Overview")
    async def overview() -> None:
        s = rt().require_session()
        ok, info = await rt().fetch(s.org_info)
        if not ok:
            return
        ok, me = await rt().fetch(s.me_cached)
        if not ok:
            return
        ui.label("Overview").classes("text-2xl")
        with ui.row().classes("gap-12"):
            with ui.column().classes("gap-1"):
                ui.label("Org").classes("text-lg")
                ui.label(f"Organization: {info.get('organization', '')}").mark("organization")
                ui.label(f"URL: {rt().org_url}")
                ui.label(f"tgzr.orgs.org {info.get('version', '?')} (module API {info.get('module_api', '?')})")
                ui.label(f"Client API {CLIENT_API_VERSION}; window: {rt().host_kind}").mark("client-api")
            with ui.column().classes("gap-1"):
                ui.label("You").classes("text-lg")
                ui.label(f"Subject: {me.get('subject', '')}").mark("whoami")
                ui.label(f"Groups: {', '.join(me.get('groups', [])) or 'none'}").mark("groups")
                ui.label(f"Org relations: {', '.join(me.get('relations', [])) or 'none'}").mark("relations")
            await _home_section(rt())
        entity = rt().context.entity
        ui.label(f"Context: {entity.label if entity else 'none'}").classes("mt-4").mark("overview-context")

    # -- context ------------------------------------------------------------------------

    @app.page("/context", title="Context")
    async def context_page() -> None:
        s = rt().require_session()
        state = rt().context
        ui.label("Context").classes("text-2xl")
        current = ui.label("").classes("text-lg").mark("context-current")

        def show_current() -> None:
            current.set_text(f"Current: {state.entity.label}" if state.entity else "Current: none")

        show_current()
        with ui.row().classes("gap-2 items-center"):
            ui.button("Clear", icon="clear", on_click=lambda: (state.set(None), show_current())).props("flat").mark(
                "context-clear"
            )
            ActionBar(context_actions, item=lambda: state.entity).mark("context-actions")
        if state.recent:
            ui.label("Recent").classes("text-lg mt-2")
            with ui.row().classes("gap-2 flex-wrap"):
                for r in state.recent:
                    ui.chip(r.label, on_click=lambda _e=None, r=r: (state.set(r), show_current())).mark(
                        f"context-recent-{r.code}"
                    )

        ui.label("Browse").classes("text-lg mt-2")
        crumbs = ui.row().classes("items-center gap-1").mark("context-crumbs")
        listing = ui.column().classes("w-full gap-1").mark("context-children")
        trail: list[EntityRef] = []

        def path_of(row: Any) -> str:
            return " / ".join([*(t.code for t in trail), row.code])

        async def open_level(parent: EntityRef | None) -> None:
            ok, rows = await rt().fetch(s.q, entities.children, {"parent_id": parent.id if parent else None})
            crumbs.clear()
            with crumbs:
                ui.link("Org", "#").on("click", lambda: go_to(-1)).mark("context-crumb-root")
                for i, t in enumerate(trail):
                    ui.label("/")
                    ui.link(t.code, "#").on("click", lambda _e=None, i=i: go_to(i))
            listing.clear()
            if not ok:
                return
            with listing:
                if not rows:
                    ui.label("Nothing below.").classes("opacity-60").mark("context-empty")
                for row in rows:
                    ref = EntityRef.from_row(row, path_of(row))
                    with ui.row().classes("items-center gap-2"):
                        ui.button(icon="chevron_right", on_click=lambda _e=None, ref=ref: down(ref)).props(
                            "flat dense round"
                        ).mark(f"context-open-{row.code}")
                        ui.label(f"{row.code} ({row.type})").classes("min-w-[12rem]")
                        ui.button("Pick", on_click=lambda _e=None, ref=ref: pick(ref)).props("dense outline").mark(
                            f"context-pick-{row.code}"
                        )

        async def down(ref: EntityRef) -> None:
            trail.append(ref)
            await open_level(ref)

        async def go_to(index: int) -> None:
            del trail[index + 1 :]
            await open_level(trail[-1] if trail else None)

        def pick(ref: EntityRef) -> None:
            state.set(ref)
            show_current()
            ui.notify(f"Context: {ref.label}")

        search = ui.input("Search (code or name)").classes("w-64").mark("context-search")
        results = ui.column().classes("gap-1").mark("context-results")

        async def do_search() -> None:
            results.clear()
            if not search.value:
                return
            ok, rows = await rt().fetch(s.q, entities.search, {"text": search.value})
            if not ok:
                return
            with results:
                for row in rows:
                    ok, chain = await rt().fetch(s.q, entities.path, {"id": row.id})
                    label = " / ".join(r.code for r in chain) if ok else row.code
                    ref = EntityRef.from_row(row, label)
                    ui.button(label, on_click=lambda _e=None, ref=ref: pick(ref)).props("flat dense no-caps").mark(
                        f"context-result-{row.code}"
                    )

        search.on("keydown.enter", do_search)
        await open_level(None)

    # -- modules ------------------------------------------------------------------------

    @app.page("/attention", title="Attention")
    async def attention_page() -> None:
        """What the number on this org's badge (the rail, Orgs Connections) counts: each
        installed module's part (``org.attention``)."""
        session = rt().require_session()
        ui.label("Attention").classes("text-2xl")
        ui.label(
            "The number on this org's badge, in the TGZR window's rail and in Orgs Connections: "
            "what each installed module counts for you."
        ).classes("opacity-70")
        body = ui.column().classes("w-full gap-2").mark("attention-body")

        async def show() -> None:
            ok, answer = await rt().fetch(session.query, org_contract.attention, {})
            if not ok:
                return
            ok, modules = await rt().fetch(session.modules)
            descriptions = {m["namespace"]: m.get("description", "") for m in (modules or [])} if ok else {}
            apps = {a.name: a for a in app.context.manager.with_main_page()}
            body.clear()
            with body:
                ui.label(f"{answer.count}").classes("text-5xl font-medium").mark("attention-total")
                if not answer.by_module:
                    ui.label("No installed module counts anything for you.").classes("opacity-60").mark(
                        "attention-none"
                    )
                for ns, count in sorted(answer.by_module.items(), key=lambda kv: (-kv[1], kv[0])):
                    detail = answer.details.get(ns)
                    with ui.row().classes("items-center gap-3").mark(f"attention-row-{ns}"):
                        ui.badge(str(count), color="accent" if count else "grey").mark(f"attention-count-{ns}")
                        with ui.column().classes("gap-0"):
                            ui.label(ns).classes("font-medium")
                            if (detail and detail.count and detail.text) or descriptions.get(ns):
                                ui.label(
                                    detail.text if detail and detail.count and detail.text else descriptions[ns]
                                ).classes("text-sm opacity-70")
                        if ns in apps:
                            page = detail.page if detail and detail.page else "/"
                            ui.link(f"Open {apps[ns].title}", apps[ns].url(page)).mark(f"attention-open-{ns}")
                ui.label(
                    "Modules not listed count nothing. The badge is asked again shortly after something happens "
                    "in the org; while this client runs, an app may also set it itself."
                ).classes("text-sm opacity-60 mt-2")

        ui.button("Refresh", icon="refresh", on_click=show).props("flat").mark("attention-refresh")
        await show()

    @app.page("/modules", title="Modules")
    async def modules_page() -> None:
        ok, modules = await rt().fetch(rt().require_session().modules)
        if not ok:
            return
        ui.label("Modules").classes("text-2xl")
        table = _table(modules, ["namespace", "version", "publisher", "description"], "modules")
        table.on("rowClick", lambda e: ui.navigate.to(app.url(f"/modules/{e.args[1]['namespace']}")))

    @app.page("/modules/{namespace}")
    async def module_page(namespace: str) -> None:
        ok, m = await rt().fetch(rt().require_session().module, namespace)
        if not ok:
            return
        if m is None:
            ui.label(f"No module '{namespace}' on this org.").classes("text-negative").mark("unknown-module")
            return
        ui.label(m["namespace"]).classes("text-2xl").mark("module-title")
        if m.get("description"):
            ui.label(m["description"]).classes("opacity-80")
        ui.label(f"Version {m.get('version')}, published by {m.get('publisher')}")

        def allowed(flag: bool) -> str:
            return "allowed" if flag else "denied"

        ui.label("Pages").classes("text-lg mt-4")
        for p in m["pages"]:
            if p["allowed"]:
                ui.link(p["name"], app.url(f"/modules/{namespace}/pages/{p['name']}")).mark(f"page-{p['name']}")
            else:
                ui.label(f"{p['name']} (denied)").classes("opacity-60")
        if not m["pages"]:
            ui.label("none").classes("opacity-60")

        ui.label("Commands").classes("text-lg mt-4")
        for c in m.get("commands", []):
            with ui.row().classes("items-center gap-2"):
                ui.label(c["command"]).classes("min-w-[18rem]")
                ui.label(c.get("description", "")).classes("opacity-70")
                if c["allowed"]:
                    ui.link("Run", app.url(f"/modules/{namespace}/run/command/{c['command']}")).mark(
                        f"run-command-{c['command']}"
                    )
                else:
                    ui.label(allowed(False)).classes("text-negative")
        ui.label("Queries").classes("text-lg mt-4")
        for q in m.get("queries", []):
            with ui.row().classes("items-center gap-2"):
                ui.label(q["query"]).classes("min-w-[18rem]")
                ui.label(q.get("description", "")).classes("opacity-70")
                if q["allowed"]:
                    ui.link("Run", app.url(f"/modules/{namespace}/run/query/{q['query']}")).mark(
                        f"run-query-{q['query']}"
                    )
                else:
                    ui.label(allowed(False)).classes("text-negative")

    @app.page("/modules/{namespace}/pages/{name}")
    async def module_page_view(namespace: str, name: str) -> None:
        from tgzr.libs.nice.tools.remote_ui import RemoteRenderer, RemoteUIError

        s = rt().require_session()
        ok, doc = await rt().fetch(s.module_page, namespace, name)
        if not ok:
            return
        token = await io(s.tokens.access_token)
        renderer = RemoteRenderer(base_url=rt().org_url, headers={"Authorization": f"Bearer {token}"})
        with ui.column().classes("w-full").mark("module-page"):
            try:
                renderer.render(doc)
            except RemoteUIError as e:
                ui.label(f"This page cannot be shown: {e}").classes("text-negative").mark("module-page-error")

    @app.page("/modules/{namespace}/run/{kind}/{name}")
    async def run_page(namespace: str, kind: str, name: str) -> None:
        s = rt().require_session()
        ok, m = await rt().fetch(s.module, namespace)
        if not ok or m is None:
            return
        items = m.get("commands" if kind == "command" else "queries", [])
        item = next((i for i in items if i.get(kind) == name), None)
        if item is None:
            ui.label(f"No {kind} {name!r} in {namespace}.").classes("text-negative").mark("unknown-item")
            return
        ui.label(name).classes("text-2xl").mark("run-title")
        if item.get("description"):
            ui.label(item["description"]).classes("opacity-70")
        schema = item.get("payload_schema" if kind == "command" else "params_schema") or {}
        model = model_from_schema(schema, name.replace(".", "_"))
        aggregate = ui.input("Aggregate id (empty: a new one)").classes("w-96").mark("run-aggregate")
        aggregate.set_visibility(kind == "command" and not item.get("creates", False))
        result = ui.column().classes("w-full").mark("run-result")

        async def submit(value: BaseModel) -> None:
            payload = value.model_dump(mode="json", by_alias=True, exclude_none=True)
            result.clear()
            with result:
                try:
                    if kind == "command":
                        answer = await io(lambda: s.c(name, payload, aggregate_id=aggregate.value or None))
                    else:
                        answer = await io(lambda: s.q(name, payload))
                except (QueryFailed, OrgUnavailable, NotSignedIn) as e:
                    ui.label(str(e)).classes("text-negative").mark("run-error")
                    return
                ui.code(json.dumps(_dump(answer), indent=2, default=str), language="json").classes("w-full").mark(
                    "run-json"
                )

        PydanticForm(model, on_submit=submit, submit_label="Run" if kind == "query" else "Execute").mark("run-form")

    # -- environments -------------------------------------------------------------------

    @app.page("/environments", title="Environments")
    async def environments_page() -> None:
        ui.label("This computer's environments").classes("text-2xl")
        agent = rt().agent
        if agent is None:
            ui.label("This client was not started by the agent: no environment store.").classes("opacity-60")
            return
        try:
            envs = await io(agent.environments)
        except Exception as e:  # noqa: BLE001 - the agent is optional here
            ui.label(f"The agent cannot list them: {e}").classes("opacity-60")
        else:
            _table(envs, ["hash", "size_mb", "pinned", "last_used"], "env-store")

    # -- access -------------------------------------------------------------------------

    @app.page("/access", title="Access")
    async def access_page() -> None:
        s = rt().require_session()
        obj = entity_object(rt().context.entity)
        ui.label("Access").classes("text-2xl")
        ui.label(f"Who has access to {obj}").mark("access-object")
        ok, holders = await rt().fetch(s.q, access.who, {"object": obj})
        if not ok:
            return
        with ui.column().classes("w-full gap-1").mark("access-holders"):
            if not holders:
                ui.label("Nobody holds a relation here.").classes("opacity-60")
            for h in holders:
                with ui.row().classes("items-center gap-2"):
                    ui.label(f"{h.subject}").classes("min-w-[16rem]").mark(f"holder-{h.subject}")
                    ui.label(h.relation)
                    if h.inherited_from:
                        ui.label(f"inherited from {h.inherited_from}").classes("opacity-60")
                    else:
                        ui.button(icon="delete", on_click=lambda _e=None, h=h: revoke(h)).props(
                            "flat dense round"
                        ).mark(f"revoke-{h.subject}-{h.relation}")

        async def revoke(h: access.Holder) -> None:
            try:
                await io(s.c, access.revoke, {"object": h.object, "relation": h.relation, "subject": h.subject})
            except QueryFailed as e:
                ui.notify(f"Not revoked: {e}", type="negative")
                return
            ui.navigate.reload()

        async def grant(value: access.Grant) -> None:
            try:
                await io(s.c, access.grant, value)
            except QueryFailed as e:
                ui.notify(f"Not granted: {e}", type="negative")
                return
            ui.navigate.reload()

        ui.label("Grant").classes("text-lg mt-4")
        PydanticForm(
            access.Grant.model_construct(object=obj, relation="viewer", subject=""),
            on_submit=grant,
            submit_label="Grant",
        ).mark("access-grant")

    # -- blobs --------------------------------------------------------------------------

    @app.page("/blobs", title="Blobs")
    async def blobs_page() -> None:
        from tgzr.libs.nice.controls.blob_views import blobs_view

        s = rt().require_session()
        ui.label("Blobs").classes("text-2xl")
        ui.label(
            "Files the org keeps for modules, and where each one is used. Objects no link refers to are not listed."
        ).classes("opacity-70")
        error = ui.label("").classes("text-negative").mark("blobs-error")

        async def run_query(ref: Any, params: dict[str, Any]) -> dict[str, Any] | None:
            error.set_text("")
            try:
                answer = await io(s.q, ref, params)
            except QueryFailed as e:
                status = getattr(e.problem, "status", 0)
                if status == 403:
                    error.set_text("You cannot see the org's blobs: it needs the org:blobs:read permission.")
                else:
                    error.set_text(f"The org refused: {e}")
                return None
            except NotSignedIn:
                rt().signed_out()
                return None
            except OrgUnavailable as e:
                error.set_text(f"The org is unavailable: {e}")
                return None
            return answer.model_dump(mode="json")

        await blobs_view(
            lambda: run_query(blobs.blob_store, {}),
            lambda params: run_query(blobs.blob_links, params),
        )

    # -- org relations (V3-D84) -------------------------------------------------------------

    @app.page("/org_relations", title="Org relations")
    async def org_relations_page() -> None:
        s = rt().require_session()
        ui.label("Org relations").classes("text-2xl")
        ui.label(
            "Org-level permissions come through relations on org:self, built in or declared by modules. "
            "Org admins change them in the admin UI's Access page."
        ).classes("opacity-70")
        error = ui.label("").classes("text-negative").mark("org-relations-error")
        try:
            relations = await io(s.q, access.org_relations, {})
            permissions = await io(s.q, access.permissions, {})
        except QueryFailed as e:
            forbidden = getattr(e.problem, "status", 0) == 403
            error.set_text("You cannot read the org's access: it needs access:read." if forbidden else str(e))
            return
        except NotSignedIn:
            rt().signed_out()
            return
        except OrgUnavailable as e:
            error.set_text(f"The org is unavailable: {e}")
            return
        _table(
            [
                {
                    "relation": r.relation,
                    "title": r.title + ("" if r.installed else " (relation not installed)"),
                    "module": r.module,
                    "grants": "every permission"
                    if r.relation == "admin"
                    else ", ".join(g.permission + (" (override)" if g.overridden else "") for g in r.permissions),
                    "holders": ", ".join(r.holders),
                }
                for r in relations
            ],
            ["relation", "title", "module", "grants", "holders"],
            "org-relations",
        )
        ui.label("Permissions").classes("text-lg mt-4")
        _table(
            [
                {
                    "permission": r.permission,
                    "org": ", ".join(r.org),
                    "entity": ", ".join(r.entity),
                    "override": "yes" if r.overridden else "",
                }
                for r in permissions
            ],
            ["permission", "org", "entity", "override"],
            "org-permissions",
        )

    # -- plugins ------------------------------------------------------------------------

    @app.page("/plugins", title="Plugins")
    def plugins_page() -> None:
        manager = app.context.manager
        ui.label("Apps").classes("text-2xl")
        _table(
            [
                {
                    "name": p.app.name,
                    "title": p.app.title,
                    "distribution": p.distribution,
                    "version": p.version,
                    "client_api": p.app.client_api,
                }
                for p in manager.report.loaded
            ],
            ["name", "title", "distribution", "version", "client_api"],
            "plugins-loaded",
        )
        ui.label(f"This client provides client API {CLIENT_API_VERSION}.").classes("opacity-70")
        ui.label("Refused").classes("text-lg mt-4")
        if manager.report.refused:
            _table(
                [
                    {"entry_point": r.entry_point, "distribution": r.distribution, "reason": r.reason}
                    for r in manager.report.refused
                ],
                ["entry_point", "distribution", "reason"],
                "plugins-refused",
            )
        else:
            ui.label("none").classes("opacity-60").mark("plugins-none-refused")
        ui.label("Services").classes("text-lg mt-4")
        _table(
            [
                {"contract": contract_name(c), "provider": p.provider, "priority": p.priority.name}
                for c, p in manager.resolution.bindings.items()
            ],
            ["contract", "provider", "priority"],
            "services",
        )
        ui.label("Action packages").classes("text-lg mt-4")
        registry = manager.actions
        if registry.packages:
            _table(
                [
                    {"name": p.name, "actions": ", ".join(a.id for a in p.actions), "client_api": p.client_api}
                    for p in registry.packages.values()
                ],
                ["name", "actions", "client_api"],
                "action-packages",
            )
        else:
            ui.label("none").classes("opacity-60").mark("action-packages-none")
        if registry.refused_packages:
            ui.label("Refused action packages").classes("text-lg mt-4")
            _table(
                [{"name": n, "reason": r} for n, r in registry.refused_packages.items()],
                ["name", "reason"],
                "action-packages-refused",
            )

    @app.page("/actions", title="Actions")
    def actions_page() -> None:
        """Every action by app, where it shows and its errors, with a switch per action for this user; all
        of them, or those of the chosen apps, in the chosen contexts, or both."""
        registry = app.context.manager.actions
        ui.label("Actions").classes("text-2xl")
        ui.label(
            "Actions are commands other packages add to the apps' pages. Switch off those you do not want: "
            "it follows you to your other computers."
        ).classes("opacity-70")

        def switch(full_id: str, on: bool) -> None:
            current = disabled_actions()
            current.discard(full_id) if on else current.add(full_id)
            actions_document.save(ActionsDocument(disabled=sorted(current)))
            registry.refresh_elements()

        actions = sorted(registry.actions(), key=lambda a: a.full_id)
        if not actions:
            ui.label("No action is installed.").classes("opacity-60").mark("actions-empty")
        titles = {name: package.title for name, package in registry.packages.items() if package.title}
        titles |= {found.name: found.title for found in app.context.manager.apps}
        icons = {found.name: found.icon for found in app.context.manager.apps}
        providers = {a.provider: f"{titles.get(a.provider, 'Action package')} ({a.provider})" for a in actions}
        contexts = {n: n for n in registry.contexts()}
        about = {n: ": ".join(filter(None, (c.title, c.description))) for n, c in registry.contexts().items()}
        chosen: dict[str, set[str]] = {"app": set(), "context": set()}

        def choose(which: str, values: list[str] | None) -> None:
            chosen[which] = set(values or ())
            rows.refresh()

        if actions:
            with ui.row().classes("items-start gap-4"):
                for which, label, options in (("app", "App", providers), ("context", "Context", contexts)):
                    select = ui.select(
                        dict(sorted(options.items(), key=lambda o: o[1].lower())),
                        label=label,
                        multiple=True,
                        with_input=True,
                        clearable=True,
                        on_change=lambda e, which=which: choose(which, e.value),
                    )
                    select.props("dense outlined use-chips").classes("w-96").mark(f"actions-filter-{which}")
                    if which == "context":
                        select.add_slot("option", _option_with_tooltip(about))

        @ui.refreshable
        def rows() -> None:
            shown = [
                a
                for a in actions
                if (not chosen["app"] or a.provider in chosen["app"])
                and (not chosen["context"] or not chosen["context"].isdisjoint(registry.targets(a)))
            ]
            if actions and any(chosen.values()):
                ui.label(f"{len(shown)} of {len(actions)} actions").classes("text-xs opacity-70").mark("actions-count")
            off = disabled_actions()  # read again: a switch may have changed since the page opened
            with ui.column().classes("w-full gap-1").mark("actions-list"):
                for provider in sorted({a.provider for a in shown}, key=lambda p: providers[p].lower()):
                    with ui.row().classes("items-center gap-2 no-wrap mt-3").mark(f"actions-group-{provider}"):
                        ui.icon(icons.get(provider, "extension")).classes("text-lg opacity-70")
                        ui.label(providers[provider]).classes("text-base font-medium")
                    for a in shown:
                        if a.provider == provider:
                            action_row(a, a.full_id not in off)

        def action_row(a: Action, on: bool) -> None:
            stat = registry.stat(a)
            targets = registry.targets(a)
            with ui.row().classes("items-center gap-3 w-full no-wrap").mark(f"actions-row-{a.full_id}"):
                ui.switch(value=on, on_change=lambda e: switch(a.full_id, bool(e.value))).mark(
                    f"actions-switch-{a.full_id}"
                )
                ui.icon(a.icon or "bolt")
                with ui.column().classes("gap-0 min-w-0 flex-1"):
                    ui.label(f"{a.title}").classes("font-medium")
                    where = ", ".join(targets) if targets else "no installed context (" + ", ".join(a.contexts) + ")"
                    ui.label(f"{a.full_id} · {where}").classes("text-xs opacity-70").mark(f"actions-where-{a.full_id}")
                    if stat.errors:
                        ui.label(f"{stat.errors} error(s), last: {stat.last_error}").classes(
                            "text-xs text-negative"
                        ).mark(f"actions-error-{a.full_id}")

        rows()
        ui.label("Action contexts").classes("text-lg mt-4")
        _table(
            [
                {
                    "context": c.full_name,
                    "kind": c.kind,
                    "item": c.item.__name__ if c.item is not None else "",
                    "title": c.title,
                }
                for c in registry.contexts().values()
            ],
            ["context", "kind", "item", "title"],
            "action-contexts",
        )

    # -- packages and updates -----------------------------------------------------------

    @app.page("/packages", title="Packages")
    async def packages_page() -> None:
        env = rt().ui_env
        ui.label("Your packages").classes("text-2xl")
        if env is None:
            ui.label("Installing packages is turned off for this client.").mark("packages-off")
            return
        ui.label("Installed for you on top of your organization's apps, on each of your computers.").classes(
            "opacity-70"
        )
        text = (
            ui.textarea("One requirement per line", value="\n".join(env.user_packages()))
            .classes("w-96")
            .mark("packages-text")
        )
        note = ui.label(env.note).mark("packages-note")

        async def save() -> None:
            try:
                note.set_text(await io(env.set_user_packages, (text.value or "").splitlines()))
            except (ValueError, RuntimeError) as e:
                note.set_text(f"Not saved: {e}")
            await follow()

        async def restart() -> None:
            try:
                await io(env.restart)
            except RuntimeError as e:
                note.set_text(str(e))

        ui.button("Save", on_click=save).props("color=primary").mark("packages-save")
        # After a change: the agent builds the new environment in the background; once it
        # is ready, Restart uses it (a restart before that would start the old one again).
        with ui.row().classes("items-center gap-2").mark("packages-next") as next_row:
            spinner = ui.spinner(size="1.5em")
            next_label = ui.label("")
            restart_button = (
                ui.button("Restart", icon="restart_alt", on_click=restart)
                .props("color=primary")
                .mark("packages-restart")
            )
        next_row.set_visibility(False)

        async def follow() -> None:
            try:
                state, why = await io(env.next_state)
            except OrgUnavailable as e:
                state, why = "unavailable", str(e)
            next_row.set_visibility(state != "none")
            spinner.set_visibility(state == "building")
            restart_button.set_visibility(state == "ready")
            next_label.classes(remove="text-negative")
            if state == "building":
                next_label.set_text("Installing your packages on this computer...")
            elif state == "ready":
                next_label.set_text("Ready: restart to use them.")
            elif state == "failed":
                next_label.set_text(f"They could not be installed: {why}")
                next_label.classes("text-negative")
            elif state == "unavailable":
                next_label.set_text(f"Cannot follow the installation: {why}")
                next_label.classes("text-negative")
            timer.active = state in ("building", "unavailable")

        timer = ui.timer(2.0, follow, active=False)
        await follow()  # back on the page after a change

    @app.page("/updates", title="Updates")
    async def updates_page() -> None:
        env = rt().ui_env
        ui.label("Updates").classes("text-2xl")
        if env is None:
            ui.label("Updates are turned off for this client.").mark("updates-off")
            return

        @ui.refreshable
        async def content() -> None:
            message.set_text("")
            ok, status = await rt().fetch(env.check)
            if not ok:
                return
            waits = status.update_failed and bool(status.approvals)
            timer.active = env.installing
            if env.installing:
                with ui.row().classes("items-center gap-2").mark("updates-building"):
                    ui.spinner(size="1.5em")
                    ui.label("Installing the update on this computer...")
            elif waits:
                with ui.card().classes("w-full max-w-3xl").mark("updates-approval"):
                    ui.label("The update waits for your approval").classes("text-lg")
                    ui.label("It installs packages from addresses you have not approved on this computer:")
                    for index in status.approvals:
                        ui.label(index["url"]).classes("break-all").mark("updates-approval-index")
                    button = ui.button("Approve...", icon="verified_user", on_click=lambda: approve(button))
                    button.props("color=primary").mark("updates-approve")
            ui.label(f"Running: {status.running or 'unknown'}").mark("updates-running")
            ui.label(f"Your organization's: {status.org_lock or 'none (see the conflicts)'}").mark("updates-org")
            for c in status.conflicts:
                ui.label(f"Conflict: {c.get('message', c)}").classes("text-negative").mark("updates-conflict")
            if env.installing or waits:
                pass  # said above
            elif status.update_failed:
                ui.label(
                    "An update could not be installed on this computer: this client keeps running the "
                    "current version. Tell your organization's admin:"
                ).classes("text-negative").mark("updates-failed")
                for lock_hash, why in status.failed.items():
                    ui.label(f"{lock_hash[:12]}: {why or 'no reason recorded'}").classes("text-sm break-all").mark(
                        "updates-failed-reason"
                    )
            elif status.update_available:
                ui.label("An update is available.").mark("updates-available")
            elif status.restart_ready:
                ui.label("A new version is ready: restart to use it.").mark("updates-pending")
            else:
                ui.label("Up to date.").mark("updates-none")
            _table(status.plugins, ["name", "version", "requirement"], "updates-plugins")
            ui.button("Restart", on_click=restart).props("color=primary").mark("updates-restart").set_visibility(
                not env.installing
                and not status.update_failed
                and (status.update_available or status.restart_ready or env.phase is Phase.BUILT)
            )

        async def follow() -> None:
            try:
                state, _why = await io(env.next_state)
            except OrgUnavailable as e:
                message.set_text(f"Cannot follow the installation: {e}")
                return
            if state != "building":
                await content.refresh()

        async def approve(button: ui.button) -> None:
            button.disable()
            message.set_text("Answer in the TGZR window.")
            try:
                approved = await io(env.ask_approval)
            except RuntimeError as e:
                message.set_text(f"Not approved: {e}")
                button.enable()
                return
            if approved:
                await content.refresh()
            else:
                message.set_text("Not approved: this client keeps running the current version.")
                button.enable()

        async def restart() -> None:
            try:
                await io(env.restart)
            except RuntimeError as e:
                message.set_text(str(e))

        message = ui.label("").mark("updates-message")
        timer = ui.timer(2.0, follow, active=False)  # out of the content: a refresh deletes that
        await content()

    # -- preferences and themes ------------------------------------------------------------

    @app.page("/preferences", title="Preferences")
    def preferences_page() -> None:
        ui.label("Preferences").classes("text-2xl")
        value, error = current_preferences()
        if error:
            ui.label(f"Your saved preferences cannot be read ({error}): the defaults are shown.").classes(
                "text-warning"
            ).mark("preferences-invalid")

        def save(new: ManagePreferences) -> None:
            preferences_document.save(new)
            preferences_changed()
            ui.notify("Saved", type="positive")

        PydanticForm(value, on_submit=save).mark("preferences-form")

    @app.page("/themes_editor")
    def themes_editor() -> None:
        if rt().theme_manager is not None:
            ThemeEditor(rt().theme_manager)  # type: ignore[arg-type]

    return app
