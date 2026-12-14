"""The naming module's contract (V3-D64, naming.md): importable without the org (V3-D10).

A top-level entity (an entity directly under the org root, whatever its type) chooses its
naming **scheme** with the settings key ``naming.scheme`` (on the org root, every top-level
entity's default, or on a top-level entity; never lower). A scheme comes from a module
(its name and options, on the org) and a client package (its code, ``tgzr.libs.naming``)::

    settings = session.settings(contract.scheme_key, top_level_id)   # NamingSettings; a top-level id
    schemes = session.query(contract.schemes)                       # list[SchemeInfo]

The options belong to the scheme set at the same level: a level setting ``options`` sets
``scheme`` too, and a top-level entity choosing another scheme does not inherit the options of the
org root's.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from tgzr.orgs.contract import NoParams, QueryRef, SettingsKeyRef

__all__ = [
    "DEFAULT_SCHEME",
    "NAMESPACE",
    "SCHEME_PATTERN",
    "NamingSettings",
    "NoOptions",
    "SchemeInfo",
    "scheme_key",
    "schemes",
]

NAMESPACE = "naming"
DEFAULT_SCHEME = "default"
SCHEME_PATTERN = r"^[a-z][a-z0-9_]{1,40}$"
_SCHEME = re.compile(SCHEME_PATTERN)


class NamingSettings(BaseModel):
    """A top-level entity's naming: the scheme's name and its options (the scheme's own model)."""

    # The hints build the Settings app's form (V3-D74): a select of the installed schemes, and
    # the chosen scheme's options form.
    scheme: str = Field(
        default=DEFAULT_SCHEME,
        pattern=SCHEME_PATTERN,
        description="The naming scheme of the top-level entity",
        json_schema_extra={"x-tgzr-choices": {"query": "naming.schemes", "value": "name", "label": "title"}},
    )
    options: dict[str, Any] = Field(
        default_factory=dict[str, Any],
        description="The scheme's options; set with the scheme, at the same level",
        json_schema_extra={
            "x-tgzr-schema-from": {
                "field": "scheme",
                "query": "naming.schemes",
                "match": "name",
                "schema": "options_schema",
            }
        },
    )


scheme_key = SettingsKeyRef[NamingSettings]("naming.scheme")


class NoOptions(BaseModel):
    """The options of a scheme that has none (``default``)."""

    model_config = ConfigDict(extra="forbid")


class SchemeInfo(BaseModel):
    """An installed scheme, for the settings form."""

    name: str
    title: str
    description: str = ""
    options_schema: dict[str, Any] = Field(default_factory=dict[str, Any])


schemes = QueryRef[NoParams, list[SchemeInfo]]("naming.schemes")


def check_scheme_name(name: str) -> str:
    if not _SCHEME.match(name):
        raise ValueError(f"naming scheme {name!r}: expected {SCHEME_PATTERN}")
    return name
