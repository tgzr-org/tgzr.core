"""Naming schemes (V3-D64, naming.md): the contract and the ``default`` scheme.

A scheme is a pure function of the chain from the top-level entity (an entity directly under
the org root, whatever its type) to an entity (``EntityRow``s, the top-level entity first): no
network, no settings beyond its options. It runs in native apps and scripts, offline, and is tested
without an org (``tgzr.libs.naming.testing``).

- :meth:`NamingScheme.segments`: the entity's folders below its parent's (one or more).
- :meth:`NamingScheme.file_name` / :meth:`NamingScheme.parse_file_name`: a file of the
  entity, in its folder or in one of its sub-folders.
- :meth:`NamingScheme.sub_folders`: the sub-folders an entity's folder may hold (``work``,
  ``pub``), per entity (V3-D69). Below one, every name is a file or folder of that entity.
- :meth:`NamingScheme.scene_segments` / :meth:`NamingScheme.parse_scene`: the entity in a native app's
  scene (Blender: nested collections).

Path -> entity needs no parse of folders: :class:`tgzr.libs.naming.Naming` walks the tree and
matches each child's :meth:`~NamingScheme.segments`. Names that would not work are refused
(:class:`Unnameable`), never rewritten: a rewritten name could not be read back.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import ClassVar, Optional

from pydantic import BaseModel, ConfigDict, Field
from tgzr.orgs.contract.builtins.entities import EntityRow
from tgzr.orgs.modules.naming.contract import NoOptions

__all__ = [
    "MAX_SEGMENT",
    "Ambiguous",
    "DefaultScheme",
    "FileSpec",
    "NamingError",
    "NamingScheme",
    "NoEntity",
    "SceneSpec",
    "UnknownScheme",
    "Unnameable",
    "check_segment",
    "fold",
]

MAX_SEGMENT = 100
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(10)}
_EXT = re.compile(r"[A-Za-z0-9]+")
_VERSION_LIKE = re.compile(r"[vV][0-9]+")


class NamingError(Exception):
    """Naming cannot give an answer; the message says why and what to do."""


class UnknownScheme(NamingError):
    """The top-level entity's scheme has no client code on this computer, or no such scheme exists."""


class Unnameable(NamingError):
    """A code, a name or an option cannot be part of a path."""


class Ambiguous(NamingError):
    """Two entities would get the same path (compared without case, as Windows does)."""


class NoEntity(NamingError):
    """The path names no entity this caller can read. ``located``: the deepest entity the path
    reached, when it reached one (``Naming.entity_of`` without ``allow_partial_match``)."""

    def __init__(self, message: str, located: object = None) -> None:
        super().__init__(message)
        self.located = located


class FileSpec(BaseModel):
    """A file of an entity: ``name`` a label (``comp``, ``layout``), ``version``, ``ext``
    without the dot. ``folder``: the sub-path below the entity's folder (empty: in it), its
    first segment one of the entity's :meth:`NamingScheme.sub_folders`."""

    model_config = ConfigDict(frozen=True)

    ext: str
    name: str = ""
    version: Optional[int] = Field(default=None, ge=0)  # noqa: UP045 - pydantic on Python 3.10
    folder: tuple[str, ...] = ()


class SceneSpec(BaseModel):
    """An entity in a scene: ``instance`` names a second copy of it in the same scene."""

    model_config = ConfigDict(frozen=True)

    instance: str = ""


def fold(segment: str) -> str:
    """The form segments are compared in: without case (Windows, macOS)."""
    return segment.casefold()


def check_segment(segment: str, what: str) -> str:
    """``segment`` if it can be a folder or file name on Windows, macOS and Linux; otherwise
    :class:`Unnameable`, naming ``what`` (``"the code of shot SH010"``)."""
    problem = None
    if not segment:
        problem = "it is empty"
    elif segment in (".", ".."):
        problem = f"{segment!r} is not a name"
    elif m := _FORBIDDEN.search(segment):
        problem = f"it holds {m.group()!r}, which Windows, macOS or Linux refuses"
    elif segment[-1] in ". ":
        problem = "it ends with a dot or a space (Windows drops them)"
    elif segment.split(".", 1)[0].rstrip(" ").lower() in _RESERVED:
        problem = f"{segment.split('.', 1)[0]!r} is a reserved name on Windows"
    elif segment == ".tgzr":
        problem = "'.tgzr' is tgzr's own (storages keep their records there)"
    elif len(segment) > MAX_SEGMENT:
        problem = f"it is longer than {MAX_SEGMENT} characters"
    if problem:
        raise Unnameable(f"{what} cannot be a file name: {problem} ({segment!r})")
    return segment


def describe(entity: EntityRow) -> str:
    return f"{entity.type} {entity.code}"


class NamingScheme(ABC):
    """A naming scheme's code on clients (entry point group ``tgzr.naming.schemes``, named like
    the scheme). ``options``: the model of the scheme's options (the org module's
    ``SchemeProvider.options``); the instance gets them validated."""

    name: ClassVar[str]
    options_model: ClassVar[type[BaseModel]] = NoOptions

    def __init__(self, options: BaseModel | None = None) -> None:
        self.options = options if options is not None else self.options_model()

    @abstractmethod
    def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        """The entity's folders below its parent's (one or more); ``parents`` from the
        top-level entity to the parent. Never called for the top-level entity: its folder is
        its code."""

    def sub_folders(self, chain: Sequence[EntityRow]) -> tuple[str, ...]:
        """The sub-folders ``chain[-1]``'s folder may hold (``("work", "pub")``), none by
        default. Below one, every name is a file or folder of that entity (no entity lives
        there): a path into it is never a partial match. A pure function of the chain, like
        :meth:`segments`: it may depend on the entity's type."""
        return ()

    @abstractmethod
    def file_name(self, chain: Sequence[EntityRow], spec: FileSpec) -> str:
        """A file of ``chain[-1]``, in its folder, or in ``spec.folder`` below it (the scheme
        may name a file differently there)."""

    @abstractmethod
    def parse_file_name(self, chain: Sequence[EntityRow], name: str) -> FileSpec | None:
        """What :meth:`file_name` gave ``name`` for ``chain[-1]``; ``None`` for a file the
        scheme did not name. ``folder`` is left empty: :class:`~tgzr.libs.naming.Naming`
        sets it from the path."""

    @abstractmethod
    def scene_segments(self, chain: Sequence[EntityRow], spec: SceneSpec) -> tuple[str, ...]:
        """The entity's place in a native app's scene, from the scene's root."""

    @abstractmethod
    def parse_scene(self, chain: Sequence[EntityRow], segments: Sequence[str]) -> SceneSpec | None:
        """The spec :meth:`scene_segments` gave ``segments`` for ``chain[-1]``, or ``None``."""


class DefaultScheme(NamingScheme):
    """``default``: each entity's folder is its code; files are
    ``<code>[-<name>][-v###].<ext>`` (the name may hold ``_``, never ``-``); in a scene, the
    codes below the top-level entity, the last one followed by ``-<instance>`` for a second copy."""

    name = "default"

    def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        return (check_segment(entity.code, f"the code of {describe(entity)}"),)

    def file_name(self, chain: Sequence[EntityRow], spec: FileSpec) -> str:
        entity = chain[-1]
        parts = [entity.code]
        if spec.name:
            if "-" in spec.name:
                raise Unnameable(f"file name part {spec.name!r}: '-' separates the parts of a file name")
            if _VERSION_LIKE.fullmatch(spec.name):
                raise Unnameable(f"file name part {spec.name!r} would read as a version")
            parts.append(check_segment(spec.name, f"file name part {spec.name!r}"))
        if spec.version is not None:
            parts.append(f"v{spec.version:03d}")
        if not _EXT.fullmatch(spec.ext):
            raise Unnameable(f"extension {spec.ext!r}: letters and digits only, without the dot")
        return check_segment("-".join(parts) + "." + spec.ext, f"a file of {describe(entity)}")

    def parse_file_name(self, chain: Sequence[EntityRow], name: str) -> FileSpec | None:
        code = chain[-1].code
        stem, dot, ext = name.rpartition(".")
        if not dot or not _EXT.fullmatch(ext) or fold(stem[: len(code)]) != fold(code):
            return None
        rest = stem[len(code) :]
        version = None
        if m := re.search(r"-[vV]([0-9]+)$", rest):
            version, rest = int(m.group(1)), rest[: m.start()]
        if rest and (not rest.startswith("-") or "-" in rest[1:] or len(rest) == 1):
            return None
        return FileSpec(name=rest[1:], version=version, ext=ext)

    def scene_segments(self, chain: Sequence[EntityRow], spec: SceneSpec) -> tuple[str, ...]:
        codes = [check_segment(e.code, f"the code of {describe(e)}") for e in chain[1:]]
        if spec.instance:
            if "-" in spec.instance:
                raise Unnameable(f"instance {spec.instance!r}: '-' separates it from the code")
            codes[-1] = f"{codes[-1]}-{check_segment(spec.instance, f'instance {spec.instance!r}')}"
        return tuple(codes)

    def parse_scene(self, chain: Sequence[EntityRow], segments: Sequence[str]) -> SceneSpec | None:
        base = self.scene_segments(chain, SceneSpec())
        if len(segments) != len(base) or [fold(s) for s in segments[:-1]] != [fold(s) for s in base[:-1]]:
            return None
        last, code = segments[-1], base[-1]
        if fold(last) == fold(code):
            return SceneSpec()
        if fold(last[: len(code) + 1]) == fold(code + "-") and len(last) > len(code) + 1:
            instance = last[len(code) + 1 :]
            return None if "-" in instance else SceneSpec(instance=instance)
        return None
