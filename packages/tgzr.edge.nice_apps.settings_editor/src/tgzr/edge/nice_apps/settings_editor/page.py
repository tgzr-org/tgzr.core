"""The Settings page (V3-D74, settings.md "The Settings app").

A tab per key (``settings.keys``); a splitter: the entity tree (the org root first, children
loaded on expand, the open key's levels marked from ``settings.overrides``) and the key at the
selected level, as one of three views:

- **Form:** a row per field with its value and its origin chip (``settings.effective``); the chip
  unfolds the field's cascade (``settings.levels``). Set here / Edit / Reset to inherited are
  staged; Save sends them at once, after a diff, with an optional message.
- **Cascade:** fields against levels, the winning value highlighted, the overridden struck.
- **Compare:** the level's children against the fields (``settings.effective_many``).

The URL holds the state (``?entity=&key=&view=``, replaced as it changes). Write access is
asked (``access.check``), never guessed. With staged edits, the org's changes only refresh the
tree's marks: the Save dialog says which staged field changed meanwhile.

Read your writes: the settings reads after a save, a bulk reset or the org's events wait for
the projections to reach that log position (``min_position``). A projection still lagging after
the org's wait answers 503 ``projection_lagging``, which the client raises as ``OrgUnavailable``:
shown like the other failures.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any

from nicegui import ui
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.address import push_address
from tgzr.edge.nice_client.entity_path import EntityPath
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.edge.nice_client.settings_editors import Editor, EditorInvalid, Hints, make_editor
from tgzr.edge.nice_client.settings_schema import FieldInfo, choices_of, fields_of, format_value
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.orgs.contract.builtins import access, entities, settings
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR, EntityRef, EntityRow
from tgzr.orgs.contract.builtins.settings import (
    EffectiveSettings,
    KeyRow,
    LevelRow,
    OverrideRow,
    SettingsKeyAt,
)

from .app import Prefs, View, app, compare_toolbar, key_toolbar, page_url, prefs, state

ROOT = "org:self"
ORG_LABEL = "Organization"
# A query lagging behind its min_position: the org's 503 projection_lagging, retried by the
# session, then raised as OrgUnavailable.
FAILURES = (QueryFailed, OrgUnavailable, NotSignedIn)
TAB_FILTER_FROM = 8  # more keys than this: a filter above the tabs
COMPARE_LIMIT = 1000

VIEWS: dict[str, str] = {"form": "Form", "cascade": "Cascade", "compare": "Compare"}

# The tree's header: the code, a badge counting the fields set there, a dot for levels below
# that set some (on a collapsed node), dimmed where the key cannot be set (its ``levels``).
TREE_HEADER = """
<div class="row items-center no-wrap q-gutter-x-xs" :class="props.node.dim ? 'opacity-40' : ''">
  <span>{{ props.node.label }}</span>
  <q-badge v-if="props.node.here" color="primary" rounded :label="props.node.here" />
  <q-icon v-if="props.node.below && !props.expanded" name="circle" size="8px" color="primary"
    class="opacity-60"><q-tooltip>Set below</q-tooltip></q-icon>
</div>
"""

CASCADE_CELL = """
<q-td :props="props" :class="props.col.name === props.row._win ? 'text-weight-bold text-primary'
  : (props.row._struck.includes(props.col.name) ? 'line-through opacity-50'
  : (props.row._adds.includes(props.col.name) ? 'text-primary' : ''))">{{ props.value }}</q-td>
"""

COMPARE_CELL = """
<q-td :props="props" :class="props.row._set.includes(props.col.name) ? 'text-weight-bold text-primary' : ''">
  {{ props.value }}</q-td>
"""


def _placeholder(parent: str) -> dict[str, Any]:
    return {"id": f"{parent}#loading", "label": "…", "placeholder": True}


def _load_prefs() -> Prefs:
    try:
        return prefs.load()
    except DocumentInvalid:  # damaged, or written by another version of the app: the defaults
        return Prefs()


def _inherited_map(levels: Sequence[LevelRow], name: str) -> tuple[dict[str, Any], dict[str, str]]:
    """A map field's entries from the levels given (above the shown one), and the level of each:
    an entry's fields replace field by field, operation lists add up."""
    out: dict[str, Any] = {}
    origins: dict[str, str] = {}
    for lv in levels:
        value = lv.values.get(name)
        if not isinstance(value, Mapping):
            continue
        for key, entry in value.items():
            if isinstance(entry, Mapping) and isinstance(out.get(key), Mapping):
                merged = dict(out[key])
                for f, v in entry.items():
                    merged[f] = [*merged[f], *v] if isinstance(v, list) and isinstance(merged.get(f), list) else v
                out[key] = merged
            else:
                out[key] = entry
            origins[key] = lv.label
    return out, origins


class SettingsPage:
    """One open page: the selected level, key and view, the staged edits."""

    def __init__(self, session: Any, keys: list[KeyRow], level: str | None, key: str, view: View) -> None:
        self.s = session
        self.keys = {k.name: k for k in keys}
        self.level = level  # an entity id; None: the org root
        self.key = key
        self.view: View = view
        # staged edits of (level, key): values set here, fields reset to inherited
        self.sets: dict[str, Any] = {}
        self.unsets: set[str] = set()
        self.base_here: dict[str, Any] = {}  # what the level held when the first edit was staged
        self.editors: dict[str, Editor] = {}
        self.open_cascades: set[str] = set()
        # what the last render read
        self.effective: EffectiveSettings | None = None
        self.levels: list[LevelRow] = []
        self.chain: list[EntityRow] = []
        self.writable: tuple[bool, str] = (False, "")
        self.overrides: list[OverrideRow] = []
        self.hint_rows: dict[str, list[Any]] = {}
        # the tree
        self.nodes: dict[str, dict[str, Any]] = {}
        self.loaded: set[str] = set()
        self.expanded: set[str] = {ROOT}
        self.seen = (state.changes, state.entities)
        self.busy = False
        self.key_bar: ActionBar | None = None
        self.compare_bar: ActionBar | None = None
        self.compare_table: ui.table | None = None
        self._tab_guard = False

    # -- what is shown ----------------------------------------------------------------------

    @property
    def key_row(self) -> KeyRow:
        return self.keys[self.key]

    @property
    def fields(self) -> list[FieldInfo]:
        return fields_of(self.key_row.schema_)

    @property
    def here(self) -> str:
        return self.level or ROOT

    @property
    def staged(self) -> int:
        return len(self.sets) + len(self.unsets)

    def level_ref(self) -> EntityRef | None:
        if self.level is None or not self.chain:
            return None
        row = self.chain[-1]
        return EntityRef.from_row(row, PATH_SEPARATOR.join(r.code for r in self.chain))

    def level_label(self) -> str:
        return self.chain[-1].code if self.level and self.chain else ORG_LABEL

    def key_item(self) -> SettingsKeyAt:
        return SettingsKeyAt(key=self.key, at=self.level_ref(), has_changes=bool(self.staged))

    def url(self) -> str:
        return page_url(self.level, self.key, self.view)

    async def _q(self, ref: Any, params: Any = None, at: int | None = None) -> Any:
        """A query; ``at``: an org log position its projections reach first (read your writes)."""
        return await io(partial(self.s.q, min_position=at or None), ref, params)

    # -- building ---------------------------------------------------------------------------

    async def build(self) -> None:
        with ui.column().classes("w-full gap-2").mark("se-page"):
            tabs_row = ui.column().classes("w-full gap-0")
            with tabs_row:
                if len(self.keys) > TAB_FILTER_FROM:
                    ui.input("Filter the keys", on_change=lambda e: self._filter_tabs(e.value)).props(
                        "dense clearable"
                    ).classes("w-64").mark("se-tab-filter")
                with (
                    ui.tabs(value=self.key, on_change=self._tab_changed)
                    .props("dense align=left no-caps")
                    .classes("w-full") as self.tabs
                ):
                    self.tab_items = {
                        k.name: ui.tab(k.name, label=k.title).mark(f"se-tab-{k.name}") for k in self.keys.values()
                    }
            with ui.splitter(value=28).classes("w-full").style("min-height: 70vh") as splitter:
                with splitter.before:
                    self.tree = (
                        ui.tree([], on_select=self._tree_selected, on_expand=self._tree_expanded)
                        .props("dense no-transition selected-color=primary")
                        .classes("w-full pr-2")
                        .mark("se-tree")
                    )
                    self.tree.add_slot("default-header", TREE_HEADER)
                with splitter.after:
                    self.pane = ui.column().classes("w-full gap-3 pl-3").mark("se-pane")
        await self._build_tree()
        await self._refresh_marks()
        await self.render()
        ui.timer(POLL_INTERVAL, self._follow)

    def _filter_tabs(self, text: str | None) -> None:
        text = (text or "").strip().lower()
        for name, tab in self.tab_items.items():
            row = self.keys[name]
            tab.set_visibility(not text or text in row.title.lower() or text in name.lower())

    def _replace_url(self) -> None:
        push_address(self.url(), replace=True)

    # -- the tree ---------------------------------------------------------------------------

    def _node(self, row: EntityRow) -> dict[str, Any]:
        node = self.nodes.get(row.id)
        if node is None:
            node = {"id": row.id, "children": [_placeholder(row.id)]}
            self.nodes[row.id] = node
        node.update(label=row.code, top=row.parent_id is None, type=row.type)
        return node

    async def _load_children(self, parent: str, at: int | None = None) -> None:
        rows: list[EntityRow] = (
            await self._q(entities.children, {"parent_id": None if parent == ROOT else parent}, at) or []
        )
        self.nodes[parent]["children"] = [self._node(r) for r in rows]
        self.loaded.add(parent)

    async def _build_tree(self) -> None:
        root = {"id": ROOT, "label": ORG_LABEL, "top": False, "children": []}
        self.nodes = {ROOT: root}
        await self._load_children(ROOT)
        if self.level is not None:
            await self._reveal(self.level)
        self.tree.expand(sorted(self.expanded))
        self.tree.select(self.here)
        self._push_tree()

    def _push_tree(self) -> None:
        """Give the tree its nodes again: its props hold a copy, not these dicts."""
        self.tree.props["nodes"] = [self.nodes[ROOT]]
        self.tree.update()

    async def _reveal(self, entity_id: str) -> None:
        """Load and expand the levels above an entity, so the tree shows it."""
        try:
            chain: list[EntityRow] = await io(self.s.q, entities.path, {"id": entity_id}) or []
        except FAILURES:
            return
        for row in chain[:-1]:
            if row.id not in self.loaded:
                if row.id not in self.nodes:
                    return  # not under a loaded level (moved meanwhile)
                await self._load_children(row.id)
            self.expanded.add(row.id)

    async def _reload_tree(self, at: int | None = None) -> None:
        """Entities changed: read the loaded levels' children again (their subtrees kept)."""
        for parent in [ROOT, *sorted(self.loaded - {ROOT})]:
            if parent in self.nodes:
                try:
                    await self._load_children(parent, at)
                except FAILURES:
                    continue
        self._apply_marks()

    def _apply_marks(self) -> None:
        here = {r.level: len(r.fields) for r in self.overrides}
        below: set[str] = set()
        for r in self.overrides:
            if r.level != ROOT:
                below.update(r.ancestors)
                below.add(ROOT)
        levels = self.key_row.levels if self.key in self.keys else "all"
        for node_id, node in self.nodes.items():
            node["here"] = here.get(node_id, 0)
            node["below"] = node_id in below
            node["dim"] = node_id != ROOT and (levels == "org" or (levels == "top_level" and not node.get("top")))
        self._push_tree()

    async def _refresh_marks(self, at: int | None = None) -> None:
        try:
            self.overrides = await self._q(settings.settings_overrides, {"key": self.key}, at) or []
        except FAILURES:
            self.overrides = []
        self._apply_marks()

    async def _tree_expanded(self, e: Any) -> None:
        now = set(e.value or [])
        added = now - self.expanded
        self.expanded = now
        for node_id in added:
            if node_id in self.nodes and node_id not in self.loaded:
                try:
                    await self._load_children(node_id)
                except FAILURES as err:
                    ui.notify(f"Cannot list the children: {err}", type="warning")
        if added:
            self._apply_marks()

    async def _tree_selected(self, e: Any) -> None:
        picked = e.value
        if picked is None or picked not in self.nodes or picked == self.here:
            self.tree.select(self.here)  # clicking the selected node again keeps it
            return
        if not await self.select(None if picked == ROOT else picked):
            self.tree.select(self.here)

    # -- changing what is shown -------------------------------------------------------------

    async def _discard_ok(self) -> bool:
        if not self.staged:
            return True
        with ui.dialog() as dialog, ui.card().mark("se-discard-dialog"):
            ui.label(f"Discard {self.staged} unsaved change(s) to {self.key_row.title} at {self.level_label()}?")
            with ui.row():
                ui.button("Discard", icon="delete", on_click=lambda: dialog.submit(True)).mark("se-discard-yes")
                ui.button("Keep editing", on_click=lambda: dialog.submit(False)).props("flat").mark("se-discard-no")
        answer = await dialog
        dialog.delete()
        return bool(answer)

    def _clear_staged(self) -> None:
        self.sets, self.unsets, self.base_here, self.editors = {}, set(), {}, {}

    async def select(self, level: str | None) -> bool:
        """Show another level (None: the org root); False when the user kept their edits."""
        if level == self.level:
            return True
        if not await self._discard_ok():
            return False
        self._clear_staged()
        self.open_cascades.clear()
        self.level = level
        if level is not None and level not in self.nodes:
            await self._reveal(level)
            self.tree.expand(sorted(e for e in self.expanded if e in self.nodes))
        self.tree.select(self.here)
        self._push_tree()
        self._replace_url()
        await self.render()
        return True

    async def _tab_changed(self, e: Any) -> None:
        if self._tab_guard or e.value == self.key or e.value not in self.keys:
            return
        if not await self._discard_ok():
            self._tab_guard = True
            self.tabs.set_value(self.key)
            self._tab_guard = False
            return
        self._clear_staged()
        self.open_cascades.clear()
        self.key = e.value
        self._replace_url()
        await self._refresh_marks()
        await self.render()

    async def _view_changed(self, e: Any) -> None:
        if e.value == self.view or e.value not in VIEWS:
            return
        self._capture()
        self.view = e.value
        self._replace_url()
        await io(prefs.save, Prefs(view=e.value))
        await self.render()

    async def _follow(self) -> None:
        if (state.changes, state.entities) == self.seen or self.busy:
            return
        entities_changed = state.entities != self.seen[1]
        self.seen = (state.changes, state.entities)
        at = state.position  # the last event received: the reads see it
        if entities_changed:
            await self._reload_tree(at)
        await self._refresh_marks(at)
        if not self.staged:  # staged edits are kept as typed: Save says what changed meanwhile
            await self.render(at)

    # -- staging ----------------------------------------------------------------------------

    def _capture(self, strict: bool = False) -> None:
        """Keep the editors' values in the staged edits (an invalid one: the last valid value,
        or raised when ``strict``)."""
        for name, editor in self.editors.items():
            try:
                self.sets[name] = editor.value()
            except EditorInvalid:
                if strict:
                    raise

    def _here_values(self) -> dict[str, Any]:
        for lv in self.levels:
            if lv.level == self.here:
                return dict(lv.values)
        return {}

    def _start_staging(self) -> None:
        if not self.staged:
            self.base_here = self._here_values()

    async def _set_here(self, info: FieldInfo) -> None:
        self._capture()
        self._start_staging()
        here = self._here_values()
        if info.name in here:
            start = here[info.name]
        elif info.cascading:  # this level's own operations or entries: none yet
            start = [] if info.kind in ("requirements", "env") else {}
        else:
            start = self.effective.values.get(info.name, info.default) if self.effective else info.default
        self.unsets.discard(info.name)
        self.sets[info.name] = start
        await self.render()

    async def _reset(self, info: FieldInfo) -> None:
        self._capture()
        self._start_staging()
        self.sets.pop(info.name, None)
        self.unsets.add(info.name)
        await self.render()

    async def _undo(self, info: FieldInfo) -> None:
        self._capture()
        self.sets.pop(info.name, None)
        self.unsets.discard(info.name)
        self.editors.pop(info.name, None)
        await self.render()

    async def _discard(self) -> None:
        self._clear_staged()
        await self.render()

    async def _rerender_kept(self) -> None:
        """A choice changed (``x-tgzr-choices``): draw again, so a form chosen by it follows."""
        self._capture()
        await self.render()

    # -- saving -----------------------------------------------------------------------------

    async def _save(self) -> None:
        try:
            self._capture(strict=True)
        except EditorInvalid as e:
            ui.notify(str(e), type="negative")
            return
        try:
            fresh: list[LevelRow] = await io(
                self.s.q, settings.settings_levels, {"entity_id": self.level, "key": self.key}
            )
        except FAILURES as e:
            ui.notify(f"Not saved: {e}", type="negative")
            return
        now = next((dict(lv.values) for lv in fresh if lv.level == self.here), {})
        touched = set(self.sets) | self.unsets
        changed_elsewhere = sorted(f for f in touched if now.get(f) != self.base_here.get(f))
        below = [
            r
            for r in self.overrides
            if r.level != self.here and (self.level is None or self.level in r.ancestors) and touched & set(r.fields)
        ]
        titles = {f.name: f.title for f in self.fields}
        with ui.dialog() as dialog, ui.card().classes("w-[40rem]").mark("se-save-dialog"):
            ui.label(f"Save {self.key_row.title} at {self.level_label()}").classes("text-lg")
            for name, value in self.sets.items():
                old = (
                    format_value(self.base_here[name])
                    if name in self.base_here
                    else f"inherited {format_value(self.effective.values.get(name) if self.effective else None)}"
                )
                with ui.row().classes("items-baseline gap-2").mark(f"se-diff-{name}"):
                    ui.label(titles.get(name, name)).classes("font-medium")
                    ui.label(old).classes("line-through opacity-60")
                    ui.icon("arrow_forward", size="xs")
                    ui.label(format_value(value, 200)).classes("text-primary")
            for name in sorted(self.unsets):
                with ui.row().classes("items-baseline gap-2").mark(f"se-diff-{name}"):
                    ui.label(titles.get(name, name)).classes("font-medium")
                    ui.label("reset to inherited").classes("text-primary")
            if changed_elsewhere:
                ui.label(
                    "Changed at this level by someone else since you started: "
                    + ", ".join(titles.get(f, f) for f in changed_elsewhere)
                    + ". Saving replaces their values."
                ).classes("text-warning").mark("se-save-conflict")
            if below:
                names = ", ".join(r.label for r in below[:10]) + (" …" if len(below) > 10 else "")
                ui.label(
                    f"{len(below)} level(s) below set these fields themselves and keep their value: {names}"
                ).classes("text-sm opacity-80").mark("se-save-below")
            message = (
                ui.input("Message (optional)").props("maxlength=500 counter").classes("w-full").mark("se-save-message")
            )
            ui.label("The message is kept forever: write no personal data.").classes("text-xs opacity-60")
            error = ui.label().classes("text-negative").mark("se-save-error")
            error.set_visibility(False)
            saved_at: list[int] = []  # the commands' log positions: the reads after wait for them

            async def send() -> None:
                text = message.value or ""
                try:
                    if self.sets:
                        values = dict(self.sets)
                        done = await io(
                            self.s.c,
                            settings.set_settings,
                            {"entity_id": self.level, "key": self.key, "values": values, "message": text},
                        )
                        saved_at.append(done.position)
                    if self.unsets:
                        done = await io(
                            self.s.c,
                            settings.unset_settings,
                            {"entity_id": self.level, "key": self.key, "fields": sorted(self.unsets), "message": text},
                        )
                        saved_at.append(done.position)
                except FAILURES as e:
                    error.text = str(e)
                    error.set_visibility(True)
                    return
                dialog.submit(True)

            with ui.row():
                ui.button("Save", icon="check", on_click=send).mark("se-save-send")
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
        saved = await dialog
        dialog.delete()
        if saved:
            self._clear_staged()
            ui.notify(f"{self.key_row.title} saved", type="positive")
            at = max(saved_at, default=None)
            await self._refresh_marks(at)
            await self.render(at)

    # -- the pane ---------------------------------------------------------------------------

    async def _read(self, at: int | None = None) -> None:
        """What the pane shows; ``at``: a log position the settings reads see (read your writes)."""
        where = {"entity_id": self.level, "key": self.key}
        self.effective = await self._q(settings.effective_settings, where, at)
        self.levels = await self._q(settings.settings_levels, where, at) or []
        self.chain = (await self._q(entities.path, {"id": self.level}, at) or []) if self.level else []
        obj = f"entity:{self.level}" if self.level else ROOT
        check = await io(self.s.q, access.check, {"permission": self.key_row.write, "object": obj})
        self.writable = (bool(check.allowed), str(check.reason))
        if self.key_row.levels == "top_level" and len(self.chain) > 1:
            self.writable = (False, f"{self.key_row.title} is set on the organization or a top-level entity only")
        if self.key_row.levels == "org" and self.level:
            self.writable = (False, f"{self.key_row.title} is set on the organization only")
        self.hint_rows = {}
        for query in dict.fromkeys(q for info in self.fields for q in info.queries()):
            try:
                self.hint_rows[query] = list(await io(self.s.q, query, {}) or [])
            except FAILURES:
                pass  # the module is gone: the field is edited as JSON, the entry name typed

    async def render(self, at: int | None = None) -> None:
        """Read and draw the pane; ``at``: a log position the reads wait for (read your writes)."""
        if self.busy:
            return
        self.busy = True
        try:
            await self._render(at)
        finally:
            self.busy = False

    async def _render(self, at: int | None = None) -> None:
        self.editors = {}
        try:
            await self._read(at)
        except FAILURES as e:
            self.pane.clear()
            with self.pane:
                ui.label(f"{self.key_row.title}: {e}").classes("text-negative").mark("se-error")
            return
        self.pane.clear()
        with self.pane:
            self._header()
            if self.view == "form":
                self._form()
            elif self.view == "cascade":
                self._cascade()
            else:
                await self._compare(at)

    def _header(self) -> None:
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            if self.level and self.chain:
                EntityPath(self.s, self.chain, on_pick=lambda ref: self.select(ref.id), marker="se-path")
            else:
                ui.label(ORG_LABEL).classes("text-lg").mark("se-path-org")
            ui.space()
            ui.toggle(VIEWS, value=self.view, on_change=self._view_changed).props("dense no-caps").mark("se-view")
        with ui.column().classes("gap-0"):
            ui.label(self.key_row.title).classes("text-xl").mark("se-key-title")
            if self.key_row.description:
                ui.label(self.key_row.description).classes("opacity-70")
        with ui.row().classes("w-full items-center gap-2"):
            self.key_bar = ActionBar(key_toolbar, item=self.key_item)
            ui.space()
            if self.staged:
                ui.label(f"{self.staged} unsaved change(s)").classes("text-warning").mark("se-staged")
                ui.button("Save…", icon="save", on_click=self._save).mark("se-save")
                ui.button("Discard", icon="undo", on_click=self._discard).props("flat").mark("se-discard")
        allowed, reason = self.writable
        if not allowed:
            with ui.row().classes("items-center gap-2 opacity-80").mark("se-readonly"):
                ui.icon("lock", size="xs")
                ui.label(f"Read only: {reason}")
                if self.key_row.levels == "top_level" and len(self.chain) > 1:
                    top = self.chain[0]
                    ui.button(f"Set on {top.code}", on_click=partial(self.select, top.id)).props("flat dense").mark(
                        "se-goto-top"
                    )
                if self.key_row.levels == "org" and self.level:
                    ui.button("Set on the organization", on_click=partial(self.select, None)).props("flat dense").mark(
                        "se-goto-org"
                    )
        if self.effective is not None:
            for ig in self.effective.ignored:
                ui.label(f"Skipped: {ig.field} set on {ig.label} ({ig.reason})").classes("text-warning text-sm").mark(
                    f"se-ignored-{ig.field}"
                )

    # Form ---------------------------------------------------------------------------------

    def _origin(self, info: FieldInfo) -> tuple[str, str]:
        """The origin chip's text and icon."""
        if info.name in self.unsets:
            return "reset on save", "undo"
        if info.name in self.sets:
            return "set here (unsaved)", "edit"
        src = self.effective.sources.get(info.name) if self.effective else None
        if src is None:
            return "default", "radio_button_unchecked"
        if src.level == self.here:
            return "set here", "place"
        return f"from {src.label}", "north"

    def _toggle_cascade(self, name: str) -> None:
        self._capture()
        self.open_cascades.symmetric_difference_update({name})
        self.pane.clear()
        with self.pane:
            self._header()
            self._form()

    def _value_of(self, name: str) -> Any:
        if name in self.sets:
            return self.sets[name]
        return self.effective.values.get(name) if self.effective else None

    def _form(self) -> None:
        allowed = self.writable[0]
        hints = Hints(rows=self.hint_rows, value_of=self._value_of)
        above = [lv for lv in self.levels if lv.level != self.here]
        with ui.column().classes("w-full gap-0").mark("se-form"):
            for info in self.fields:
                self._field_row(info, allowed, hints, above)

    def _field_row(self, info: FieldInfo, allowed: bool, hints: Hints, above: list[LevelRow]) -> None:
        name = info.name
        set_here = bool(self.effective and (src := self.effective.sources.get(name)) and src.level == self.here)
        with ui.column().classes("w-full gap-1 py-2 border-b border-gray-500/20").mark(f"se-field-{name}"):
            with ui.row().classes("w-full items-start gap-3 no-wrap"):
                with ui.column().classes("w-48 gap-0 shrink-0"):
                    ui.label(info.title).classes("font-medium")
                    if info.description:
                        ui.label(info.description).classes("text-xs opacity-60")
                with ui.column().classes("grow gap-1"):
                    if name in self.sets:
                        inherited, origins = _inherited_map(above, name) if info.kind == "map" else ({}, {})
                        self.editors[name] = make_editor(
                            info,
                            self.sets[name],
                            f"se-edit-{name}",
                            hints,
                            inherited=inherited,
                            origins=origins,
                            on_change=self._rerender_kept,
                        )
                    else:
                        self._show_value(info)
                text, icon = self._origin(info)
                ui.chip(text, icon=icon, on_click=partial(self._toggle_cascade, name)).props(
                    "outline dense clickable"
                ).tooltip("Where the value comes from: click for each level").mark(f"se-origin-{name}")
                if allowed:
                    with ui.row().classes("gap-0 no-wrap shrink-0"):
                        if name in self.sets or name in self.unsets:
                            ui.button(icon="undo", on_click=partial(self._undo, info)).props(
                                "flat dense round"
                            ).tooltip("Undo").mark(f"se-undo-{name}")
                        else:
                            ui.button(icon="edit", on_click=partial(self._set_here, info)).props(
                                "flat dense round"
                            ).tooltip("Edit here" if set_here else "Set here").mark(f"se-set-{name}")
                            if set_here:
                                ui.button(icon="restart_alt", on_click=partial(self._reset, info)).props(
                                    "flat dense round"
                                ).tooltip("Reset to inherited").mark(f"se-reset-{name}")
            if name in self.open_cascades:
                self._field_cascade(info)

    def _show_value(self, info: FieldInfo) -> None:
        name = info.name
        value = self._value_of(name)
        if info.kind == "map" and isinstance(value, Mapping) and value:
            origins = self.effective.entry_sources.get(name, {}) if self.effective else {}
            for key, entry in value.items():
                with ui.row().classes("items-baseline gap-2").mark(f"se-entry-{name}-{key}"):
                    ui.label(str(key)).classes("font-medium")
                    ui.label(format_value(entry)).classes("text-sm")
                    if key in origins:
                        ui.label(f"from {origins[key].label}").classes("text-xs opacity-60")
            return
        if info.kind == "choices":
            rows = self.hint_rows.get(str(info.hint.get("query", "")), [])
            label = choices_of(rows, info.hint, value).get(value, value) if rows else value
            ui.label(format_value(label)).mark(f"se-value-{name}")
            return
        ui.label(format_value(value, 200) if value not in ([], {}) else "none").classes(
            "break-all" if info.kind != "simple" else ""
        ).mark(f"se-value-{name}")

    def _field_cascade(self, info: FieldInfo) -> None:
        name = info.name
        src = self.effective.sources.get(name) if self.effective else None
        setting = [(i, lv) for i, lv in enumerate(self.levels) if name in lv.values]
        winner = setting[-1][0] if (setting and src is not None) else None
        with ui.column().classes("w-full gap-0 pl-52").mark(f"se-cascade-{name}"):
            if not setting:
                ui.label(f"Set at no level: the default, {format_value(info.default)}").classes("text-sm opacity-70")
            for i, lv in setting:
                with ui.row().classes("items-baseline gap-2"):
                    if lv.level is not None and lv.level != self.here:
                        target = None if lv.level == ROOT else lv.level
                        ui.link(lv.label).on("click", partial(self.select, target)).classes("cursor-pointer")
                    else:
                        ui.label(lv.label + (" (here)" if lv.level == self.here else ""))
                    style = (
                        "text-primary"
                        if info.cascading
                        else ("text-weight-bold text-primary" if i == winner else "line-through opacity-50")
                    )
                    ui.label(("adds " if info.cascading else "") + format_value(lv.values[name], 200)).classes(
                        f"text-sm {style}"
                    ).mark(f"se-cascade-{name}-{i}")
            if setting and not info.cascading:
                ui.label(f"default: {format_value(info.default)}").classes("text-xs line-through opacity-40")

    # Cascade ------------------------------------------------------------------------------

    def _cascade(self) -> None:
        columns = [
            {"name": "field", "label": "Field", "field": "field", "align": "left"},
            {"name": "default", "label": "Default", "field": "default", "align": "left"},
        ]
        for i, lv in enumerate(self.levels):
            who = f"{lv.changed_by_name}, " if lv.changed_by_name else ""
            when = f" · {who}{lv.changed_at:%Y-%m-%d}" if lv.changed_at else ""
            columns.append({"name": f"l{i}", "label": f"{lv.label}{when}", "field": f"l{i}", "align": "left"})
        rows = []
        for info in self.fields:
            name = info.name
            src = self.effective.sources.get(name) if self.effective else None
            row: dict[str, Any] = {"id": name, "field": info.title, "default": format_value(info.default)}
            setting = []
            for i, lv in enumerate(self.levels):
                if name in lv.values:
                    row[f"l{i}"] = format_value(lv.values[name])
                    setting.append(f"l{i}")
                else:
                    row[f"l{i}"] = ""
            if info.cascading:
                row["_win"], row["_struck"], row["_adds"] = "", [], setting
            else:
                win = setting[-1] if (setting and src is not None) else "default"
                row["_win"] = win
                row["_struck"] = [c for c in ["default", *setting] if c != win]
                row["_adds"] = []
            rows.append(row)
        table = ui.table(columns=columns, rows=rows, row_key="id").props("dense flat wrap-cells").classes("w-full")
        table.add_slot("body-cell", CASCADE_CELL)
        table.mark("se-cascade")

    # Compare ------------------------------------------------------------------------------

    async def _compare(self, at: int | None = None) -> None:
        try:
            children: list[EntityRow] = await self._q(entities.children, {"parent_id": self.level}, at) or []
        except FAILURES as e:
            ui.label(str(e)).classes("text-negative").mark("se-error")
            return
        if not children:
            ui.label(f"{self.level_label()} has no children to compare.").classes("opacity-70").mark("se-compare-empty")
            return
        shown = children[:COMPARE_LIMIT]
        try:
            many: list[EffectiveSettings] = (
                await self._q(settings.effective_many, {"entity_ids": [c.id for c in shown], "key": self.key}, at) or []
            )
        except FAILURES as e:
            ui.label(str(e)).classes("text-negative").mark("se-error")
            return
        by_id = {e.entity_id: e for e in many}
        fields = self.fields
        columns = [{"name": "code", "label": "Entity", "field": "code", "align": "left", "sortable": True}]
        columns += [{"name": f.name, "label": f.title, "field": f.name, "align": "left"} for f in fields]
        rows = []
        for child in shown:
            eff = by_id.get(child.id)
            if eff is None:
                continue  # the key cannot be read there
            row: dict[str, Any] = {"id": child.id, "code": child.code, "type": child.type, "name": child.name}
            for f in fields:
                row[f.name] = format_value(eff.values.get(f.name))
            row["_set"] = [f for f, s in eff.sources.items() if s.level == child.id]
            rows.append(row)
        with ui.row().classes("w-full items-center gap-2"):
            self.compare_bar = ActionBar(compare_toolbar, item=self.key_item, selection=self._compare_selection)
            ui.space()
            if len(children) > COMPARE_LIMIT:
                ui.label(f"The first {COMPARE_LIMIT} of {len(children)}").classes("text-xs opacity-60")
            # each child's own write permission: the org answers per entity
            ui.button("Reset selected", icon="restart_alt", on_click=self._reset_selected).props("flat dense").mark(
                "se-reset-selected"
            )
        table = (
            ui.table(columns=columns, rows=rows, row_key="id", selection="multiple", on_select=self._compare_selected)
            .props("dense flat wrap-cells")
            .classes("w-full")
        )
        table.add_slot("body-cell", COMPARE_CELL)
        table.on("rowClick", lambda e: self.select(e.args[1]["id"]) if len(e.args) > 1 else None)
        table.mark("se-compare")
        self.compare_table = table
        ui.label("Bold: set on the entity itself. Click a row to open it.").classes("text-xs opacity-60")

    def _compare_selection(self) -> list[EntityRef]:
        if self.compare_table is None:
            return []
        return [
            EntityRef(r["id"], r.get("type", ""), r["code"], "", r.get("name", "")) for r in self.compare_table.selected
        ]

    def _compare_selected(self, _e: Any) -> None:
        if self.compare_bar is not None:
            self.compare_bar.refresh()

    async def _reset_selected(self) -> None:
        picked = [r for r in (self.compare_table.selected if self.compare_table else []) if r.get("_set")]
        if not picked:
            ui.notify("No selected entity sets this key itself", type="info")
            return
        with ui.dialog() as dialog, ui.card().mark("se-reset-selected-dialog"):
            ui.label(f"Reset {self.key_row.title} to inherited on {len(picked)} entities?")
            for r in picked[:10]:
                ui.label(f"{r['code']}: {', '.join(r['_set'])}").classes("text-sm opacity-70")
            with ui.row():
                ui.button("Reset", icon="restart_alt", on_click=lambda: dialog.submit(True)).mark(
                    "se-reset-selected-yes"
                )
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
        go = await dialog
        dialog.delete()
        if not go:
            return
        failed = []
        positions: list[int] = []  # the commands' log positions: the reads after wait for them
        for r in picked:
            try:
                done = await io(
                    self.s.c,
                    settings.unset_settings,
                    {"entity_id": r["id"], "key": self.key, "fields": list(r["_set"])},
                )
                positions.append(done.position)
            except FAILURES as e:
                failed.append(f"{r['code']}: {e}")
        if failed:
            ui.notify("Not reset: " + "; ".join(failed), type="negative", multi_line=True)
        else:
            ui.notify(f"Reset on {len(picked)} entities", type="positive")
        at = max(positions, default=None)
        await self._refresh_marks(at)
        await self.render(at)


@app.page("/", title="Settings")
async def settings_page(entity: str = "", key: str = "", view: str = "") -> None:
    """The settings of a level (``entity``: an id; absent: the org root) for a key."""
    session = app.context.session
    if session is None:
        ui.label("Not connected to an organization").mark("se-no-session")
        return
    try:
        keys: list[KeyRow] = await io(session.q, settings.settings_keys) or []
    except FAILURES as e:
        ui.label(f"Cannot read the settings keys: {e}").classes("text-negative").mark("se-error")
        return
    if not keys:
        ui.label("No module of this organization declares settings.").classes("opacity-70").mark("se-no-keys")
        return
    keys.sort(key=lambda k: (k.title.lower(), k.name))
    names = [k.name for k in keys]
    chosen_view: View = view if view in VIEWS else _load_prefs().view  # type: ignore[assignment]
    page = SettingsPage(session, keys, entity or None, key if key in names else names[0], chosen_view)
    await page.build()
