"""``EntityCollections``: create, read and edit collections over an org session (V3-D66).

::

    cols = EntityCollections(session)
    week50 = cols.create(review, on=project_id, name="Week 50", members=[sh010, sh020])
    for m in cols.get(week50, at=shot_id):
        print(m.entity.code, m.attributes.status)
    with cols.edit(week50, at=seq_id) as e:
        e.add(sh030, before=sh020)
        e[sh020].status = "ok"

Blocking (org queries and commands): call it from a thread in a NiceApp.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterator, Mapping, Sequence
from types import TracebackType
from typing import Any, Generic, Protocol, TypeVar, overload

from pydantic import BaseModel, ValidationError
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.contract.builtins.entities import EntityRow
from tgzr.orgs.contract.builtins.settings import FieldSource
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections.contract import (
    CollectionContents,
    EntityCollectionRef,
    EntityCollectionType,
    IgnoredItem,
    LevelChange,
    LevelRow,
    ListedRow,
    TypeRow,
)
from tgzr.orgs.modules.entity_collections.fold import MemberOrder

from .errors import (
    AlreadyMember,
    EntityCollectionError,
    EntityCollectionNotFound,
    NotAMember,
    OrderMismatch,
    WrongEntityCollectionType,
    raise_from,
)

__all__ = [
    "EntityCollectionContents",
    "EntityCollectionEditor",
    "EntityCollections",
    "Member",
    "Session",
]

A = TypeVar("A", bound=BaseModel)
M = TypeVar("M", bound=BaseModel)
EntityLike = str | EntityRow


class Session(Protocol):
    """What collections and views need of an org session (``tgzr.orgs.connect.OrgSession``,
    or :class:`tgzr.libs.entity_collections.testing.FakeOrg`)."""

    def command(self, ref: Any, payload: Any = None, *, aggregate_id: str | None = None) -> Any: ...

    def query(self, ref: Any, params: Any = None, *, min_position: int | None = None) -> Any: ...


def entity_id(entity: EntityLike) -> str:
    return entity if isinstance(entity, str) else entity.id


class _Reader:
    """Commands and queries over a session, read-your-writes after this object's commands."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.position: int | None = None

    def command(self, ref: Any, payload: Any, *, aggregate_id: str | None = None, not_found: Any = None) -> Any:
        try:
            result = self.session.command(ref, payload, aggregate_id=aggregate_id)
        except ProblemError as exc:
            raise_from(exc, not_found=not_found)
            raise
        self.position = max(self.position or 0, int(result.position))
        return result

    def query(self, ref: Any, params: Any, *, not_found: Any = None) -> Any:
        try:
            return self.session.query(ref, params, min_position=self.position)
        except ProblemError as exc:
            raise_from(exc, not_found=not_found)
            raise


# -- contents -------------------------------------------------------------------------------------


class Member(Generic[M]):
    """One member as seen from an entity: the entity, its attributes (the type's member
    model; a ``dict`` for an untyped ref), where each value comes from, and the level that
    added it."""

    __slots__ = ("added_by", "attributes", "entity", "sources")

    def __init__(
        self, entity: EntityRow, attributes: M, sources: dict[str, FieldSource], added_by: FieldSource
    ) -> None:
        self.entity = entity
        self.attributes = attributes
        self.sources = sources
        self.added_by = added_by

    @property
    def id(self) -> str:
        return self.entity.id

    def __repr__(self) -> str:
        return f"Member({self.entity.code!r}, {self.attributes!r})"


class EntityCollectionContents(Sequence[Member[M]], Generic[A, M]):
    """A collection seen from an entity: a read-only sequence of :class:`Member` in order;
    ``attributes`` (the type's model); ``explain``: the org's answer, with where each value
    and member comes from and what the fold skipped."""

    def __init__(self, ref: EntityCollectionRef[A, M], raw: CollectionContents) -> None:
        ctype = ref.type
        self.ref = ref
        self.explain = raw
        self.attributes: A = ctype.attributes_model.model_validate(raw.attributes) if ctype else raw.attributes  # type: ignore[assignment]
        self.members: list[Member[M]] = [
            Member(
                row.entity,
                ctype.member_model.model_validate(row.attributes) if ctype else row.attributes,  # type: ignore[arg-type]
                row.sources,
                row.added_by,
            )
            for row in raw.members
        ]
        self._index = {m.entity.id: i for i, m in enumerate(self.members)}

    @property
    def name(self) -> str:
        return self.explain.name

    @property
    def hidden(self) -> int:
        """Members the caller may not read (left out)."""
        return self.explain.hidden

    @property
    def ignored(self) -> list[IgnoredItem]:
        return self.explain.ignored

    @overload
    def __getitem__(self, index: int) -> Member[M]: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[Member[M]]: ...

    def __getitem__(self, index: int | slice) -> Member[M] | Sequence[Member[M]]:
        return self.members[index]

    def __len__(self) -> int:
        return len(self.members)

    def __iter__(self) -> Iterator[Member[M]]:
        return iter(self.members)

    def __contains__(self, entity: object) -> bool:
        if isinstance(entity, Member):
            entity = entity.entity
        return isinstance(entity, (str, EntityRow)) and entity_id(entity) in self._index

    def index(self, entity: Any, start: int = 0, stop: int | None = None) -> int:
        if isinstance(entity, Member):
            entity = entity.entity
        found = self._index.get(entity_id(entity))
        if found is None or found < start or (stop is not None and found >= stop):
            raise ValueError(f"{entity_id(entity)} is not a member here")
        return found

    def get(self, entity: EntityLike) -> Member[M] | None:
        found = self._index.get(entity_id(entity))
        return self.members[found] if found is not None else None

    @property
    def ids(self) -> list[str]:
        return [m.entity.id for m in self.members]

    def __repr__(self) -> str:
        return f"EntityCollectionContents({self.explain.name!r} at {self.explain.entity_id}, {len(self)} members)"


# -- editing --------------------------------------------------------------------------------------


def _validated(model: type[BaseModel] | None, name: str, value: Any) -> Any:
    """One field's value as the type's model would store it (every field has a default)."""
    if model is None:
        return value
    if name not in model.model_fields:
        raise AttributeError(f"{model.__name__} has no field {name!r} (fields: {', '.join(model.model_fields)})")
    try:
        instance = model.model_validate({name: value})
    except ValidationError as exc:
        raise EntityCollectionError(f"{name}={value!r}: {exc.errors()[0]['msg']}", reason="invalid_value") from None
    return instance.model_dump(mode="json", include={name})[name]


class _Fields:
    """Assignments recorded as one ``set_*`` operation's values (only the fields assigned)."""

    def __init__(self, model: type[BaseModel] | None, current: Any, record: Any) -> None:
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_current", current)
        object.__setattr__(self, "_record", record)
        object.__setattr__(self, "_pending", {})

    def __getattr__(self, name: str) -> Any:
        pending = object.__getattribute__(self, "_pending")
        if name in pending:
            return pending[name]
        current = object.__getattribute__(self, "_current")
        if isinstance(current, dict):
            try:
                return current[name]
            except KeyError:
                raise AttributeError(name) from None
        return getattr(current, name)

    def __setattr__(self, name: str, value: Any) -> None:
        value = _validated(object.__getattribute__(self, "_model"), name, value)
        object.__getattribute__(self, "_pending")[name] = value
        object.__getattribute__(self, "_record")(name, value)

    __getitem__ = __getattr__
    __setitem__ = __setattr__


class EntityCollectionEditor(Generic[A, M]):
    """Changes at one level, sent as one ``change`` command when the ``with`` block ends
    without error (nothing is sent otherwise). Each call is checked against the members the
    level would see, so a refusal is raised where it is made."""

    def __init__(self, collections: EntityCollections, ref: EntityCollectionRef[A, M], at: str) -> None:
        self._collections = collections
        self.ref = ref
        self.at = at
        self.contents = collections.get(ref, at=at)
        self.operations: list[dict[str, Any]] = []
        self._order = MemberOrder(self.contents.ids)
        ctype = ref.type
        self._attributes_model = ctype.attributes_model if ctype else None
        self._member_model = ctype.member_model if ctype else None
        self.attributes: A = _Fields(self._attributes_model, self.contents.attributes, self._set_attribute)  # type: ignore[assignment]
        self.result: Any = None

    # -- members --

    @property
    def members(self) -> list[str]:
        """The members the level sees, these changes applied."""
        return list(self._order.members)

    def _apply(self, op: dict[str, Any]) -> None:
        skipped = self._order.apply(op)
        if skipped is not None:
            reason, detail = skipped
            cls = AlreadyMember if reason == "already_member" else NotAMember
            what = {"already_member": "is already a member", "not_a_member": "is not a member here"}.get(
                reason, "(the anchor) is not a member here"
            )
            raise cls(f"{detail} {what}", reason=reason)
        self.operations.append(op)

    @staticmethod
    def _anchor(before: EntityLike | None, after: EntityLike | None, first: bool) -> Any:
        given = [x for x in (before is not None, after is not None, first) if x]
        if len(given) > 1:
            raise ValueError("give one of before=, after= or first=True (default: at the end)")
        if before is not None:
            return {"before": entity_id(before)}
        if after is not None:
            return {"after": entity_id(after)}
        return "first" if first else "last"

    def add(
        self,
        entity: EntityLike,
        *,
        before: EntityLike | None = None,
        after: EntityLike | None = None,
        first: bool = False,
    ) -> None:
        """Add a member (at the end by default)."""
        self._apply({"op": "add", "entity_id": entity_id(entity), "anchor": self._anchor(before, after, first)})

    def remove(self, entity: EntityLike) -> None:
        self._apply({"op": "remove", "entity_id": entity_id(entity)})

    def __delitem__(self, entity: EntityLike) -> None:
        self.remove(entity)

    def move(
        self,
        entity: EntityLike,
        *,
        before: EntityLike | None = None,
        after: EntityLike | None = None,
        first: bool = False,
    ) -> None:
        """Move a member (to the end by default)."""
        self._apply({"op": "move", "entity_id": entity_id(entity), "anchor": self._anchor(before, after, first)})

    @property
    def order(self) -> list[str]:
        return self.members

    @order.setter
    def order(self, entities: Sequence[EntityLike]) -> None:
        """Reorder: exactly the members the level sees, sent as the fewest moves."""
        target = [entity_id(e) for e in entities]
        current = self.members
        if len(set(target)) != len(target) or set(target) != set(current):
            missing = sorted(set(current) - set(target))
            extra = sorted(set(target) - set(current))
            raise OrderMismatch(
                "order must hold exactly the members seen here, once each"
                + (f"; missing: {', '.join(missing)}" if missing else "")
                + (f"; not members: {', '.join(extra)}" if extra else "")
            )
        for eid, anchor in fewest_moves(current, target):
            self._apply({"op": "move", "entity_id": eid, "anchor": anchor})

    def __getitem__(self, entity: EntityLike) -> M:
        """A member's attributes: assigning a field sets it at this level."""
        eid = entity_id(entity)
        if eid not in self._order:
            raise NotAMember(f"{eid} is not a member here", reason="not_a_member")
        member = self.contents.get(eid)
        current: Any = member.attributes if member is not None else self._member_defaults()

        def record(name: str, value: Any) -> None:
            self._set_member_attribute(eid, name, value)

        return _Fields(self._member_model, current, record)  # type: ignore[return-value]

    def _member_defaults(self) -> Any:
        return self._member_model() if self._member_model is not None else {}

    # -- attributes --

    def _set_attribute(self, name: str, value: Any) -> None:
        last = self.operations[-1] if self.operations else None
        if last is not None and last["op"] == "set_attributes":
            last["values"][name] = value
        else:
            self.operations.append({"op": "set_attributes", "values": {name: value}})

    def _set_member_attribute(self, eid: str, name: str, value: Any) -> None:
        if eid not in self._order:
            raise NotAMember(f"{eid} is not a member here", reason="not_a_member")
        last = self.operations[-1] if self.operations else None
        if last is not None and last["op"] == "set_member_attributes" and last["entity_id"] == eid:
            last["values"][name] = value
        else:
            self.operations.append({"op": "set_member_attributes", "entity_id": eid, "values": {name: value}})

    def set_attributes(self, **values: Any) -> None:
        for name, value in values.items():
            setattr(self.attributes, name, value)

    def set_member_attributes(self, entity: EntityLike, **values: Any) -> None:
        fields = self[entity]
        for name, value in values.items():
            setattr(fields, name, value)

    def _check_fields(self, model: type[BaseModel] | None, fields: Sequence[str]) -> None:
        if model is None:
            return
        unknown = [f for f in fields if f not in model.model_fields]
        if unknown:
            raise AttributeError(f"{model.__name__} has no field(s) {', '.join(unknown)}")

    def unset_attributes(self, *fields: str) -> None:
        """Back to the level above for these collection attributes."""
        self._check_fields(self._attributes_model, fields)
        self.operations.append({"op": "unset_attributes", "fields": list(fields)})

    def unset_member_attributes(self, entity: EntityLike, *fields: str) -> None:
        """Back to the level above for these fields of one member."""
        eid = entity_id(entity)
        if eid not in self._order:
            raise NotAMember(f"{eid} is not a member here", reason="not_a_member")
        self._check_fields(self._member_model, fields)
        self.operations.append({"op": "unset_member_attributes", "entity_id": eid, "fields": list(fields)})

    # -- sending --

    def send(self) -> Any:
        """Send the changes now (the ``with`` block does it at its end); nothing to send: None."""
        if not self.operations:
            return None
        ops, self.operations = self.operations, []
        self.result = self._collections._send(self.ref, self.at, ops)
        return self.result

    def __enter__(self) -> EntityCollectionEditor[A, M]:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        if exc_type is None:
            self.send()


def fewest_moves(current: Sequence[str], target: Sequence[str]) -> list[tuple[str, Any]]:
    """Moves turning ``current`` into ``target`` (same items): the longest run already in
    order stays, each other item goes after its predecessor in ``target``."""
    position = {e: i for i, e in enumerate(current)}
    seq = [position[e] for e in target]
    # longest increasing subsequence of seq (patience sorting), as indexes into target
    tails: list[int] = []
    previous: list[int] = [-1] * len(seq)
    tail_values: list[int] = []
    for i, value in enumerate(seq):
        k = bisect.bisect_left(tail_values, value)
        if k == len(tail_values):
            tail_values.append(value)
            tails.append(i)
        else:
            tail_values[k] = value
            tails[k] = i
        previous[i] = tails[k - 1] if k > 0 else -1
    keep: set[int] = set()
    i = tails[-1] if tails else -1
    while i != -1:
        keep.add(i)
        i = previous[i]
    moves: list[tuple[str, Any]] = []
    for i, eid in enumerate(target):
        if i not in keep:
            moves.append((eid, "first" if i == 0 else {"after": target[i - 1]}))
    return moves


# -- the API --------------------------------------------------------------------------------------


class EntityCollections:
    """Collections over an org session (blocking)."""

    def __init__(self, session: Session) -> None:
        self._io = _Reader(session)

    @property
    def session(self) -> Session:
        return self._io.session

    def types(self) -> list[TypeRow]:
        """The collection types installed in the org."""
        return self._io.query(contract.types, {})

    def ref(self, collection_type: EntityCollectionType[A, M], collection_id: str) -> EntityCollectionRef[A, M]:
        """A typed ref from a bare id (a URL, an event, an action's item); the type is checked
        when it is first read."""
        return collection_type.ref(collection_id)

    def create(
        self,
        collection_type: EntityCollectionType[A, M],
        *,
        on: EntityLike,
        name: str,
        members: Sequence[EntityLike] = (),
        attributes: A | Mapping[str, Any] | None = None,
        description: str = "",
    ) -> EntityCollectionRef[A, M]:
        """Create a collection bound to ``on`` with its first members, in order. Only the
        attribute fields given (or set on the model) are stored at the root."""
        if isinstance(attributes, BaseModel):
            values = attributes.model_dump(mode="json", exclude_unset=True)
        else:
            values = dict(attributes or {})
        payload = {
            "type": collection_type.name,
            "root_id": entity_id(on),
            "name": name,
            "description": description,
            "attributes": values,
            "members": [entity_id(m) for m in members],
        }
        result = self._io.command(contract.create_collection, payload)
        return collection_type.ref(result.aggregate_id, name)

    def _contents(self, collection_id: str, at: EntityLike) -> CollectionContents:
        params = {"collection_id": collection_id, "entity_id": entity_id(at)}
        return self._io.query(contract.contents, params, not_found=EntityCollectionNotFound)

    def get(self, ref: EntityCollectionRef[A, M], *, at: EntityLike) -> EntityCollectionContents[A, M]:
        """The collection seen from ``at`` (its root or below)."""
        raw = self._contents(ref.id, at)
        if ref.type is not None and raw.type != ref.type.name:
            raise WrongEntityCollectionType(f"collection {raw.name!r} is a {raw.type}, not a {ref.type.name}")
        return EntityCollectionContents(ref, raw)

    def get_untyped(self, collection_id: str, *, at: EntityLike) -> EntityCollectionContents[Any, Any]:
        """The same with ``dict`` attributes (generic tools)."""
        return EntityCollectionContents(EntityCollectionRef(collection_id, None), self._contents(collection_id, at))

    def edit(self, ref: EntityCollectionRef[A, M], *, at: EntityLike) -> EntityCollectionEditor[A, M]:
        """Changes at the level of ``at``: ``with cols.edit(ref, at=e) as editor: ...``."""
        return EntityCollectionEditor(self, ref, entity_id(at))

    def _send(self, ref: EntityCollectionRef[Any, Any], at: str, operations: list[dict[str, Any]]) -> Any:
        payload = {"collection_id": ref.id, "entity_id": at, "operations": operations}
        return self._io.command(contract.change_level, payload, not_found=EntityCollectionNotFound)

    def levels(self, ref: EntityCollectionRef[Any, Any], *, at: EntityLike) -> list[LevelRow]:
        """What each level holds, from the root down to ``at``."""
        params = {"collection_id": ref.id, "entity_id": entity_id(at)}
        return self._io.query(contract.levels, params, not_found=EntityCollectionNotFound)

    def level_history(self, ref: EntityCollectionRef[Any, Any], *, at: EntityLike) -> list[LevelChange]:
        """Every change made at the level ``at`` (the root or below), oldest first, with who
        made it and when (from the org's log; at the root, the collection's creation first)."""
        params = {"collection_id": ref.id, "entity_id": entity_id(at)}
        return self._io.query(contract.level_history, params, not_found=EntityCollectionNotFound)

    @overload
    def list(
        self,
        *,
        at: EntityLike,
        type: EntityCollectionType[A, M],  # noqa: A002
        containing: EntityLike | None = None,
        subtree: bool = False,
    ) -> list[EntityCollectionRef[A, M]]: ...

    @overload
    def list(
        self,
        *,
        at: EntityLike,
        type: None = None,
        containing: EntityLike | None = None,
        subtree: bool = False,  # noqa: A002
    ) -> list[EntityCollectionRef[Any, Any]]: ...

    def list(
        self,
        *,
        at: EntityLike,
        type: EntityCollectionType[Any, Any] | None = None,  # noqa: A002
        containing: EntityLike | None = None,
        subtree: bool = False,
    ) -> list[EntityCollectionRef[Any, Any]]:
        """The collections ``at`` sees (bound to it or above; ``subtree``: also below it),
        optionally of one type, or holding ``containing``. Without ``type`` the refs are
        untyped."""
        return [
            EntityCollectionRef(r.id, type, r.name)
            for r in self.listed(at=at, type=type, containing=containing, subtree=subtree)
        ]

    def listed(
        self,
        *,
        at: EntityLike,
        type: EntityCollectionType[Any, Any] | None = None,  # noqa: A002
        containing: EntityLike | None = None,
        subtree: bool = False,
    ) -> list[ListedRow]:
        """The same as the org's rows (type titles, roots)."""
        params: dict[str, Any] = {
            "entity_id": entity_id(at),
            "kind": "collection",
            "scope": "subtree" if subtree else "inherited",
        }
        if type is not None:
            params["type"] = type.name
        if containing is not None:
            params["containing"] = entity_id(containing)
        return self._io.query(contract.list_, params)

    def rename(self, ref: EntityCollectionRef[Any, Any], name: str, description: str = "") -> None:
        self._io.command(
            contract.rename_collection,
            {"name": name, "description": description},
            aggregate_id=ref.id,
            not_found=EntityCollectionNotFound,
        )

    def delete(self, ref: EntityCollectionRef[Any, Any]) -> None:
        self._io.command(contract.delete_collection, {}, aggregate_id=ref.id, not_found=EntityCollectionNotFound)
