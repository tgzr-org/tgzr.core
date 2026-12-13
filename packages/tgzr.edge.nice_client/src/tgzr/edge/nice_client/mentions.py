"""Mentions over the org (V3-D45): the suggestions for ``tgzr.libs.nice``'s mention components.

::

    from tgzr.edge.nice_client.mentions import org_suggest
    from tgzr.libs.nice.controls.mentions import MentionInput, MentionPicker

    suggest = org_suggest(app.context.session)
    MentionPicker(suggest, kinds={"member", "group"}, label="To")
    MentionInput(suggest, label="Message")

People and groups come from ``org.lookup`` (names only), entities from ``entities.search`` with
their path; the org only answers with what the user may read. At most :data:`LIMIT` of each
(50). Typing ``projB/bob`` finds bob below projB (V3-D72).

A field prefilled with ids (``member:<id>``, ``group:<name>``, ``entity:<id>``) shows names
with :func:`org_resolve`::

    MentionPicker(suggest, label="To", value=await org_resolve(session, ["member:42", "group:layout"]))
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from nicegui import run
from tgzr.libs.nice.controls.mentions import Suggest, Suggestion, Trigger
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins import org as org_contract

__all__ = ["LIMIT", "org_resolve", "org_suggest"]

LIMIT = 50  # suggestions of one kind (people and groups, or entities)
PARALLEL = 8  # ancestors read at once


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


def _ancestor_codes(session: Any, ids: set[str]) -> dict[str, str]:
    """The codes of ``ids`` (``entities.get``, a few at once); an ancestor the user may not
    read is left out, as ``entities.path`` leaves it out."""

    def code(entity_id: str) -> tuple[str, str | None]:
        try:
            return entity_id, session.q(entities.get_entity, {"id": entity_id}).code
        except Exception:  # noqa: BLE001 - not readable (or gone): not in the path
            return entity_id, None

    if not ids:
        return {}
    with ThreadPoolExecutor(min(PARALLEL, len(ids))) as pool:
        return {i: c for i, c in pool.map(code, sorted(ids)) if c is not None}


def entity_suggestions(session: Any, rows: list[Any]) -> list[Suggestion]:
    """``entities.search`` rows as suggestions labelled with their paths: each ancestor is read
    once for all the rows (many results share a few ancestors), not one ``entities.path`` per row."""
    own = {r.id: r.code for r in rows}
    chains = {r.id: [i for i in r.path.strip("/").split("/") if i] for r in rows}
    wanted = {i for chain in chains.values() for i in chain if i not in own}
    codes = {**_ancestor_codes(session, wanted), **own}
    out = []
    for row in rows:
        path = " / ".join(codes[i] for i in chains[row.id] if i in codes) or row.code
        out.append(Suggestion("entity", f"entity:{row.id}", path, detail=row.name or row.type, icon="label"))
    return out


def org_suggest(session: Any, *, limit: int = LIMIT) -> Suggest:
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
        return entity_suggestions(session, session.q(entities.search, {"text": text, "limit": limit}))

    async def suggest(trigger: Trigger, text: str, group: str | None) -> list[Suggestion]:
        if trigger == "entities":
            return await run.io_bound(found_entities, text) or []
        return await run.io_bound(people, text, group) or []

    return suggest
