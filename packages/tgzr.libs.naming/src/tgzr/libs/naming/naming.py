"""``Naming``: entity <-> path over an org session (V3-D64, naming.md).

Paths are POSIX and relative to a storage's root::

    <top-level code>/<segments of each entity below the top-level entity>/[<sub-folder>/...]<file name>

An entity's folder may hold sub-folders its scheme declares (``NamingScheme.sub_folders``,
V3-D69): below one, every name is a file or folder of that entity.

A top-level entity is an entity directly under the org root, whatever its type. Its folder is
always its code: a path finds its top-level entity by its first segment, and so its scheme
(the settings key ``naming.scheme``, on the top-level entity or the org root). The scheme
names the rest.

Every answer is computed from the org at the time of the call: nothing is cached between
calls, so a rename, a move or a scheme change shows at once. Siblings are compared without
case, so a path never names two entities on Windows or macOS.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any, Optional, Protocol

from pydantic import ValidationError
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRow
from tgzr.orgs.modules.naming.contract import NamingSettings, scheme_key

from .scheme import (
    Ambiguous,
    FileSpec,
    NamingError,
    NamingScheme,
    NoEntity,
    SceneSpec,
    UnknownScheme,
    Unnameable,
    check_segment,
    describe,
    fold,
)

__all__ = ["ENTRY_POINT_GROUP", "Located", "Naming", "Problem", "Session", "load_schemes", "split_path"]

ENTRY_POINT_GROUP = "tgzr.naming.schemes"


class Session(Protocol):
    """What naming needs of an org session (``tgzr.orgs.connect.OrgSession``)."""

    def query(self, ref: Any, params: Any = None) -> Any: ...

    def settings_explain(self, ref: Any, entity_id: str | None = None) -> Any: ...


@dataclass(frozen=True)
class Located:
    """What a path names: the deepest entity it reaches, what is left of the path below the
    entity's folder (``rest``, ``""``: the folder itself), split into ``folder`` (the segments
    before the last one) and ``name`` (the last one: a file, or a folder, naming cannot tell),
    and the file's spec when ``name`` is a file name the scheme gave (its ``folder`` set).
    ``sub_folder``: the entity's sub-folder ``rest`` starts in (as spelled in the path), ``""``
    when none."""

    entity: EntityRow
    rest: str = ""
    spec: Optional[FileSpec] = None  # noqa: UP045 - dataclass annotations read on Python 3.10
    folder: tuple[str, ...] = ()
    name: str = ""
    sub_folder: str = ""

    @property
    def partial(self) -> bool:
        """The path goes on below the entity's folder with something the scheme did not name
        (a folder that is no entity nor one of its sub-folders, a file of another name)."""
        return bool(self.rest) and self.spec is None and not self.sub_folder


@dataclass(frozen=True)
class Problem:
    """An entity under a top-level entity that cannot be named, and why."""

    entity: EntityRow
    reason: str


def load_schemes() -> dict[str, type[NamingScheme]]:
    """The schemes installed on this computer (entry point group ``tgzr.naming.schemes``)."""
    found: dict[str, type[NamingScheme]] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        found[ep.name] = ep.load()
    return found


def split_path(path: str) -> list[str]:
    """A relative POSIX path's segments; ``..``, absolute paths and backslashes refused."""
    if path.startswith("/") or "\\" in path:
        raise NoEntity(f"{path!r}: naming paths are relative POSIX paths ('a/b/c')")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise NoEntity(f"{path!r}: '..' is not allowed in a naming path")
    return parts


def _starts(path: Sequence[str], prefix: Sequence[str]) -> bool:
    return len(prefix) <= len(path) and all(
        fold(a) == fold(b) for a, b in zip(path[: len(prefix)], prefix, strict=True)
    )


class Naming:
    """Entity <-> path for one org session. ``schemes``: the scheme classes by name (default:
    those installed, :func:`load_schemes`)."""

    def __init__(self, session: Session, schemes: Mapping[str, type[NamingScheme]] | None = None) -> None:
        self.session = session
        self._schemes = dict(schemes) if schemes is not None else None

    # -- the org -------------------------------------------------------------------------

    def chain(self, entity_id: str) -> list[EntityRow]:
        """The entity's chain, the top-level entity first."""
        rows: list[EntityRow] = self.session.query(entities.path, {"id": entity_id})
        if not rows or rows[-1].id != entity_id:
            raise NoEntity(f"no entity {entity_id} (or you may not read it)")
        if rows[0].parent_id is not None:
            raise NoEntity(f"{describe(rows[-1])}: you may not read all of its ancestors, so it has no path for you")
        return rows

    def children(self, parent_id: str | None) -> list[EntityRow]:
        """Every child, archived ones too: their folders stay."""
        return self.session.query(entities.children, {"parent_id": parent_id, "include_archived": True})

    def scheme(self, top_level_id: str) -> NamingScheme:
        """The scheme of the top-level entity ``top_level_id``, with its options (the options set
        with the scheme, at the same level; a scheme inherited without options gets its
        defaults)."""
        explained = self.session.settings_explain(scheme_key, top_level_id)
        settings = NamingSettings.model_validate(explained.values)
        source, options_source = explained.sources.get("scheme"), explained.sources.get("options")
        same_level = (
            source is not None
            and options_source is not None
            and (source.level, source.label) == (options_source.level, options_source.label)
        )
        options = settings.options if same_level else {}
        schemes = self._schemes if self._schemes is not None else load_schemes()
        cls = schemes.get(settings.scheme)
        if cls is None:
            raise UnknownScheme(
                f"the naming scheme {settings.scheme!r} has no client package on this computer "
                f"(installed: {', '.join(sorted(schemes)) or 'none'}): its org module installs it, ask an admin"
            )
        try:
            return cls(cls.options_model.model_validate(options))
        except ValidationError as e:
            raise UnknownScheme(
                f"the options of the naming scheme {settings.scheme!r} are not valid here: {e}"
            ) from None

    # -- entity -> path ------------------------------------------------------------------

    def _segments(self, scheme: NamingScheme, chain: Sequence[EntityRow]) -> list[str]:
        """The folders of ``chain[-1]``, checking each level against its siblings."""
        top_level = chain[0]
        out = [check_segment(top_level.code, f"the code of {describe(top_level)}")]
        self._unique(top_level, (top_level.code,), [(c, (c.code,)) for c in self.children(None)])
        for depth in range(1, len(chain)):
            entity, parents = chain[depth], chain[:depth]
            own = self._checked(scheme, entity, parents)
            siblings = [(c, self._safe(scheme, c, parents)) for c in self.children(parents[-1].id)]
            self._unique(entity, own, siblings)
            out.extend(own)
        return out

    def _checked(self, scheme: NamingScheme, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        segments = tuple(scheme.segments(entity, parents))
        if not segments:
            raise Unnameable(f"{describe(entity)}: the scheme {scheme.name!r} gave it no folder")
        for s in segments:
            check_segment(s, f"a folder of {describe(entity)}")
        return segments

    def _safe(self, scheme: NamingScheme, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        """A sibling's folders, or none when it cannot be named (its own problem)."""
        try:
            return self._checked(scheme, entity, parents)
        except Unnameable:
            return ()

    @staticmethod
    def _unique(entity: EntityRow, own: Sequence[str], siblings: Sequence[tuple[EntityRow, Sequence[str]]]) -> None:
        for other, theirs in siblings:
            if other.id == entity.id or not theirs:
                continue
            if _starts(own, theirs) or _starts(theirs, own):
                raise Ambiguous(
                    f"{describe(entity)} ({'/'.join(own)}) and {describe(other)} ({'/'.join(theirs)}) would share "
                    "a folder (names are compared without case): rename one, or choose a scheme that tells them apart"
                )

    def folder(self, entity_id: str) -> str:
        """The entity's folder: ``<top-level code>/<segments...>``."""
        chain = self.chain(entity_id)
        return "/".join(self._segments(self.scheme(chain[0].id), chain))

    def _sub_folders(self, scheme: NamingScheme, chain: Sequence[EntityRow]) -> tuple[str, ...]:
        """The entity's sub-folders, each checked."""
        found = tuple(scheme.sub_folders(chain))
        for s in found:
            check_segment(s, f"a sub-folder of {describe(chain[-1])}")
        return found

    def _clash(self, scheme: NamingScheme, chain: Sequence[EntityRow], sub_folder: str) -> EntityRow | None:
        """The child of ``chain[-1]`` whose folder starts with ``sub_folder``, if any."""
        for child in self.children(chain[-1].id):
            own = self._safe(scheme, child, chain)
            if own and fold(own[0]) == fold(sub_folder):
                return child
        return None

    def _ambiguous_sub_folder(self, entity: EntityRow, sub_folder: str, child: EntityRow) -> Ambiguous:
        return Ambiguous(
            f"{describe(child)} and the sub-folder {sub_folder!r} of {describe(entity)} would share a folder "
            "(names are compared without case): rename the child, or choose other sub-folders in the scheme"
        )

    def file(self, entity_id: str, spec: FileSpec) -> str:
        """A file of the entity: its folder, ``spec.folder`` (its first segment one of the
        entity's sub-folders), then the scheme's file name."""
        chain = self.chain(entity_id)
        scheme = self.scheme(chain[0].id)
        entity = chain[-1]
        if spec.folder:
            allowed = self._sub_folders(scheme, chain)
            if spec.folder[0] not in allowed:
                has = ", ".join(repr(s) for s in allowed) or "none"
                raise Unnameable(
                    f"{describe(entity)} has no sub-folder {spec.folder[0]!r} in the scheme {scheme.name!r} "
                    f"(its sub-folders: {has})"
                )
            for s in spec.folder:
                check_segment(s, f"a sub-folder of {describe(entity)}")
            child = self._clash(scheme, chain, spec.folder[0])
            if child is not None:
                raise self._ambiguous_sub_folder(entity, spec.folder[0], child)
        name = scheme.file_name(chain, spec)
        check_segment(name, f"a file of {describe(entity)}")
        return "/".join([*self._segments(scheme, chain), *spec.folder, name])

    # -- path -> entity ------------------------------------------------------------------

    def _top_level(self, code: str) -> EntityRow:
        found = [p for p in self.children(None) if fold(p.code) == fold(code)]
        if not found:
            raise NoEntity(f"no top-level entity {code!r} (or you may not read it)")
        if len(found) > 1:
            raise Ambiguous(
                f"{len(found)} top-level entities have the code {code!r} (compared without case): rename one"
            )
        return found[0]

    def _walk(self, scheme: NamingScheme, top_level: EntityRow, parts: Sequence[str]) -> tuple[list[EntityRow], int]:
        """The deepest chain the path's segments reach, and how many segments it used."""
        chain, used = [top_level], 1
        while used < len(parts):
            rest = parts[used:]
            matches = []
            for child in self.children(chain[-1].id):
                own = self._safe(scheme, child, chain)
                if own and _starts(rest, own):
                    matches.append((child, own))
            sub_folder = self._sub_folder_of(scheme, chain, rest[0])
            if sub_folder and matches:
                raise self._ambiguous_sub_folder(chain[-1], sub_folder, matches[0][0])
            if not matches:  # also: a sub-folder of the entity, where no entity lives
                break
            if len(matches) > 1:
                names = ", ".join(describe(c) for c, _ in matches)
                raise Ambiguous(f"{'/'.join(parts[: used + 1])}... names several entities ({names}): rename one")
            child, own = matches[0]
            chain.append(child)
            used += len(own)
        return chain, used

    def _sub_folder_of(self, scheme: NamingScheme, chain: Sequence[EntityRow], segment: str) -> str:
        """``segment`` when it is one of ``chain[-1]``'s sub-folders (compared without case),
        ``""`` otherwise (also when the scheme cannot name them: :meth:`check` says why)."""
        try:
            allowed = self._sub_folders(scheme, chain)
        except Unnameable:
            return ""
        return segment if any(fold(s) == fold(segment) for s in allowed) else ""

    def entity_of(self, path: str, *, allow_partial_match: bool = False) -> Located:
        """What a path names: the entity, and the file's spec when the path ends with a file
        name the scheme gave, in the entity's folder or anywhere below one of its sub-folders.
        Below a sub-folder, every name belongs to the entity. A path going on below with
        anything else (a folder that is no entity nor a sub-folder, another file) is a partial
        match: :class:`NoEntity` (its ``located`` holds the deepest entity), or that entity and
        the rest with ``allow_partial_match``. :class:`NoEntity` when no top-level entity
        matches."""
        parts = split_path(path)
        if not parts:
            raise NoEntity("an empty path names no entity")
        top_level = self._top_level(parts[0])
        scheme = self.scheme(top_level.id)
        chain, used = self._walk(scheme, top_level, parts)
        rest = parts[used:]
        sub_folder = self._sub_folder_of(scheme, chain, rest[0]) if rest else ""
        folder, name = tuple(rest[:-1]), (rest[-1] if rest else "")
        spec = None
        if name and (len(rest) == 1 or sub_folder):
            spec = scheme.parse_file_name(chain, name)
            if spec is not None and folder:
                spec = spec.model_copy(update={"folder": folder})
        located = Located(
            entity=chain[-1], rest="/".join(rest), spec=spec, folder=folder, name=name, sub_folder=sub_folder
        )
        if located.partial and not allow_partial_match:
            raise NoEntity(
                f"{path!r}: no entity is named {'/'.join(parts[: used + 1])!r}; the deepest is {describe(chain[-1])}",
                located,
            )
        return located

    # -- scenes --------------------------------------------------------------------------

    def scene_path(self, entity_id: str, spec: SceneSpec | None = None) -> tuple[str, ...]:
        """The entity's place in a native app's scene (Blender: nested collections)."""
        chain = self.chain(entity_id)
        if len(chain) < 2:
            raise Unnameable(f"{describe(chain[0])}: a top-level entity has no place in a scene, only what is under it")
        return tuple(self.scheme(chain[0].id).scene_segments(chain, spec or SceneSpec()))

    def entity_of_scene(self, top_level_id: str, segments: Sequence[str]) -> tuple[EntityRow, SceneSpec]:
        """The entity and spec a scene path names, under the top-level entity ``top_level_id``
        (the open file's)."""
        top_level = self.chain(top_level_id)[0]
        scheme = self.scheme(top_level.id)
        chain = [top_level]
        while True:
            found: list[tuple[EntityRow, SceneSpec | None]] = []
            for child in self.children(chain[-1].id):
                candidate = [*chain, child]
                try:
                    spec = scheme.parse_scene(candidate, segments)
                    if spec is not None:
                        found.append((child, spec))
                    elif _starts(segments, scheme.scene_segments(candidate, SceneSpec())):
                        found.append((child, None))
                except Unnameable:
                    continue
            if not found:
                raise NoEntity(f"{'/'.join(segments)!r} names no entity of {describe(top_level)}")
            if len(found) > 1:
                names = ", ".join(describe(c) for c, _ in found)
                raise Ambiguous(f"{'/'.join(segments)!r} names several entities ({names}): rename one")
            child, spec = found[0]
            chain.append(child)
            if spec is not None:
                return child, spec

    # -- checks --------------------------------------------------------------------------

    def check(self, top_level_id: str) -> list[Problem]:
        """Every entity under the top-level entity ``top_level_id`` that cannot be named, and why
        (the whole tree): unnameable folders and sub-folders, siblings sharing a folder, a child
        sharing its parent's sub-folder."""
        top_level = self.chain(top_level_id)[0]
        scheme = self.scheme(top_level.id)
        problems: list[Problem] = []
        try:
            check_segment(top_level.code, f"the code of {describe(top_level)}")
            self._unique(top_level, (top_level.code,), [(c, (c.code,)) for c in self.children(None)])
        except NamingError as e:
            problems.append(Problem(top_level, str(e)))
        todo = [[top_level]]
        while todo:
            parents = todo.pop()
            try:
                sub_folders = self._sub_folders(scheme, parents)
            except Unnameable as e:
                problems.append(Problem(parents[-1], str(e)))
                sub_folders = ()
            named: list[tuple[EntityRow, tuple[str, ...]]] = []
            for child in self.children(parents[-1].id):
                try:
                    named.append((child, self._checked(scheme, child, parents)))
                except Unnameable as e:
                    problems.append(Problem(child, str(e)))
                todo.append([*parents, child])
            for child, own in named:
                try:
                    self._unique(child, own, named)
                except Ambiguous as e:
                    problems.append(Problem(child, str(e)))
                clash = next((s for s in sub_folders if fold(s) == fold(own[0])), None)
                if clash is not None:
                    problems.append(Problem(child, str(self._ambiguous_sub_folder(parents[-1], clash, child))))
        return problems
