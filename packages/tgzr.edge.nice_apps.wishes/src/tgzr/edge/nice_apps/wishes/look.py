"""How statuses and people look, on every page of the app."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from nicegui import ui
from tgzr.edge.nice_apps.wishes.app import q
from tgzr.libs.nice.controls.person_avatar import person_avatar
from tgzr.orgs.contract.builtins import avatar
from tgzr.orgs.modules.wishes import contract


def _hex(color: str) -> bool:
    return color.startswith("#")


def status_chip(wish: contract.WishRow) -> ui.badge:
    """Its status, in the color it has in its wishlist's scheme."""
    color = wish.status_color
    chip = ui.badge(wish.status_label or "New", color=None if _hex(color) else color, outline=True)
    return chip.style(f"color: {color}") if _hex(color) else chip


def merged_statuses(lists: Iterable[contract.Wishlist]) -> list[contract.WishStatus]:
    """The statuses of several wishlists, each code once."""
    found: dict[str, contract.WishStatus] = {}
    for w in lists:
        for s in w.statuses:
            found.setdefault(s.code, s)
    return list(found.values())


def status_select(
    statuses: Iterable[contract.WishStatus],
    value: str,
    on_change: Callable[[Any], Any] | None = None,
    *,
    label: str | None = None,
    before: dict[str, str] | None = None,
    after: dict[str, str] | None = None,
) -> ui.select:
    """A list to choose a status from, each in its color; the choices around them ("All") stay plain."""
    statuses = list(statuses)
    options = {**(before or {}), **{s.code: s.label for s in statuses}, **(after or {})}
    if value not in options:  # its scheme changed since
        options = {value: value or "New", **options}
    select = ui.select(options, value=value, label=label, on_change=on_change)
    colors = json.dumps({s.label: s.color for s in statuses}).replace("'", "\\u0027").replace('"', "'")
    color = f"({colors})[props.opt.label]"
    one = (
        f'<q-badge v-if="{color}" outline :color="{color}[0] === \'#\' ? undefined : {color}"'
        f' :style="{color}[0] === \'#\' ? {{color: {color}}} : {{}}" :label="props.opt.label" />'
        "<span v-else>{{ props.opt.label }}</span>"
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
