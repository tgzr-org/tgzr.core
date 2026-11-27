"""Mentions over the org (V3-D45): the suggestions for ``tgzr.libs.nice``'s mention components.

::

    from tgzr.edge.nice_client.mentions import org_suggest
    from tgzr.libs.nice.controls.mentions import MentionInput, MentionPicker

    suggest = org_suggest(app.context.session)
    MentionPicker(suggest, kinds={"member", "group"}, label="To")
    MentionInput(suggest, label="Message")

People and groups come from ``org.lookup`` (names only), entities from ``entities.search`` with
their path; the org only answers with what the user may read.

A field prefilled with ids (``member:<id>``, ``group:<name>``, ``entity:<id>``) shows names
with :func:`org_resolve`::

    MentionPicker(suggest, label="To", value=await org_resolve(session, ["member:42", "group:layout"]))
"""

from __future__ import annotations

from typing import Any

from nicegui import run
from tgzr.libs.nice.controls.mentions import Suggest, Suggestion, Trigger
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins import org as org_contract

__all__ = ["org_resolve", "org_suggest"]


def _path(session: Any, entity_id: str) -> Suggestion | None:
    chain = session.q(entities.path, {"id": entity_id})
    if not chain:
        return None
    row = chain[-1]
    path = " / ".join(r.code for r in chain) or row.code
    return Suggestion("entity", f"entity:{row.id}", path, detail=row.name or row.type, icon="label")


def _resolve(session: Any, ids: list[str]) -> list[Suggestion]:
    known: dict[str, Suggestion] = {}
    people = [i for i in ids if i.startswith(("member:", "group:"))]
    if people:
        for r in session.q(org_contract.lookup, {"ids": people}):
            known[r.id] = Suggestion(r.kind, r.id, r.name, icon="group" if r.kind == "group" else "person")
    for i in ids:
        if i.startswith("entity:"):
            try:
                found = _path(session, i.removeprefix("entity:"))
            except Exception:  # noqa: BLE001 - gone, or not readable: its id stays
                found = None
            if found is not None:
                known[i] = found
    out = []
    for i in ids:
        if i in known:
            out.append(known[i])
        else:  # unknown to the org (or not readable): kept, so nothing is dropped silently
            kind, _, rest = i.partition(":")
            if kind in ("member", "group", "entity"):
                out.append(Suggestion(kind, i, rest))  # type: ignore[arg-type]
    return out


async def org_resolve(session: Any, ids: list[str]) -> list[Suggestion]:
    """The suggestions for ``ids`` (``member:<id>``, ``group:<name>``, ``entity:<id>``), with
    their names (an entity: its path), in the order given; an id the org does not know (or
    the user may not read) keeps its id as its label."""
    if not ids:
        return []
    return await run.io_bound(_resolve, session, list(ids)) or []


def org_suggest(session: Any, *, limit: int = 8) -> Suggest:
    """A ``suggest`` for mention components, asking the org through ``session``."""

    def people(text: str, group: str | None) -> list[Suggestion]:
        params: dict[str, Any] = {"text": text, "limit": limit}
        if group:
            params |= {"group": group, "kinds": ["member"]}
        rows = session.q(org_contract.lookup, params)
        return [Suggestion(r.kind, r.id, r.name, icon="group" if r.kind == "group" else "person") for r in rows]

    def found_entities(text: str) -> list[Suggestion]:
        if not text:
            return []
        rows = session.q(entities.search, {"text": text, "limit": limit})
        out = []
        for row in rows:
            try:
                found = _path(session, row.id)
            except Exception:  # noqa: BLE001 - its path unreadable: its code alone
                found = None
            out.append(
                found or Suggestion("entity", f"entity:{row.id}", row.code, detail=row.name or row.type, icon="label")
            )
        return out

    async def suggest(trigger: Trigger, text: str, group: str | None) -> list[Suggestion]:
        if trigger == "entities":
            return await run.io_bound(found_entities, text) or []
        return await run.io_bound(people, text, group) or []

    return suggest
