"""The status module's contract (V3-D75, status.md): importable without the org (V3-D10).

An entity's ``status`` stays on the entity (``entities.Entity.change_status``). This module
says which statuses it may have: **schemes** (named, ordered lists of statuses) come from
modules, each status with a code, a label, a color and a meaning, and the settings key ``status.scheme`` chooses one per entity type, at any level::

    rows = session.query(contract.choices, {"entity_ids": ids})   # list[EntityChoices]
    schemes = session.query(contract.schemes)                 # list[SchemeInfo]

The rule, checked by the org on create and ``change_status``: a type without a scheme (chosen, or
brought by its module) takes any status; with one, ``""`` (none yet) or one of the scheme's statuses.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field
from tgzr.orgs.contract import NoParams, QueryRef, SettingsKeyRef
from tgzr.orgs.contract.cascading import CascadingMap

__all__ = [
    "MAX_ENTITIES",
    "MEANINGS",
    "NAMESPACE",
    "NAME_PATTERN",
    "ChoicesParams",
    "EntityChoices",
    "StatusDef",
    "StatusMeaning",
    "StatusSettings",
    "SchemeInfo",
    "SchemeMap",
    "SchemeName",
    "check_name",
    "choices",
    "scheme_key",
    "schemes",
]

NAMESPACE = "status"
NAME_PATTERN = r"^[a-z][a-z0-9_]{0,40}$"
MAX_ENTITIES = 1000
_NAME = re.compile(NAME_PATTERN)


StatusMeaning = Literal["not_started", "in_progress", "waiting", "done", "error", "omitted"]
"""What a status means, whatever its code: tools ask "is it done?" without knowing the codes.

- ``not_started``: nothing done yet (to do, ready to start);
- ``in_progress``: someone works on it;
- ``waiting``: stopped on someone or something else (pending review, on hold);
- ``done``: finished (done, approved);
- ``error``: to redo (retake, failed);
- ``omitted``: will not be done (cancelled, omitted).
"""

MEANINGS: tuple[StatusMeaning, ...] = get_args(StatusMeaning)


class StatusDef(BaseModel):
    """One status of a scheme: what the entity stores (``code``), how GUIs show it (``label``,
    ``color``) and what it means."""

    code: str = Field(pattern=NAME_PATTERN, description="What the entity stores")
    label: str
    color: str = Field(
        description="A Quasar color name (blue, green-7...) or #rrggbb",
        json_schema_extra={"format": "color"},  # a color picker in the client's forms
    )
    meaning: StatusMeaning


class SchemeInfo(BaseModel):
    """An installed scheme."""

    name: str
    title: str
    description: str = ""
    statuses: list[StatusDef]


# A map entry: a scheme's name, chosen from the installed ones in the Settings app (V3-D74).
SchemeName = Annotated[
    str,
    Field(
        pattern=NAME_PATTERN,
        json_schema_extra={"x-tgzr-choices": {"query": "status.schemes", "value": "name", "label": "title"}},
    ),
]


class SchemeMap(CascadingMap[SchemeName]):
    """Entity type name -> scheme name; each entry cascades on its own (V3-D61)."""


class StatusSettings(BaseModel):
    """The scheme of each entity type, at a level: each entry cascades on its own."""

    by_type: SchemeMap = Field(
        default_factory=SchemeMap,
        description="Entity type -> scheme; a type not listed takes any status",
        json_schema_extra={"x-tgzr-key-choices": {"query": "entities.types", "value": "name", "label": "title"}},
    )


scheme_key = SettingsKeyRef[StatusSettings]("status.scheme")

schemes = QueryRef[NoParams, list[SchemeInfo]]("status.schemes")


class ChoicesParams(BaseModel):
    entity_ids: list[str] = Field(max_length=MAX_ENTITIES)


class EntityChoices(BaseModel):
    """What an entity's status may be: ``scheme`` None means any status (its type has none);
    ``installed`` False means the scheme is chosen but no module provides it (only ``""``)."""

    entity_id: str
    type: str
    scheme: str | None = None
    installed: bool = True
    statuses: list[StatusDef] = Field(default_factory=list[StatusDef])

    def find(self, code: str) -> StatusDef | None:
        """The status of that code in the entity's scheme, or None (none, or not in it)."""
        return next((s for s in self.statuses if s.code == code), None)


choices = QueryRef[ChoicesParams, list[EntityChoices]]("status.choices")


def check_name(kind: str, name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"{kind} {name!r}: expected {NAME_PATTERN}")
    return name
