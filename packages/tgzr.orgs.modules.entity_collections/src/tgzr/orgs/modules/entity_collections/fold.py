"""What an entity sees of a collection (V3-D66): its levels folded from the root down.

Pure (pydantic and the standard library): the org, the client library and its test fake use
the same fold.

- **Attributes:** per field, the closest level wins (``fold_levels``, as settings).
- **Members and order:** each level's ``add``, ``remove`` and ``move`` operations, from the
  root down, in the order they were made. The collection's ``Created`` members are the root's
  first operations.
- **Member attributes:** per member and per field, the closest level wins; a removed member's
  attributes stay at their levels (added again, it gets them back).

When the tree changed since an operation was made, the fold skips and reports instead of
failing: an anchor no longer a member puts the member at the end; an ``add`` of a member
already there, a ``remove`` or ``move`` of an entity no longer a member, are ignored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from tgzr.orgs.contract.cascading import fold_levels

__all__ = ["Folded", "Level", "MemberOrder", "fold_collection", "fold_fields"]


@dataclass(frozen=True)
class Level:
    """What one level holds: ``operations`` are its member operations in order (``{"op":
    "add" | "remove" | "move", "entity_id", "anchor"}``), ``attributes`` the collection fields
    set there, ``member_attributes`` the member fields set there, by member."""

    level: str
    operations: Sequence[Mapping[str, Any]] = ()
    attributes: Mapping[str, Any] = field(default_factory=dict[str, Any])
    member_attributes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict[str, Mapping[str, Any]])


@dataclass
class Folded:
    attributes: dict[str, Any]
    attribute_sources: dict[str, str]
    members: list[str]  # every member in order, hidden ones (archived...) included
    added_by: dict[str, str]
    member_attributes: dict[str, dict[str, Any]]
    member_sources: dict[str, dict[str, str]]
    ignored: list[tuple[str, str, str]]  # (level, what, reason)


def _anchor_index(order: list[str], anchor: Any) -> tuple[int, str | None]:
    """Where ``anchor`` puts a member in ``order`` (without it), and the anchor's member when
    it is no longer there (the member then goes to the end)."""
    if anchor in (None, "last"):
        return len(order), None
    if anchor == "first":
        return 0, None
    if isinstance(anchor, Mapping):
        if "before" in anchor:
            target = str(anchor["before"])
            return (order.index(target), None) if target in order else (len(order), target)
        if "after" in anchor:
            target = str(anchor["after"])
            return (order.index(target) + 1, None) if target in order else (len(order), target)
    raise ValueError(f"not an anchor: {anchor!r} (first, last, {{'before': id}} or {{'after': id}})")


class MemberOrder:
    """Members in order, changed by operations. :meth:`apply` returns why an operation was
    skipped (None: applied); the org refuses such an operation in a command instead."""

    def __init__(self, members: Sequence[str] = ()) -> None:
        self.members: list[str] = list(dict.fromkeys(members))

    def __contains__(self, entity_id: object) -> bool:
        return entity_id in self.members

    def apply(self, op: Mapping[str, Any]) -> tuple[str, str] | None:
        """``(reason, detail)`` when skipped: ``already_member``, ``not_a_member``,
        ``anchor_not_a_member`` (the member was placed at the end)."""
        kind, eid = op.get("op"), str(op.get("entity_id"))
        if kind == "add":
            if eid in self.members:
                return ("already_member", eid)
            return self._place(eid, op.get("anchor", "last"))
        if kind == "remove":
            if eid not in self.members:
                return ("not_a_member", eid)
            self.members.remove(eid)
            return None
        if kind == "move":
            if eid not in self.members:
                return ("not_a_member", eid)
            self.members.remove(eid)
            return self._place(eid, op.get("anchor", "last"))
        raise ValueError(f"not a member operation: {kind!r}")

    def _place(self, eid: str, anchor: Any) -> tuple[str, str] | None:
        index, missing = _anchor_index(self.members, anchor)
        self.members.insert(index, eid)
        return ("anchor_not_a_member", missing) if missing is not None else None


def fold_fields(
    model: type[BaseModel] | None, levels: Sequence[tuple[str, Mapping[str, Any]]]
) -> tuple[dict[str, Any], dict[str, str], list[tuple[str, str, str]]]:
    """Fields set at levels, folded: the effective values (the model's JSON form, defaults
    included), the level of each field set somewhere, what was skipped. Without a model (a
    type that is not installed): the raw values, closest level wins."""
    if model is not None:
        effective, sources, ignored = fold_levels(model, levels)
        return effective.model_dump(mode="json"), sources, ignored
    values: dict[str, Any] = {}
    raw_sources: dict[str, str] = {}
    for level, raw in levels:
        for name, value in raw.items():
            values[name], raw_sources[name] = value, level
    return values, raw_sources, []


_REASONS = {
    "already_member": "already a member (added above since)",
    "not_a_member": "not a member any more",
    "anchor_not_a_member": "its anchor is not a member any more: placed at the end",
}


def fold_collection(
    levels: Sequence[Level],
    *,
    attributes_model: type[BaseModel] | None = None,
    member_model: type[BaseModel] | None = None,
) -> Folded:
    """``levels`` from the root down to the entity the collection is seen from."""
    ignored: list[tuple[str, str, str]] = []
    order = MemberOrder()
    added_by: dict[str, str] = {}
    for lv in levels:
        for op in lv.operations:
            skipped = order.apply(op)
            eid = str(op.get("entity_id"))
            if skipped is not None:
                reason, detail = skipped
                what = f"{op.get('op')} {eid}" + (f" (anchor {detail})" if reason == "anchor_not_a_member" else "")
                ignored.append((lv.level, what, _REASONS[reason]))
            if op.get("op") == "add" and (skipped is None or skipped[0] == "anchor_not_a_member"):
                added_by[eid] = lv.level
    attributes, attribute_sources, skipped_fields = fold_fields(
        attributes_model, [(lv.level, lv.attributes) for lv in levels if lv.attributes]
    )
    ignored += [(lvl, f"attribute {name}", why) for lvl, name, why in skipped_fields]
    members = order.members
    present = set(members)
    member_attributes: dict[str, dict[str, Any]] = {}
    member_sources: dict[str, dict[str, str]] = {}
    for eid in members:
        values, sources, skipped_fields = fold_fields(
            member_model, [(lv.level, lv.member_attributes[eid]) for lv in levels if eid in lv.member_attributes]
        )
        member_attributes[eid], member_sources[eid] = values, sources
        ignored += [(lvl, f"attribute {name} of {eid}", why) for lvl, name, why in skipped_fields]
    for lv in levels:
        for eid in lv.member_attributes:
            if eid not in present:
                ignored.append((lv.level, f"attributes of {eid}", "not a member any more (kept if it comes back)"))
    return Folded(attributes, attribute_sources, members, added_by, member_attributes, member_sources, ignored)
