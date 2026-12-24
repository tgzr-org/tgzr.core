"""Settings (V3-D74): the app, its action contexts, the user's view, what the page follows.

===================================  ==============================================================
``/?entity=&key=&view=``             the page (:mod:`.page`): a tab per key, the entity tree, the
                                     key at the selected level as a Form, a Cascade or a Compare
``settings_editor.key_toolbar``      action contexts (V3-D58), item ``SettingsKeyAt``
``settings_editor.compare_toolbar``  (``tgzr.orgs.contract.builtins.settings``)
Edit settings                        an action on entities: opens the page there
===================================  ==============================================================
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.contract.builtins.settings import SettingsKeyAt

__all__ = ["Prefs", "View", "app", "compare_toolbar", "key_toolbar", "prefs", "state"]

app = NiceApp(
    "settings_editor",
    title="Settings",
    description="The settings inherited down the entity tree: where each value comes from, and editing them.",
    icon="tune",
    client_api=">=4,<5",  # 3.2: action contexts; 3.5: EntityPath with its entities' actions; 3.8: field editors
    layout=ShellLayout(left_drawer=Panel(open=False)),  # the tree and the forms need the width
)

# Where other packages' actions show (V3-D58): part of this app's API.
key_toolbar = app.action_context(
    "key_toolbar",
    kind="toolbar",
    item=SettingsKeyAt,
    selection="none",
    title="Settings key",
    description="Above a key's tab, for the level shown: tools of the module declaring the key "
    "(filter with when=lambda ctx: ctx.item.key == '<name>'); has_changes: unsaved edits",
)
compare_toolbar = app.action_context(
    "compare_toolbar",
    kind="toolbar",
    item=SettingsKeyAt,
    selection="many",
    title="Settings comparison",
    description="Above the Compare table: the key at the level whose children are listed; the "
    "selection holds the selected children (EntityRef)",
)

View = Literal["form", "cascade", "compare"]


class Prefs(BaseModel):
    """This user's choices: the view shown."""

    view: View = "form"


prefs = app.document("prefs", Prefs)


@dataclass
class State:
    """Counts the org's changes (settings, entities): the open page follows it. ``position``:
    the org log position of the last event received, the page's reads wait for it (read your
    writes)."""

    changes: int = 0
    entities: int = 0
    position: int = 0


state = State()


def _received(events: list[Any]) -> None:
    state.position = max([state.position, *(e.position for e in events)])


@app.on_org_events("settings.Value")
def settings_changed(events: list[Any]) -> None:
    _received(events)
    state.changes += 1


@app.on_org_events("entities.Entity")
def entities_changed(events: list[Any]) -> None:
    _received(events)
    state.entities += 1
    state.changes += 1


def page_url(entity_id: str | None = None, key: str = "", view: str = "") -> str:
    """The page on a level (None: the org root), a key and a view (empty: as before)."""
    params = [f"entity={entity_id}" if entity_id else "", f"key={key}" if key else "", f"view={view}" if view else ""]
    query = "&".join(p for p in params if p)
    return app.url(f"/?{query}" if query else "/")


@app.action(
    "edit",
    title="Edit settings",
    icon="tune",
    contexts=["entity_browser.detail_pane", "manage.entity_path", "manage.context"],
    item=EntityRef,
    order=50,
    tooltip="Open Settings on this entity: what it inherits, where from, and editing it",
)
def edit_settings(ctx: ActionCtx) -> ActionResult:
    return ActionResult.navigate(page_url(ctx.item.id))
