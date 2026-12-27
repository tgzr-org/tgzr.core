"""How statuses and people look, on every page of the app."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import ui
from tgzr.edge.nice_apps.wishes.app import q
from tgzr.libs.nice.controls.person_avatar import person_avatar
from tgzr.orgs.contract.builtins import avatar
from tgzr.orgs.modules.wishes import contract

COLORS = {
    "proposed": "grey",
    "accepted": "info",
    "planned": "secondary",
    "in_progress": "warning",
    "done": "positive",
    "declined": "negative",
}


def status_chip(status: str) -> ui.badge:
    return ui.badge(contract.STATUSES.get(status, status), color=COLORS.get(status, "grey"), outline=True)


def status_select(
    options: dict[str, str], value: str, on_change: Callable[[Any], Any] | None = None, *, label: str | None = None
) -> ui.select:
    """A list to choose a status from, each in its color; other choices ("All") stay plain."""
    select = ui.select(options, value=value, label=label, on_change=on_change)
    colors = json.dumps({contract.STATUSES[s]: c for s, c in COLORS.items()}).replace('"', "'")
    one = (
        f'<q-badge v-if="({colors})[props.opt.label]" outline :color="({colors})[props.opt.label]"'
        ' :label="props.opt.label" /><span v-else>{{ props.opt.label }}</span>'
    )
    select.add_slot(
        "option", f'<q-item v-bind="props.itemProps"><q-item-section><div>{one}</div></q-item-section></q-item>'
    )
    select.add_slot("selected-item", one)
    return select


# -- people ------------------------------------------------------------------------------------

_pictures: dict[str, str | None] = {}  # member -> picture, once read


def read_pictures(members: list[str]) -> None:
    """Blocking; without an answer, people show with their initial."""
    missing = sorted(set(members) - set(_pictures))
    if not missing:
        return
    try:
        found = {row.member: row.picture for row in q(avatar.avatars, {"members": missing[:500]})}
    except Exception:  # noqa: BLE001 - only a detail
        return
    _pictures.update({m: found.get(m) for m in missing})


def face(member: str, name: str, size: int = 28) -> None:
    person_avatar(member, name, picture=_pictures.get(member), size=size)
